#!/usr/bin/env bash
# End-to-end smoke test of the REAL campaign execute/resume loop (run.sh campaign -> campaign.sh -> plan.py ->
# run_bench.sh -> real k6 + script.js) against the loopback SSE fixture. No stack, no database, no timed load:
# the campaign definition is replaced by a 9-run fixture matrix with 1/2/2/3 s phases at 4 rps.
#
#   K6_BIN=/path/to/k6 bash testing/performance/k6/workloads/ai-stream-summarize/test/test_campaign_loop.sh
#
# Phase 1 injects a non-zero k6 exit (107) on the 2nd run, after real k6 wrote complete-looking artifacts.
#   The campaign must stop: the 3rd run never starts, the stack is stopped, and the failed attempt keeps its
#   raw artifacts. Phase 2 re-runs the same command: only the ok run is skipped, the failed run gets attempt-2
#   and the rest run. One run in phase 2 is saturated (HTTP 503s + truncated 200s) and must be measured, not
#   stopped. Phase 3 re-runs again: nothing executes.
# Needs: k6 v1.7.1 (repo pin), python3, java (JDK 21+) and the analysis jar (built with Maven when missing).
# The working copy lives in a temp dir, outside any git checkout; the repository is never written to.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
W="$(cd "$HERE/.." && pwd)"
REPO="$(cd "$W/../../../../.." && pwd)"
REAL_K6="${K6_BIN:-$(command -v k6 || true)}"
[[ -n "$REAL_K6" && -x "$REAL_K6" ]] || { echo "k6 not found: set K6_BIN (repo pins v1.7.1)" >&2; exit 2; }
JAR="$W/analysis/target/analysis-0.0.1-SNAPSHOT.jar"
[[ -f "$JAR" ]] || (cd "$W/analysis" && mvn -q -B -DskipTests package) || { echo "cannot build the analysis jar" >&2; exit 2; }
PORT="${LOOP_PORT:-19192}"
python3 - "$PORT" <<'PY' || { echo "127.0.0.1:${PORT} or :54321 is in use; this test must not run next to a stack or infra" >&2; exit 2; }
import socket, sys
for p in (int(sys.argv[1]), 54321):
    s = socket.socket()
    if s.connect_ex(("127.0.0.1", p)) == 0:
        sys.exit(1)
PY

WORK="$(mktemp -d "${TMPDIR:-/tmp}/tweebyte-campaign-loop.XXXXXX")"
ROOT="$WORK/repo"
CDIR="$WORK/campaigns/loop"
WROOT="$ROOT/testing/performance/k6/workloads/ai-stream-summarize"
DBPID=""
cleanup() {
  [[ -f "$WORK/fixture.pid" ]] && kill "$(cat "$WORK/fixture.pid")" 2>/dev/null
  [[ -n "$DBPID" ]] && kill "$DBPID" 2>/dev/null
  if [[ "${KEEP_LOOP_WORK:-0}" == "1" ]]; then echo "kept: $WORK"; else rm -rf "$WORK"; fi
}
trap cleanup EXIT
pass=0; fail=0
ok()  { pass=$((pass+1)); echo "ok   - $1"; }
bad() { fail=$((fail+1)); echo "FAIL - $1"; }
check() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }

# ---- 1. scratch repo root with the real harness files ------------------------------------------------------
mkdir -p "$ROOT/testing/performance/k6/workloads" "$ROOT/deployment/local" "$WORK/bin" "$WORK/shim"
cp -R "$REPO/testing/performance/lib" "$ROOT/testing/performance/"
cp "$REPO/deployment/toxiproxy-lib.sh" "$ROOT/deployment/"   # sourced by lib/topology.sh
cp "$REPO/testing/performance/k6/run_bench.sh" "$ROOT/testing/performance/k6/"
cp -R "$W" "$ROOT/testing/performance/k6/workloads/"
# fixture campaign definition: 9 runs in 3 boots (async-pinned, async-handoff, reactive), short phases
python3 - "$WROOT/campaign" <<'PY'
import json, sys
d = sys.argv[1]
c = json.load(open(f"{d}/campaign.json"))
c["grid_rps"] = [4]
h = c["historical"]
h.update(prealloc_vus=20, max_vus=60, ramp_s=1, warmup_s=2, main_s=3, graceful_stop_s=2,
         reps_by_cell={"W1": {"4": 2}}, default_reps=1, workloads=["W1", "W2"], arms=["async-pinned", "reactive"])
