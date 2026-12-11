#!/usr/bin/env bash
# End-to-end smoke test of the REAL campaign execute/resume loop (run.sh campaign -> campaign.sh -> plan.py ->
# run_bench.sh -> real k6 + script.js) against the loopback SSE fixture. No stack, no database, no timed load:
# the campaign definition is replaced by an 11-run fixture matrix (1/2/2/3 s phases at 4 rps) in 3 boots, with a
# locked transition point that needs n=3 where the primary cell has n=2 (2 shared runs + 1 extra per arm).
#
#   K6_BIN=/path/to/k6 JAVA_HOME=<JDK 21> bash testing/performance/k6/workloads/ai-stream-summarize/test/test_campaign_loop.sh
#
# Phases (each one is the same `run.sh campaign` command):
#   1  k6 exits 107 on run 2 after writing complete-looking artifacts -> stop before run 3; raw artifacts kept
#   2  resume: run 1 skipped, run 2 attempt 2; user-service (the W2 tool user) is DOWN at run 3's readiness gate
#      -> stop as an infrastructure failure, not a measurement
#   3  resume: run 3 is saturated (HTTP 503s + truncated 200s) and is measured; the campaign continues; the tool
#      user dies DURING the reactive W2 run -> post-run dependency check fails -> stop, that run recorded failed
#   4  resume with AI_MAX_ATTEMPTS=1: the failed run is exhausted and not retried; the last pending run runs;
#      exit 4 INCOMPLETE, analysis/INCOMPLETE and status.cells.tsv name the incomplete cell
#   5  resume with the default AI_MAX_ATTEMPTS=2: the exhausted run gets attempt 2 -> complete, exit 0
#   6  resume: nothing runs, exit 0
# Needs: k6 v1.7.1 (repo pin), python3, JDK 21 (JAVA_HOME or AI_JAVA_HOME) and the analysis jar (built with Maven
# when missing). The working copy lives in a temp dir outside any git checkout; the repository is never written to.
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
c["pool_sweep"] = False
c["transition"] = {"locked": True, "arms": ["async-pinned", "reactive"], "reps": 3, "workloads": ["W1"], "rates": {"W1": [4]}}
json.dump(c, open(f"{d}/campaign.json", "w"), indent=2)
PY

# ---- 2. stubs: stack = the SSE fixture, infra = no-op, psql = no-op, lsof = fake, k6 = real k6 + faults -------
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
# stub of ./run.sh local up|down <stack> benchmark ...: the "stack" is the SSE fixture (it also serves user-service)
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
# Model the benchmark host backlog for this synthetic loop only; never change kernel settings.
cat > "$WORK/shim/sysctl" <<'SH'
#!/bin/sh
if [ "$*" = "-n kern.ipc.somaxconn" ]; then
    echo 4096
    exit 0
fi
exec /usr/sbin/sysctl "$@"
SH
chmod +x "$WORK/shim/sysctl"
# fake lsof: every listener is a host python process (the fixture and the DB-port stand-in)
printf '#!/bin/sh\necho p4242; echo cpython3\n' > "$WORK/shim/lsof"
cat > "$WORK/bin/k6" <<'SH'
#!/usr/bin/env bash
# real k6; for `run`: per-run fixture behaviour, an optional injected non-zero exit, an optional dependency death
[[ "${1:-}" == run ]] || exec "$LOOP_REAL_K6" "$@"
rid=""; for a in "$@"; do case "$a" in RUN_ID=*) rid="${a#RUN_ID=}" ;; esac; done
now() { python3 -c 'import time;print(time.time())'; }
if [[ -n "${LOOP_SATURATE_RUN:-}" && "$rid" == "$LOOP_SATURATE_RUN" ]]; then echo saturate; else echo normal; fi > "$LOOP_WORK/control"
echo "$(now) start $rid" >> "$LOOP_WORK/k6.log"
"$LOOP_REAL_K6" "$@"; rc=$?
# the W2 tool user (user-service) goes down right after this run's load ends
if [[ -n "${LOOP_DEP_DOWN_AFTER:-}" && "$rid" == "$LOOP_DEP_DOWN_AFTER" ]]; then echo user-down > "$LOOP_WORK/control"; fi
if [[ -n "${LOOP_FAIL_RUN:-}" && "$rid" == "$LOOP_FAIL_RUN" ]]; then
  echo "$(now) end $rid rc=107 (injected; real k6 rc=$rc)" >> "$LOOP_WORK/k6.log"; exit 107
