#!/usr/bin/env bash
# Standard AI-streaming campaign orchestrator. SOURCED by run.sh (profile `campaign`); it reuses
# run.sh's log/die/start_stack/stop_stack/wait_for_service/assert_effective_config helpers.
# bash 3.2 compatible (macOS default).
#
#   ./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign             # run it all
#   AI_DRY_RUN=1 ./testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign  # list + estimate
#
# Re-running the SAME command resumes: runs already recorded ok with matching code and effective
# configuration are skipped; missing or failed runs are executed in a NEW attempt directory.
# Nothing recorded earlier is overwritten. Planning, run ids, fingerprints and the ledger live in
# campaign/plan.py; statistics stay in the Java analysis module.

CAMPAIGN_PLAN_PY="${SCRIPT_DIR}/campaign/plan.py"
CURRENT_RUN_ID=""
CURRENT_ATTEMPT=""
CAMPAIGN_INFRA_FAILURE=""

campaign_usage() {
  cat <<'EOF'
Usage:
  run.sh campaign [--dry-run]

Runs the whole standard campaign with one command (native-local Mac only: host JVMs, host k6, host
Postgres/Redis/Vault; the live probe adds Qwen3.5-4B-MLX-4bit on a host mlx_lm.server):
  primary         the 108 historical W0/W1/W2 cells on original MVC (async, pinned) and WebFlux with their
                  repetitions (RESULTS.md 4.2/4.3), plus the MVC handoff arm (complete W0 grid, W1/W2 knees)
  transition      matched MVC-pinned/WebFlux points on both sides of each H1 transition [lock after the pilot]
  probe-output    output-length probe (W1, tokens 64/150/400)            [RESULTS.md 4.4]
  probe-buffered  buffered W1 control                                    [RESULTS.md 4.5]
  pool-sweep      MVC pool T=200/400/800, rates bracketing the knees     [lock after the pilot]
  probe-live      low-rate live prompt-length probe, the 11 runs of      [RESULTS.md 4.6]
A cell needed by two groups with the same configuration and protocol runs once and counts in both.

Environment:
  AI_DRY_RUN=1 or --dry-run   emit the exact run list + estimated time and exit (no stack, no k6)
  AI_DRY_RUN_STRICT=1         with a dry run, exit 2 when a required input is missing
  AI_CAMPAIGN_CONFIG=pilot    the small pilot (campaign/pilot.json, id tweebyte-pilot-v1) instead of the standard one
  AI_CAMPAIGN_ID=<id>         campaign identity (default per definition); resume = same id
  AI_POOL_SWEEP_FILE=<path>   pool-sweep rates file (default campaign/pool-sweep.json)
  AI_TRANSITION_FILE=<path>   transition points file (default campaign/transition.json)
  AI_MAX_ATTEMPTS=<n>         attempts per run before it is reported exhausted (default 2)
  AI_USER_SERVICE_URL=<url>   user-service for the W2 tool-user readiness check (default http://localhost:9091/)
  AI_JAVA_HOME=<dir>          JDK 21 to use (default: the pinned sdkman Temurin 21.0.7 when present)
  LIVE_LLM_BASE_URL, LIVE_LLM_MODEL, LIVE_LLM_MAX_TOKENS   required for probe-live (preflight fails without them)
  AI_EST_<NAME>=<secs>        override a time-estimate assumption (see the dry-run output)
Exit status: 0 complete, 4 INCOMPLETE (a planned run is not recorded ok), 1 stopped on an error.
EOF
}

campaign_plan() { python3 "$CAMPAIGN_PLAN_PY" "$@"; }

campaign_attempt_status() {
  # <attempt_dir> <run_bench_exit> -> ok | quarantined | failed
  local dir="$1" rc="$2" val cs k6rc dep
  val="$(ls "$dir"/results_*/*_validation.txt 2>/dev/null | head -1)"
  [[ "$rc" == "0" && -n "$val" ]] || { echo failed; return; }
  # a non-zero k6 exit is never a measurement, whatever artifacts it left behind
  k6rc="$(sed -n 's/^k6_exit_code=//p' "$val" | head -1)"
  [[ -z "$k6rc" || "$k6rc" == "0" ]] || { echo failed; return; }
  # a scoped dependency (W2 user-service, live model) that was down after the run makes its failures infrastructure
  dep="$(sed -n 's/^dependency_post_check=//p' "$val" | head -1)"
  [[ -z "$dep" || "$dep" == "ok" ]] || { echo failed; return; }
  cs="$(sed -n 's/^cell_status=//p' "$val" | head -1)"
  if [[ "$cs" != "OK" ]]; then
    case "$cs" in TRANSPORT_LIMITED|CONTAMINATED) echo quarantined ;; *) echo failed ;; esac
    return
  fi
  # an OK cell must also carry the retained evidence: the k6 summary JSON and the raw outcomes
  if ! ls "$dir"/results_*/*_outcomes.jsonl* >/dev/null 2>&1; then echo failed; return; fi
  if ! grep -q '"schema": 2' "$dir"/results_*/*.txt 2>/dev/null; then echo failed; return; fi
  echo ok
}