c["handoff"]["targeted_rates"] = {"W1": [4], "W2": []}
for g in ("probe_output", "probe_buffered", "probe_live"):
    c[g]["arms"] = []
json.dump(c, open(f"{d}/campaign.json", "w"), indent=2)
s = json.load(open(f"{d}/pool-sweep.json"))
s["arms"] = []
json.dump(s, open(f"{d}/pool-sweep.json", "w"), indent=2)
PY

# ---- 2. stubs: stack = the SSE fixture, infra = no-op, psql = no-op, k6 = real k6 + fault injection ----------
cat > "$WORK/make_prom.py" <<'PY'
import sys
stack, pool, queue, policy, mode, tokens, backend = sys.argv[1:8]
A = 'application="tweet-service"'
L = [f'tweebyte_ai_mock_tokens_per_response{{{A}}} {float(tokens)}', f'tweebyte_ai_backend_info{{{A},backend="{backend}"}} 1.0',
     f'process_cpu_usage{{{A}}} 0.05', f'jvm_memory_used_bytes{{{A},area="heap",id="G1 Eden Space"}} 1.048576E8']
if stack == "async":   # what the MVC JVM exposes for the requested -D flags; dispatch mode defaults to pinned
    L += [f'tweebyte_pool_{n}{{{A}}} {float(pool)}' for n in ("size", "core_size", "max_size")]
    L += [f'tweebyte_pool_queue_capacity{{{A}}} {float(queue)}', f'tweebyte_pool_active{{{A}}} 0.0',
          f'tweebyte_pool_queue_depth{{{A}}} 0.0', f'tweebyte_pool_reject_policy_info{{{A},policy="{policy}"}} 1.0',
          f'tweebyte_pool_tasks_completed{{{A}}} 0.0', f'tweebyte_pool_rejections_total{{{A}}} 0.0',
          f'tweebyte_pool_dispatch_mode_info{{{A},mode="{mode}"}} 1.0', f'tweebyte_pool_worker_busy_seconds_total{{{A}}} 0.0']
    for wl in ("w0", "w1", "w2"):
        for arm in ("pinned", "handoff"):
            for o in ("completed", "failed", "cancelled", "rejected"):
                lab = f'{{{A},arm="{arm}",outcome="{o}",workload="{wl}"}}'
                L += [f"tweebyte_stream_terminal_total{lab} 0.0", f"tweebyte_stream_worker_residency_seconds_count{lab} 0",
                      f"tweebyte_stream_worker_residency_seconds_sum{lab} 0.0"]
else:
    L += [f'tweebyte_reactive_inflight_streams{{{A}}} 0.0', f'tweebyte_reactive_streams_completed_total{{{A}}} 0.0']