fi
echo "$(now) end $rid rc=$rc" >> "$LOOP_WORK/k6.log"; exit "$rc"
SH
chmod +x "$ROOT/run.sh" "$ROOT/deployment/local/local-infra.sh" "$WORK/shim/psql" "$WORK/shim/lsof" "$WORK/bin/k6"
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
  [[ -f "$WORK/control.next" ]] && mv "$WORK/control.next" "$WORK/control"
  env "$@" PATH="$WORK/shim:$PATH" K6_BIN="$WORK/bin/k6" AI_CAMPAIGN_ROOT="$WORK/campaigns" AI_CAMPAIGN_ID=loop \
    AI_BASE_URL="http://127.0.0.1:$PORT" AI_USER_SERVICE_URL="http://127.0.0.1:$PORT/" AI_NATIVE_INFRA_PORTS=54321 \
    AI_READINESS_GRACE=1 AI_HEALTH_TIMEOUT_SECS=30 AI_DEPENDENCY_WAIT_SECS=2 \
    bash "$WROOT/run.sh" campaign > "$WORK/$name.out" 2>&1
}
starts() { local n; n="$(grep -c " start " "$WORK/k6.log" 2>/dev/null)"; echo "${n:-0}"; }
ledger_count() { python3 - "$CDIR/ledger.jsonl" "$1" "$2" <<'PY'
import json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
print(sum(1 for r in rows if r["run_id"] == sys.argv[2] and (sys.argv[3] == "*" or r["status"] == sys.argv[3])))
PY
}
note_of() { python3 -c "import json,sys;print([json.loads(l) for l in open(sys.argv[1]) if json.loads(l)['run_id']==sys.argv[2]][-1]['note'])" "$CDIR/ledger.jsonl" "$1"; }

# ---- 3. the planned order (dry run of the same command) ------------------------------------------------------
campaign dry AI_DRY_RUN=1
ORDER=()
while IFS= read -r rid; do ORDER+=("$rid"); done < <(awk -F'\t' 'NR > 1 { print $2 }' "$CDIR/plan.tsv")
pick() { local p; for p in "${ORDER[@]}"; do [[ "$p" == $1 ]] && { echo "$p"; return; }; done; }
R1="$(pick 'primary.W1.async-pinned.*n1')"; R2="$(pick 'primary.W1.async-pinned.*n2')"; R3="$(pick 'primary.W2.async-pinned.*n1')"
RT="$(pick 'transition.W1.async-pinned.*n3')"; RW2="$(pick 'primary.W2.reactive.*n1')"
check "fixture plan: 11 runs in 3 boots, the transition cell adds only rep 3 per arm" \
  '[[ ${#ORDER[@]} -eq 11 ]] && grep -q "total runs: 11 in 3 JVM boots" "$WORK/dry.out" && [[ -n "$RT" && -z "$(pick "transition.*n1")" ]]'
check "dry run shows the shared transition cell (n=3 needs 2 primary reps + 1 extra)" \
  'grep -q "topped-up transition     W1 async-pinned sse r4 p400 k150 canonical mock: needs n=3, shares primary reps 1-2, adds 1" "$WORK/dry.out"'
check "the alias map lists the 2 shared primary runs per arm under the transition label" \
  '[[ "$(grep -c "loop.transition" "$CDIR/plan.reuse-map.tsv")" == 4 ]]'
check "first boot runs W1 n1, W1 n2, W2 n1, then the transition rep" \
  '[[ "${ORDER[0]}" == "$R1" && "${ORDER[1]}" == "$R2" && "${ORDER[2]}" == "$R3" && "${ORDER[3]}" == "$RT" ]]'

# ---- 4. phase 1: k6 exits 107 on run 2 --------------------------------------------------------------------
campaign phase1 LOOP_FAIL_RUN="$R2"; rc=$?
check "phase 1 exits non-zero and reports the infrastructure stop" \
  '[[ $rc -ne 0 ]] && grep -q "campaign stopped on infrastructure failure: ${R2} attempt 1: k6 exited 107" "$WORK/phase1.out"'