campaign_attempt_infra_failure() {
  # <attempt_dir> <run_bench_exit> -> the reason when the attempt shows an INFRASTRUCTURE failure, empty
  # when the run was measured. The campaign stops on any reason so no further run starts against a broken
  # load generator, driver or SUT. Saturation is measured, not infrastructure: HTTP 4xx/5xx, truncated
  # 200s (incomplete) and transport limits under load (TRANSPORT_LIMITED) return empty.
  local dir="$1" rc="$2" val cs k6rc dep detail
  if [[ "$rc" != "0" ]]; then echo "run_bench.sh exited ${rc}"; return; fi
  val="$(ls "$dir"/results_*/*_validation.txt 2>/dev/null | head -1)"
  if [[ -z "$val" ]]; then echo "no validation record: the driver did not finish the run"; return; fi
  k6rc="$(sed -n 's/^k6_exit_code=//p' "$val" | head -1)"
  if [[ -n "$k6rc" && "$k6rc" != "0" ]]; then echo "k6 exited ${k6rc}"; return; fi
  dep="$(sed -n 's/^dependency_post_check=//p' "$val" | head -1)"
  if [[ -n "$dep" && "$dep" != "ok" ]]; then echo "a scoped dependency was down after the run (${dep#FAIL })"; return; fi
  cs="$(sed -n 's/^cell_status=//p' "$val" | head -1)"
  detail="$(sed -n 's/^readiness_detail=//p' "$val" | head -1)"
  case "$cs" in
    READINESS_FAIL) echo "readiness gate failed before the run (cell_status=READINESS_FAIL${detail:+: ${detail}})"; return ;;
    CONTAMINATED) echo "connections were refused during the run, the SUT stopped listening (cell_status=CONTAMINATED)"; return ;;
    "") echo "the validation record has no cell_status"; return ;;
    OK)
      if ! ls "$dir"/results_*/*_outcomes.jsonl* >/dev/null 2>&1; then echo "the raw outcome log is missing"; return; fi
      if ! grep -q '"schema": 2' "$dir"/results_*/*.txt 2>/dev/null; then echo "the k6 summary (schema 2) is missing"; return; fi
      ;;
  esac
}