print("\n".join(L))
PY
cat > "$ROOT/run.sh" <<'SH'
#!/usr/bin/env bash
# stub of ./run.sh local up|down <stack> benchmark ...: the "stack" is the SSE fixture
set -euo pipefail
echo "$(python3 -c 'import time;print(time.time())') $*" >> "$LOOP_WORK/stack.log"
[[ "$1" == local ]] || { echo "stub run.sh: unsupported: $*" >&2; exit 2; }
case "$2" in
  up)
    prop() { printf '%s\n' ${TWEET_JAVA_TOOL_OPTIONS:-} | sed -n "s/^-D$1=//p" | tail -1; }
    mode="$(prop app.concurrency.stream.dispatch-mode)"
    python3 "$LOOP_WORK/make_prom.py" "$3" "$(prop app.concurrency.stream.pool-size)" "$(prop app.concurrency.stream.queue-capacity)" \
      "$(prop app.concurrency.stream.reject-policy)" "${mode:-pinned}" "${AI_MOCK_TOKENS_PER_RESPONSE:-150}" "${AI_BACKEND:-mock}" \
      > "$LOOP_WORK/stack-$3.prom"
    nohup python3 "$LOOP_FIXTURE" --port "$LOOP_PORT" --prom-file "$LOOP_WORK/stack-$3.prom" \
      --control-file "$LOOP_WORK/control" > "$LOOP_WORK/fixture.out" 2>&1 &
    echo $! > "$LOOP_WORK/fixture.pid"
    ;;
  down)
    curl -fs "http://127.0.0.1:$LOOP_PORT/__served" > "$LOOP_WORK/served-$(date +%s)-$$.json" 2>/dev/null || true
    if [[ -f "$LOOP_WORK/fixture.pid" ]]; then kill "$(cat "$LOOP_WORK/fixture.pid")" 2>/dev/null || true; rm -f "$LOOP_WORK/fixture.pid"; fi
    ;;
esac
SH
printf '#!/usr/bin/env bash\necho "$* $(date +%%s)" >> "$LOOP_WORK/infra.log"\n' > "$ROOT/deployment/local/local-infra.sh"
printf '#!/bin/sh\nexit 0\n' > "$WORK/shim/psql"
cat > "$WORK/bin/k6" <<'SH'
#!/usr/bin/env bash
# real k6; for `run`: per-run fixture behaviour and an optional injected non-zero exit
[[ "${1:-}" == run ]] || exec "$LOOP_REAL_K6" "$@"
rid=""; for a in "$@"; do case "$a" in RUN_ID=*) rid="${a#RUN_ID=}" ;; esac; done
now() { python3 -c 'import time;print(time.time())'; }
if [[ -n "${LOOP_SATURATE_RUN:-}" && "$rid" == "$LOOP_SATURATE_RUN" ]]; then echo saturate; else echo normal; fi > "$LOOP_WORK/control"
echo "$(now) start $rid" >> "$LOOP_WORK/k6.log"
"$LOOP_REAL_K6" "$@"; rc=$?
if [[ -n "${LOOP_FAIL_RUN:-}" && "$rid" == "$LOOP_FAIL_RUN" ]]; then
  echo "$(now) end $rid rc=107 (injected; real k6 rc=$rc)" >> "$LOOP_WORK/k6.log"; exit 107
fi
echo "$(now) end $rid rc=$rc" >> "$LOOP_WORK/k6.log"; exit "$rc"
SH
chmod +x "$ROOT/run.sh" "$ROOT/deployment/local/local-infra.sh" "$WORK/shim/psql" "$WORK/bin/k6"
# bench_hygiene only needs the user DB port to accept a TCP connection before calling (stubbed) psql
python3 -c '
import socket
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.1", 54321)); s.listen(64)
while True:
    c, _ = s.accept(); c.close()' &
DBPID=$!

export LOOP_WORK="$WORK" LOOP_PORT="$PORT" LOOP_REAL_K6="$REAL_K6" LOOP_FIXTURE="$WROOT/fixtures/sse_fixture_server.py"
campaign() {  # <log name> [VAR=value ...]
  local name="$1"; shift
  env "$@" PATH="$WORK/shim:$PATH" K6_BIN="$WORK/bin/k6" AI_CAMPAIGN_ROOT="$WORK/campaigns" AI_CAMPAIGN_ID=loop \
    AI_BASE_URL="http://127.0.0.1:$PORT" AI_READINESS_GRACE=1 AI_HEALTH_TIMEOUT_SECS=30 \
    bash "$WROOT/run.sh" campaign > "$WORK/$name.out" 2>&1
}
starts() { local n; n="$(grep -c " start " "$WORK/k6.log" 2>/dev/null)"; echo "${n:-0}"; }
ledger_count() { python3 - "$CDIR/ledger.jsonl" "$1" "$2" <<'PY'
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])] if len(sys.argv) > 1 else []
print(sum(1 for r in rows if r["run_id"] == sys.argv[2] and (sys.argv[3] == "*" or r["status"] == sys.argv[3])))
PY
}