check "run 1 ok; run 2 attempt 1 failed with the k6 exit in the ledger note" \
  '[[ "$(ledger_count "$R1" ok)" == 1 && "$(note_of "$R2")" == "infrastructure failure: k6 exited 107" ]]'
check "the next run never started (no k6 start, no attempt dir, no command, no ledger line)" \
  '[[ "$(starts)" == 2 && ! -e "$CDIR/runs/$R3" && "$(grep -c run_bench.sh "$CDIR/commands.tsv")" == 2 && "$(wc -l < "$CDIR/ledger.jsonl" | tr -d " ")" == 2 ]]'
check "only the first boot started; the exit trap stopped it and the infra" \
  '[[ "$(grep -c " local up " "$WORK/stack.log")" == 1 && "$(tail -1 "$WORK/stack.log" | grep -c " local down async ")" == 1 ]] && grep -q "^down " "$WORK/infra.log"'
A2="$CDIR/runs/$R2/attempt-1"; RD="$(ls -d "$A2"/results_* 2>/dev/null | head -1)"
check "failed attempt keeps its raw artifacts and records k6_exit_code=107" \
  '[[ -n "$RD" && -s "$RD/4_2_outcomes.jsonl.gz" && -s "$RD/4_2_prom.csv" && -s "$A2/run_bench.out" ]] && grep -q "\"schema\": 2" "$RD/4_2.txt" && grep -qx "k6_exit_code=107" "$RD/4_2_validation.txt"'
check "environment.json recorded at the first real run" '[[ -s "$CDIR/environment.json" ]] && grep -q "\"java\"" "$CDIR/environment.json"'
check "each boot verified its listeners are host processes" 'grep -q "native listener ok: tweet-service" "$WORK/phase1.out"'

# ---- 5. phase 2: resume; the W2 tool user is down at run 3's readiness gate ---------------------------------
echo normal > "$WORK/control"
campaign phase2 LOOP_DEP_DOWN_AFTER="$R2"; rc=$?
check "run 2 re-ran as attempt 2 and is ok; attempt 1 stays failed on disk" \
  '[[ "$(ledger_count "$R2" ok)" == 1 && -d "$CDIR/runs/$R2/attempt-2" && -s "$RD/4_2_outcomes.jsonl.gz" ]]'
check "a dead W2 dependency stops the campaign as infrastructure, not as measured saturation" \
  '[[ $rc -ne 0 ]] && grep -q "infrastructure failure: readiness gate failed before the run (cell_status=READINESS_FAIL: dependency tool-user" "$WORK/phase2.out"'
check "run 3 is recorded failed and never reached k6" \
  '[[ "$(ledger_count "$R3" failed)" == 1 ]] && ! grep -q "start $R3" "$WORK/k6.log"'
check "run 1 was not repeated" '[[ ! -e "$CDIR/runs/$R1/attempt-2" && "$(ledger_count "$R1" "*")" == 1 ]]'

# ---- 6. phase 3: resume; run 3 saturated (measured); the tool user dies during the reactive W2 run ----------
echo normal > "$WORK/control"
campaign phase3 LOOP_SATURATE_RUN="$R3" LOOP_DEP_DOWN_AFTER="$RW2"; rc=$?
S3="$(ls "$CDIR/runs/$R3/attempt-2"/results_*/4_1.txt 2>/dev/null | head -1)"
python3 - "$S3" <<'PY' && ok "saturated run is measured: HTTP 5xx and truncated 200s counted, validated successes kept" || bad "saturated run not measured"
import json, sys
t = open(sys.argv[1]).read()
s = json.loads(t[t.index('{\n  "schema"'):t.rindex("}") + 1])
o = s["outcomes"]
sys.exit(0 if o["http_5xx"] > 0 and o["incomplete"] > 0 and o["success"] > 0 and s["errors"] == o["http_5xx"] + o["incomplete"] else 1)
PY
check "saturated run recorded ok and the campaign continued past it" '[[ "$(ledger_count "$R3" ok)" == 1 && -d "$CDIR/runs/$RT/attempt-1" ]]'
check "a dependency that died during a run stops the campaign and fails that run" \
  '[[ $rc -ne 0 && "$(ledger_count "$RW2" failed)" == 1 ]] && grep -q "a scoped dependency was down after the run" "$WORK/phase3.out"'