campaign_execute_run() {
  local run_id="$1" adir attempt rc status infra
  local -a argv=()
  adir="$(campaign_plan begin --campaign-dir "$CDIR" --run-id "$run_id")" || die "cannot open attempt for ${run_id}"
  attempt="${adir##*attempt-}"
  CURRENT_RUN_ID="$run_id"; CURRENT_ATTEMPT="$attempt"
  while IFS= read -r -d '' a; do argv+=("$a"); done < <(campaign_plan argv --campaign-dir "$CDIR" --run-id "$run_id" --results-root "$adir")
  log "RUN ${run_id} attempt=${attempt} -> ${adir}"
  export BENCHMARK_TOPOLOGY="$TOPOLOGY"
  printf '%s\t%s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "${argv[*]}" >> "$COMMAND_LOG"
  set +e
  "${argv[@]}" > "$adir/run_bench.out" 2>&1
  rc=$?
  set -e
  status="$(campaign_attempt_status "$adir" "$rc")"
  infra="$(campaign_attempt_infra_failure "$adir" "$rc")"
  campaign_plan end --campaign-dir "$CDIR" --run-id "$run_id" --attempt "$attempt" --status "$status" --exit-code "$rc" \
    --note "${infra:+infrastructure failure: ${infra}}" || true
  log "RUN ${run_id} attempt=${attempt} status=${status} exit=${rc}${infra:+ infrastructure failure: ${infra}}"
  CURRENT_RUN_ID=""; CURRENT_ATTEMPT=""
  if [[ "${AI_W0_CHECKPOINTS:-0}" == "1" ]]; then
    case "$run_id" in
      primary.W0.async-pinned.sse.r75.p400.k150.canonical.mock.n1|primary.W0.async-pinned.sse.r210.p400.k150.canonical.mock.n1)
        local checkpoint
        if checkpoint="$(python3 "${SCRIPT_DIR}/campaign/w0_checkpoint.py" "$adir" "${SCRIPT_DIR}/analysis" "$run_id" "$status" 2>&1)"; then
          log "CHECKPOINT PASS $run_id: $checkpoint"
        else
          log "CHECKPOINT STOP $run_id: $checkpoint"
          campaign_plan status --campaign-dir "$CDIR" > "$CDIR/status.txt" 2>&1 || true
          die "W0 environment checkpoint failed; no next run was started; evidence kept in $adir"
        fi
        ;;
    esac
  fi
  if [[ -n "$infra" ]]; then
    CAMPAIGN_INFRA_FAILURE="${run_id} attempt ${attempt}: ${infra}; evidence kept in ${adir}"
  fi
}

campaign_boot_group() {
  # <boot_key> <run ids...>
  local key="$1"; shift
  local -a ids=("$@")
  eval "$(campaign_plan boot --campaign-dir "$CDIR" --boot-key "$key")"
  # per-boot knobs consumed by start_stack/assert_effective_config
  AI_QUEUE_CAPACITY="$BOOT_QUEUE"
  AI_REJECT_POLICY="$BOOT_REJECT"
  AI_BACKEND_EFFECTIVE="$BOOT_BACKEND"
  EXTRA_TWEET_JVM_ARGS="$BOOT_JVM_ARGS"
  export AI_MOCK_TOKENS="$BOOT_MOCK_TOKENS"
  log "BOOT arm=${BOOT_ARM} pool=${BOOT_POOL} tokens=${BOOT_TOKENS} backend=${BOOT_BACKEND} jvm_args='${BOOT_JVM_ARGS}' runs=${#ids[@]}"
  start_stack "$BOOT_STACK" "$BOOT_POOL" "$BOOT_TOKENS"
  wait_for_service
  assert_effective_config "$BOOT_STACK" "$BOOT_POOL" "$BOOT_TOKENS"
  # shellcheck source=/dev/null
  source "${SCRIPT_DIR}/lib/preflight.sh"
  campaign_assert_native "$BOOT_BACKEND"
  local snap
  snap="$(prom_snapshot "$ACTUATOR_URL")" || die "cannot scrape ${ACTUATOR_URL} for the boot preflight"
  if [[ "$BOOT_STACK" == "async" ]]; then
    # NEVER skippable: the arm label is only trustworthy if the running JVM says so.
    preflight_dispatch_mode "$snap" "$BOOT_EXPECTED_DISPATCH" \
      || die "dispatch-mode preflight failed for arm ${BOOT_ARM}; refusing to measure an unverified arm"
    log "preflight ok: tweebyte_pool_dispatch_mode_info{mode=\"${BOOT_EXPECTED_DISPATCH}\"} == 1"
    preflight_mvc_evidence_series "$snap" "" "$BOOT_EXPECTED_DISPATCH" 2>&1 | while IFS= read -r l; do log "$l"; done
  else
    # WebFlux: its own in-flight gauge only. No MVC-specific series is required or expected.
    preflight_reactive_inflight "$snap" || die "reactive in-flight preflight failed"
    log "preflight ok: tweebyte_reactive_inflight_streams present (reactive terminal counts are not emitted: reported unavailable)"
  fi
  local id
  for id in "${ids[@]}"; do
    campaign_execute_run "$id"
    if [[ -n "$CAMPAIGN_INFRA_FAILURE" ]]; then
      # Stop before the next run. The EXIT trap stops this stack and the managed infra; nothing is deleted.
      campaign_plan status --campaign-dir "$CDIR" > "$CDIR/status.txt" 2>&1 || true
      die "campaign stopped on infrastructure failure: ${CAMPAIGN_INFRA_FAILURE}. Fix the cause and re-run the same command to resume (runs recorded ok are kept and skipped)."
    fi
  done
  stop_stack "$BOOT_STACK"
  EXTRA_TWEET_JVM_ARGS=""
}