# ---- 3. the planned order (dry run of the same command) ------------------------------------------------------
campaign dry AI_DRY_RUN=1
ORDER=()
while IFS= read -r rid; do ORDER+=("$rid"); done < <(awk -F'\t' 'NR > 1 { print $2 }' "$CDIR/plan.tsv")
check "fixture plan has 9 runs in 3 boots" '[[ ${#ORDER[@]} -eq 9 ]] && grep -q "total runs: 9 in 3 JVM boots" "$WORK/dry.out"'
R1="${ORDER[0]}"; R2="${ORDER[1]}"; R3="${ORDER[2]}"
check "first boot is async-pinned: W1 n1, W1 n2, then W2 n1" \
  '[[ "$R1" == *W1.async-pinned*n1 && "$R2" == *W1.async-pinned*n2 && "$R3" == *W2.async-pinned*n1 ]]'

# ---- 4. phase 1: k6 exits 107 on run 2 --------------------------------------------------------------------
campaign phase1 LOOP_FAIL_RUN="$R2"; rc1=$?
check "phase 1 exits non-zero" '[[ $rc1 -ne 0 ]]'
check "phase 1 reports the infrastructure stop" 'grep -q "campaign stopped on infrastructure failure: ${R2} attempt 1: k6 exited 107" "$WORK/phase1.out"'
check "run 1 recorded ok" '[[ "$(ledger_count "$R1" ok)" == 1 ]]'
check "run 2 attempt 1 recorded failed with the k6 exit in the note" \
  'grep "\"run_id\": \"$R2\"" "$CDIR/ledger.jsonl" | grep -q "\"status\": \"failed\".*infrastructure failure: k6 exited 107"'
check "the next run never started (no k6 start, no attempt dir, no command, no ledger line)" \
  '[[ "$(starts)" == 2 && ! -e "$CDIR/runs/$R3" && "$(grep -c run_bench.sh "$CDIR/commands.tsv")" == 2 && "$(wc -l < "$CDIR/ledger.jsonl" | tr -d " ")" == 2 ]]'
check "no other boot started (one stack up, then down from the exit trap)" \
  '[[ "$(grep -c " local up " "$WORK/stack.log")" == 1 && "$(tail -1 "$WORK/stack.log" | grep -c " local down async ")" == 1 && ! -f "$WORK/fixture.pid" ]]'
check "managed infra torn down by the exit trap" 'grep -q "^down " "$WORK/infra.log"'
python3 - "$WORK" <<'PY' && ok "the fixture served nothing after the failed run's k6 ended" || bad "requests served after the failed run"
import glob, json, sys
w = sys.argv[1]
end = max(float(l.split()[0]) for l in open(f"{w}/k6.log") if " end " in l)
served = [x for f in glob.glob(f"{w}/served-*.json") for x in json.load(open(f))]
sys.exit(0 if served and max(x["t"] for x in served) <= end + 0.5 else 1)
PY
A2="$CDIR/runs/$R2/attempt-1"
RD="$(ls -d "$A2"/results_* 2>/dev/null | head -1)"
check "failed attempt keeps its raw artifacts (summary, outcomes, prom, validation, driver log)" \
  '[[ -n "$RD" && -s "$RD/4_2_outcomes.jsonl.gz" && -s "$RD/4_2_prom.csv" && -s "$A2/run_bench.out" ]] && grep -q "\"schema\": 2" "$RD/4_2.txt"'
check "validation records k6_exit_code=107" 'grep -qx "k6_exit_code=107" "$RD/4_2_validation.txt"'
check "provenance of the failed attempt says failed" 'grep -q "\"status\": \"failed\"" "$A2/provenance.json"'
check "status.txt written at the stop: done 1, retry 1, missing 7" \
  'grep -q "^done       1" "$CDIR/status.txt" && grep -q "^retry      1" "$CDIR/status.txt" && grep -q "^missing    7" "$CDIR/status.txt"'

