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

Runs the whole standard campaign with one command:
  primary         historical W0/W1/W2 on original MVC (async, pinned) and WebFlux, historical
                  per-cell repetitions (RESULTS.md 4.2/4.3), plus the new MVC handoff arm on the
                  complete W0 grid and targeted W1/W2 knee cells
  probe-output    output-length probe (W1, tokens 64/150/400)            [RESULTS.md 4.4]
  probe-buffered  buffered W1 control                                    [RESULTS.md 4.5]
  pool-sweep      MVC pool T=200/400/800, rates bracketing the knees     [lock after the pilot]
  probe-live      live Qwen prompt-length probe (needs the model server) [RESULTS.md 4.6]

Environment:
  AI_DRY_RUN=1 or --dry-run   emit the exact run list + estimated time and exit (no stack, no k6)
  AI_DRY_RUN_STRICT=1         with a dry run, exit 2 when a required input is missing
  AI_CAMPAIGN_ID=<id>         campaign identity (default tweebyte-standard-v1); resume = same id
  AI_POOL_SWEEP_FILE=<path>   pool-sweep rates file (default campaign/pool-sweep.json)
  AI_MAX_ATTEMPTS=<n>         attempts per run before it is reported exhausted (default 2)
  LIVE_LLM_BASE_URL, LIVE_LLM_MODEL, LIVE_LLM_MAX_TOKENS   required for probe-live (preflight fails without them)
  AI_EST_<NAME>=<secs>        override a time-estimate assumption (see the dry-run output)
EOF
}

campaign_plan() { python3 "$CAMPAIGN_PLAN_PY" "$@"; }

campaign_attempt_status() {
  # <attempt_dir> <run_bench_exit> -> ok | quarantined | failed
  local dir="$1" rc="$2" val cs k6rc
  val="$(ls "$dir"/results_*/*_validation.txt 2>/dev/null | head -1)"
  [[ "$rc" == "0" && -n "$val" ]] || { echo failed; return; }
  # a non-zero k6 exit is never a measurement, whatever artifacts it left behind
  k6rc="$(sed -n 's/^k6_exit_code=//p' "$val" | head -1)"
  [[ -z "$k6rc" || "$k6rc" == "0" ]] || { echo failed; return; }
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
  local dir="$1" rc="$2" val cs k6rc
  if [[ "$rc" != "0" ]]; then echo "run_bench.sh exited ${rc}"; return; fi
  val="$(ls "$dir"/results_*/*_validation.txt 2>/dev/null | head -1)"
  if [[ -z "$val" ]]; then echo "no validation record: the driver did not finish the run"; return; fi
  k6rc="$(sed -n 's/^k6_exit_code=//p' "$val" | head -1)"
  if [[ -n "$k6rc" && "$k6rc" != "0" ]]; then echo "k6 exited ${k6rc}"; return; fi
  cs="$(sed -n 's/^cell_status=//p' "$val" | head -1)"
  case "$cs" in
    READINESS_FAIL) echo "the SUT failed the readiness gate before the run (cell_status=READINESS_FAIL)"; return ;;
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

campaign_analyze() {
  # Existing Java pipeline only: ingest -> report -> plot, then the existing matplotlib figures.
  local ana="${SCRIPT_DIR}/analysis" jar out="$CDIR/analysis"
  mkdir -p "$out"
  jar="$ana/target/analysis-0.0.1-SNAPSHOT.jar"
  if [[ ! -f "$jar" ]]; then
    (cd "$ana" && mvn -q -B -DskipTests package) || { log "WARN: analysis build failed; raw evidence is intact under ${CDIR}/runs"; return 0; }
  fi
  java -jar "$jar" ingest --results-root "$CDIR/runs" --out "$out/runs.csv" \
    --campaign-manifest "$ana/campaign-manifest.tsv" | tee "$out/ingest.log" || return 0
  java -jar "$jar" report --runs-csv "$out/runs.csv" --out "$out/cells.csv" | tee "$out/report.log" || return 0
  java -jar "$jar" plot --stats-csv "$out/cells.csv" --out-dir "$out/figures" | tee "$out/plot.log" || true
  python3 "$ana/gen-figures.py" --cells-csv "$out/cells.csv" --out-dir "$out/figures-draft" || true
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
  CDIR="$CAMPAIGN_ROOT/${AI_CAMPAIGN_ID:-tweebyte-standard-v1}"
  mkdir -p "$CDIR"

  if [[ "$dry" == "1" ]]; then
    local -a strict=()
    [[ "${AI_DRY_RUN_STRICT:-0}" == "1" ]] && strict=(--strict)
    campaign_plan plan --campaign-dir "$CDIR" --list "${strict[@]}"
    echo
    echo "dry run only: manifest written to ${CDIR}/plan.{jsonl,tsv,summary.txt}; no stack was started and no load was generated"
    return $?
  fi

  campaign_plan preflight --campaign-dir "$CDIR" || die "preflight failed (see PREFLIGHT lines above); nothing was started"
  campaign_plan plan --campaign-dir "$CDIR" --no-probe-network > "$CDIR/plan.stdout" || die "plan failed (code/config conflict with this campaign id?)"
  cat "$CDIR/plan.stdout"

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
  if [[ -d "/opt/homebrew/Cellar/sdkman-cli/5.19.0/libexec/candidates/java/21.0.7-tem" ]]; then
    export JAVA_HOME=/opt/homebrew/Cellar/sdkman-cli/5.19.0/libexec/candidates/java/21.0.7-tem
  fi
  raise_fd_limit

  log "campaign start id=${AI_CAMPAIGN_ID:-tweebyte-standard-v1} topology=${TOPOLOGY} dir=${CDIR}"
  local pending key prev="" id
  pending="$(campaign_plan pending --campaign-dir "$CDIR")" || die "resume check failed"
  if [[ -z "$pending" ]]; then
    log "nothing to run: every planned run is recorded ok with matching code and configuration"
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
  campaign_plan status --campaign-dir "$CDIR" | tee "$CDIR/status.txt"
  campaign_analyze
  cleanup_sweep_finish
  trap - EXIT
  log "campaign complete: ${CDIR}  (re-run the same command to retry failed/missing runs)"
}