url_port() {
  python3 -c 'import sys, urllib.parse as u; p = u.urlsplit(sys.argv[1]); print(p.port or (443 if p.scheme == "https" else 80))' "$1"
}

campaign_assert_native() {
  # <boot backend>. Every measured listener must be a host process: tweet-service and user-service JVMs, host
  # Postgres/Redis/Vault and, for live boots, the host mlx_lm.server. Docker Desktop's forwarder refuses the boot.
  # Without lsof (only possible off macOS; the macOS preflight requires it) the check is reported, not enforced.
  local backend="$1" port label names rc
  local -a checks=("$(url_port "$BENCH_URL") tweet-service" "$(url_port "${AI_USER_SERVICE_URL:-http://localhost:9091/}") user-service")
  for port in ${AI_NATIVE_INFRA_PORTS:-54321 54322 54323 63790 8200}; do checks+=("${port} infra"); done
  if [[ "$backend" == "live" ]]; then checks+=("$(url_port "$LIVE_LLM_BASE_URL") mlx_lm.server"); fi
  for port in "${checks[@]}"; do
    label="${port#* }"; port="${port%% *}"
    rc=0; names="$(preflight_native_listener "$port" "$label" 2>&1)" || rc=$?
    case "$rc" in
      0) log "native listener ok: ${label} :${port} (${names% })" ;;
      2) log "WARN: ${names}" ;;
      *) die "native-local check failed: ${names}" ;;
    esac
  done
}

campaign_analyze() {
  # <status exit code>. Existing Java pipeline: ingest -> report -> plot, then the matplotlib figures and the
  # live-probe record. A run shared by two groups (plan.reuse-map.tsv) is ingested once per label. An INCOMPLETE
  # campaign (status exit 4) is marked in analysis/INCOMPLETE so partial outputs never look final.
  local status_rc="${1:-0}" ana="${SCRIPT_DIR}/analysis" jar out="$CDIR/analysis"
  mkdir -p "$out"
  cp "$CDIR/status.txt" "$out/COMPLETENESS.txt" 2>/dev/null || true
  cp "$CDIR/status.cells.tsv" "$out/status.cells.tsv" 2>/dev/null || true
  if [[ "$status_rc" == "4" ]]; then
    { echo "INCOMPLETE campaign: not every planned run is recorded ok. Outputs here are partial."; cat "$CDIR/status.txt"; } > "$out/INCOMPLETE"
  else
    rm -f "$out/INCOMPLETE"
  fi
  jar="$ana/target/analysis-0.0.1-SNAPSHOT.jar"
  if [[ ! -f "$jar" ]]; then
    (cd "$ana" && mvn -q -B -DskipTests package) || { log "WARN: analysis build failed; raw evidence is intact under ${CDIR}/runs"; return 0; }
  fi
  java -jar "$jar" ingest --results-root "$CDIR/runs" --out "$out/runs.csv" \
    --campaign-manifest "$ana/campaign-manifest.tsv" --campaign-aliases "$CDIR/plan.reuse-map.tsv" | tee "$out/ingest.log" || return 0
  java -jar "$jar" report --runs-csv "$out/runs.csv" --out "$out/cells.csv" | tee "$out/report.log" || return 0
  java -jar "$jar" plot --stats-csv "$out/cells.csv" --out-dir "$out/figures" | tee "$out/plot.log" || true
  python3 "$ana/gen-figures.py" --cells-csv "$out/cells.csv" --out-dir "$out/figures-draft" || true
  python3 "$ana/live-probe-table.py" --runs-csv "$out/runs.csv" --out "$out/live-probe.csv" | tee "$out/live-probe.log" || true
}