check "the post-run check is recorded in the run's validation file" \
  'grep -q "^dependency_post_check=FAIL dependency tool-user" "$CDIR/runs/$RW2/attempt-1"/results_*/4_1_validation.txt'

# ---- 7. phase 4: AI_MAX_ATTEMPTS=1 -> the failed run is exhausted; the campaign must say INCOMPLETE ---------
echo normal > "$WORK/control"
before="$(starts)"
campaign phase4 AI_MAX_ATTEMPTS=1; rc=$?
check "exhausted run is not retried; the remaining run runs; exit 4 INCOMPLETE (never 'campaign complete')" \
  '[[ $rc -eq 4 && "$(starts)" == "$((before + 1))" && "$(ledger_count "$RW2" "*")" == 1 ]] && grep -q "campaign INCOMPLETE" "$WORK/phase4.out" && ! grep -q "campaign complete" "$WORK/phase4.out"'
check "status names the exhausted run and the incomplete cell" \
  'grep -q "^INCOMPLETE: 10/11 planned runs recorded ok (exhausted=1)" "$CDIR/status.txt" && grep -q "exhausted $RW2" "$CDIR/status.txt" && grep -q "NO$" "$CDIR/status.cells.tsv"'
check "the analysis outputs are marked partial (analysis/INCOMPLETE)" '[[ -s "$CDIR/analysis/INCOMPLETE" ]]'

# ---- 8. phase 5: default attempts -> the run is retried and the campaign completes ---------------------------
campaign phase5; rc=$?
check "phase 5 retries the run (attempt 2) and completes with exit 0" \
  '[[ $rc -eq 0 && "$(ledger_count "$RW2" ok)" == 1 ]] && grep -q "campaign complete: every planned run is recorded ok" "$WORK/phase5.out" && [[ ! -e "$CDIR/analysis/INCOMPLETE" ]]'
check "all 11 planned runs are ok and every cell is complete" \
  'grep -q "^complete: all 11 planned runs recorded ok" "$CDIR/status.txt" && ! grep -q "NO$" "$CDIR/status.cells.tsv"'
check "the handoff boot verified the handoff dispatch mode" \
  'grep -q "preflight ok: tweebyte_pool_dispatch_mode_info{mode=\"handoff\"} == 1" "$WORK/phase3.out"'
check "analysis ingests the 11 ok attempts once each, skips failed attempts, and adds the 4 shared rows" \
  'grep -q "Parsed 11 k6 runs" "$CDIR/analysis/ingest.log" && grep -q "shared runs: 4 extra row(s)" "$CDIR/analysis/ingest.log" && grep -q "skipped 3 run" "$CDIR/analysis/ingest.log"'
python3 - "$CDIR/analysis/cells.csv" <<'PY' && ok "transition cells have n=3 (2 shared primary runs + 1 own) on both arms; primary keeps n=2" || bad "transition/primary cell counts"
import csv, sys
rows = [r for r in csv.DictReader(open(sys.argv[1])) if r["workload"] == "W1" and r["arm"] in ("async-pinned", "reactive")]
got = sorted((r["campaign"], r["arm"], r["n_runs"]) for r in rows)
want = sorted([("loop.primary", "async-pinned", "2"), ("loop.primary", "reactive", "2"),
               ("loop.transition", "async-pinned", "3"), ("loop.transition", "reactive", "3")])
print(got) if got != want else None
sys.exit(0 if got == want else 1)
PY

# ---- 9. phase 6: nothing left to run ------------------------------------------------------------------------
before="$(starts)"
campaign phase6; rc=$?
check "phase 6 runs nothing and exits 0" '[[ $rc -eq 0 && "$(starts)" == "$before" ]] && grep -q "no pending run" "$WORK/phase6.out"'
check "environment unchanged across all resumes" 'grep -q "runtime environment matches" "$WORK/phase6.out"'

if (( fail > 0 )); then
  for f in phase1 phase2 phase3 phase4 phase5; do echo "---- tail of $f.out"; tail -12 "$WORK/$f.out" 2>/dev/null; done
fi
echo "---- $pass passed, $fail failed"
[[ $fail -eq 0 ]]