# ---- 5. phase 2: resume with the same command; run 3 is saturated -----------------------------------------
campaign phase2 LOOP_SATURATE_RUN="$R3"; rc2=$?
check "phase 2 completes (exit 0)" '[[ $rc2 -eq 0 ]]'
check "run 1 was not repeated (one attempt, one ledger line)" \
  '[[ ! -e "$CDIR/runs/$R1/attempt-2" && "$(ledger_count "$R1" "*")" == 1 ]]'
check "run 2 re-ran as attempt-2 (ok); attempt-1 stays failed on disk" \
  '[[ "$(ledger_count "$R2" ok)" == 1 && -d "$CDIR/runs/$R2/attempt-2" && -s "$RD/4_2_outcomes.jsonl.gz" ]] && grep -q "\"status\": \"failed\"" "$A2/provenance.json"'
check "phase 2 started exactly the 8 runs not yet ok" '[[ "$(starts)" == 10 ]]'
check "all 9 planned runs are ok now" \
  '[[ "$(grep -c "\"status\": \"ok\"" "$CDIR/ledger.jsonl")" == 9 ]] && grep -q "^done       9" "$CDIR/status.txt"'
check "boots in plan order: async-pinned, async-handoff, reactive" \
  '[[ "$(grep " local up " "$WORK/stack.log" | awk "{print \$4}" | tr "\n" " ")" == "async async async reactive " ]]'
check "handoff boot exposed and passed the handoff dispatch mode" \
  'grep -q "preflight ok: tweebyte_pool_dispatch_mode_info{mode=\"handoff\"} == 1" "$WORK/phase2.out"'
S3="$(ls "$CDIR/runs/$R3/attempt-1"/results_*/4_1.txt 2>/dev/null | head -1)"
python3 - "$S3" <<'PY' && ok "saturated run is measured: HTTP 5xx and truncated 200s counted, validated successes kept" || bad "saturated run not measured: $(grep -o '"outcomes": {[^}]*' "$S3" | head -1)"
import json, sys
t = open(sys.argv[1]).read()
s = json.loads(t[t.index('{\n  "schema"'):t.rindex("}") + 1])
o = s["outcomes"]
sys.exit(0 if o["http_5xx"] > 0 and o["incomplete"] > 0 and o["success"] > 0 and s["errors"] == o["http_5xx"] + o["incomplete"] else 1)
PY
check "saturated run recorded ok and the campaign continued past it" \
  '[[ "$(ledger_count "$R3" ok)" == 1 && -d "$CDIR/runs/${ORDER[3]}/attempt-1" ]]'
check "analysis ingests the 9 ok attempts and skips the failed one" \
  'grep -q "Parsed 9 k6 runs" "$CDIR/analysis/ingest.log" && grep -q "skipped 1 run" "$CDIR/analysis/ingest.log"'
check "report separates the three arms" \
  '[[ "$(python3 -c "import csv,sys;print(\" \".join(sorted({r[\"arm\"] for r in csv.DictReader(open(sys.argv[1]))})))" "$CDIR/analysis/cells.csv")" == "async-handoff async-pinned reactive" ]]'

# ---- 6. phase 3: nothing left to run ------------------------------------------------------------------------
campaign phase3; rc3=$?
check "phase 3 runs nothing and exits 0" \
  '[[ $rc3 -eq 0 && "$(starts)" == 10 ]] && grep -q "nothing to run" "$WORK/phase3.out" && [[ "$(wc -l < "$CDIR/ledger.jsonl" | tr -d " ")" == 10 ]]'

if (( fail > 0 )); then
  for f in phase1 phase2 phase3; do echo "---- tail of $f.out"; tail -15 "$WORK/$f.out" 2>/dev/null; done
fi
echo "---- $pass passed, $fail failed"
[[ $fail -eq 0 ]]