campaign_java_home() {
  # The services build and run on JDK 21. AI_JAVA_HOME wins; otherwise the rig's pinned sdkman Temurin 21.0.7
  # (see testing/performance/README.md); otherwise the caller's JAVA_HOME. The preflight rejects anything but 21.
  local pinned=/opt/homebrew/Cellar/sdkman-cli/5.19.0/libexec/candidates/java/21.0.7-tem
  if [[ -n "${AI_JAVA_HOME:-}" ]]; then
    export JAVA_HOME="$AI_JAVA_HOME"
  elif [[ -d "$pinned" ]]; then
    export JAVA_HOME="$pinned"
  fi
  if [[ -n "${JAVA_HOME:-}" ]]; then export PATH="$JAVA_HOME/bin:$PATH"; fi
}

campaign_on_exit() {
  # <exit status>. Closes a run that was still open, then hands the SAME status to run.sh's on_exit,
  # which stops the managed stack only for a non-zero status. ( exit N ) || on_exit sets $? for on_exit
  # without tripping errexit inside the trap.
  local status="${1:-0}"
  if [[ -n "$CURRENT_RUN_ID" && -n "$CURRENT_ATTEMPT" ]]; then
    campaign_plan end --campaign-dir "$CDIR" --run-id "$CURRENT_RUN_ID" --attempt "$CURRENT_ATTEMPT" \
      --status interrupted --exit-code "$status" --note "campaign runner exited" || true
  fi
  if [[ "$status" != "0" ]]; then
    ( exit "$status" ) || on_exit
  else
    true
    on_exit
  fi
}

campaign_main() {
  local arg dry="${AI_DRY_RUN:-0}"
  for arg in "$@"; do
    case "$arg" in
      --dry-run) dry=1 ;;
      -h|--help) campaign_usage; return 0 ;;
      both|async|reactive) die "the campaign takes no stack argument; arms are defined in campaign/arms.json" ;;
      *) die "unknown campaign argument '${arg}'" ;;
    esac
  done
  AI_CAMPAIGN_ID="$(campaign_plan id)" || die "cannot resolve the campaign id (AI_CAMPAIGN_CONFIG=${AI_CAMPAIGN_CONFIG:-standard}?)"
  export AI_CAMPAIGN_ID
  CDIR="$CAMPAIGN_ROOT/${AI_CAMPAIGN_ID}"
  mkdir -p "$CDIR"
  campaign_java_home

  if [[ "$dry" == "1" ]]; then
    local -a strict=()
    local rc=0
    [[ "${AI_DRY_RUN_STRICT:-0}" == "1" ]] && strict=(--strict)
    campaign_plan plan --campaign-dir "$CDIR" --list "${strict[@]}" || rc=$?
    echo
    echo "runtime environment (recorded in environment.json by the first real run, then pinned):"
    campaign_plan env --campaign-dir "$CDIR" --show || true
    echo
    echo "dry run only: manifest written to ${CDIR}/plan.{jsonl,tsv,summary.txt} and plan.{transition,reuse,reuse-map,collisions}.tsv; no stack was started and no load was generated"
    return "$rc"
  fi

  campaign_plan preflight --campaign-dir "$CDIR" || die "preflight failed (see PREFLIGHT lines above); nothing was started"
  campaign_plan plan --campaign-dir "$CDIR" --no-probe-network > "$CDIR/plan.stdout" || die "plan failed (code/config conflict with this campaign id?)"
  cat "$CDIR/plan.stdout"
  campaign_plan env --campaign-dir "$CDIR" || die "runtime environment check failed (see above); nothing was started"

  TOPOLOGY="${TOPOLOGY:-native-local}"
  source "$REPO/testing/performance/lib/topology.sh"
  topology_validate
  AI_MANAGE_STACK="${AI_MANAGE_STACK:-1}"
  AI_ASSERT_CONFIG="1"          # not skippable in the campaign
  AI_DRY_RUN=0
  AI_CALIBRATION_TAG="qwen-3.5-4b-mlxlm-v2"
  AI_CAMPAIGN="tweebyte-campaign"
  AI_CAMPAIGN_ROOT_DIR="$CDIR"
  COMMAND_LOG="$CDIR/commands.tsv"
  LOG_PATH="$CDIR/run.log"
  touch "$COMMAND_LOG" "$LOG_PATH"
  # shellcheck source=/dev/null
  source "$REPO/testing/performance/lib/cleanup.sh"
  cleanup_sweep_init
  trap 'campaign_on_exit "$?"' EXIT
  cd "$REPO"
  raise_fd_limit

  log "campaign start id=${AI_CAMPAIGN_ID} definition=${AI_CAMPAIGN_CONFIG:-standard} topology=${TOPOLOGY} dir=${CDIR}"
  local pending key prev="" id status_rc=0
  pending="$(campaign_plan pending --campaign-dir "$CDIR")" || die "resume check failed"
  if [[ -z "$pending" ]]; then
    log "no pending run (missing or retryable); completeness is reported below"
  else
    infra_up
    local -a ids=()
    while IFS=$'\t' read -r key id; do
      if [[ -n "$prev" && "$key" != "$prev" ]]; then
        campaign_boot_group "$prev" "${ids[@]}"
        ids=()
      fi
      prev="$key"; ids+=("$id")
    done <<< "$pending"
    [[ -n "$prev" ]] && campaign_boot_group "$prev" "${ids[@]}"
    infra_down
  fi
  campaign_plan status --campaign-dir "$CDIR" > "$CDIR/status.txt" 2>&1 || status_rc=$?
  cat "$CDIR/status.txt"
  [[ "$status_rc" == "0" || "$status_rc" == "4" ]] || die "status check failed (exit ${status_rc}); see ${CDIR}/status.txt"
  if [[ "${AI_CAMPAIGN_CONFIG:-standard}" == live-handoff-integration ]]; then
    printf '%s\n' 'INTEGRATION ONLY: a ledger ok denotes an executed cell, not a valid or complete response.' \
      'No verified-success p99 and no eligibility for the article curves. HTTP and SSE framing evidence only.' \
      > "$CDIR/INTEGRATION_ONLY.txt"
    log "Integration-only probe: retain raw outcomes; skip scientific analysis and figures."
  else
    campaign_analyze "$status_rc"
  fi
  cleanup_sweep_finish
  trap - EXIT
  if [[ "$status_rc" == "4" ]]; then
    log "campaign INCOMPLETE: ${CDIR}: not every planned run is recorded ok (status.txt, status.cells.tsv; analysis/INCOMPLETE marks the partial outputs). Re-run the same command for retryable runs; exhausted runs need the cause fixed and AI_MAX_ATTEMPTS raised."
    exit 4
  fi
  log "campaign complete: every planned run is recorded ok: ${CDIR}"
}
