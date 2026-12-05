#!/usr/bin/env bash
# Tests campaign_attempt_status (decides ok / quarantined / failed => resume behaviour) and
# campaign_attempt_infra_failure (decides whether the campaign stops before the next run).
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_DIR="$(cd "$HERE/.." && pwd)"
die() { echo "die: $*" >&2; exit 1; }
log() { :; }
source "$SCRIPT_DIR/campaign/campaign.sh"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
pass=0; fail=0
mk() { # name cell_status with_outcomes with_summary [k6_exit_code]
  local d="$T/$1/results_x"; mkdir -p "$d"
  [[ -n "$2" ]] && echo "cell_status=$2" > "$d/100_1_validation.txt"
  [[ -n "${5:-}" ]] && echo "k6_exit_code=$5" >> "$d/100_1_validation.txt"
  [[ "$3" == 1 ]] && : > "$d/100_1_outcomes.jsonl.gz"
  if [[ "$4" == 1 ]]; then printf '{\n  "schema": 2\n}\n' > "$d/100_1.txt"; else printf '{\n  "workload": "W1"\n}\n' > "$d/100_1.txt"; fi
}
expect() { local got; got="$(campaign_attempt_status "$T/$1" "$2")"; if [[ "$got" == "$3" ]]; then pass=$((pass+1)); echo "ok   - $4"; else fail=$((fail+1)); echo "FAIL - $4 (got $got, want $3)"; fi; }
# expect_infra <name> <rc> <stop|measured> <description>
expect_infra() {
  local got; got="$(campaign_attempt_infra_failure "$T/$1" "$2")"
  if [[ ( "$3" == stop && -n "$got" ) || ( "$3" == measured && -z "$got" ) ]]; then
    pass=$((pass+1)); echo "ok   - $4${got:+ [$got]}"
  else
    fail=$((fail+1)); echo "FAIL - $4 (got '${got}', want $3)"
  fi
}
mk ok OK 1 1;                 expect ok 0 ok "clean cell with raw outcomes + schema-2 summary is ok"
mk nonzero OK 1 1;            expect nonzero 1 failed "non-zero driver exit is failed"
mk ready READINESS_FAIL 0 0;  expect ready 0 failed "READINESS_FAIL is failed"
mk tl TRANSPORT_LIMITED 1 1;  expect tl 0 quarantined "TRANSPORT_LIMITED is quarantined (evidence kept, retried)"
mk cont CONTAMINATED 1 1;     expect cont 0 quarantined "CONTAMINATED is quarantined"
mk noraw OK 0 1;              expect noraw 0 failed "OK without the raw outcome log is failed (evidence missing)"
mk legacy OK 1 0;             expect legacy 0 failed "OK without a schema-2 summary is failed"
mkdir -p "$T/empty"; expect empty 0 failed "no result directory at all is failed"
mk k6ok OK 1 1 0;             expect k6ok 0 ok "k6 exit 0 with complete artifacts is ok"
mk k6crash OK 1 1 107;        expect k6crash 0 failed "k6 exit 107 is failed even with complete-looking artifacts"
mk k6kill OK 1 0 137;         expect k6kill 0 failed "k6 killed (137) is failed"

# infrastructure failure => the campaign stops before the next run
expect_infra ok 0 measured "clean cell is measured"
expect_infra k6ok 0 measured "k6 exit 0 is measured"
expect_infra k6crash 0 stop "non-zero k6 exit stops the campaign"
expect_infra k6kill 0 stop "a killed k6 stops the campaign"
expect_infra nonzero 1 stop "non-zero driver exit stops the campaign"
expect_infra empty 0 stop "no validation record stops the campaign"
expect_infra ready 0 stop "READINESS_FAIL (SUT down before the run) stops the campaign"
expect_infra cont 0 stop "CONTAMINATED (connections refused: SUT down) stops the campaign"
expect_infra noraw 0 stop "OK without the raw outcome log stops the campaign"
expect_infra legacy 0 stop "OK without a schema-2 summary stops the campaign"
# legitimate saturation is measured, never an infrastructure stop
mk sat OK 1 1 0;              expect sat 0 ok "saturated cell (HTTP 5xx / truncated 200s, k6 exit 0) is ok"
expect_infra sat 0 measured "saturated cell is measured, the campaign continues"
expect_infra tl 0 measured "TRANSPORT_LIMITED is measured (quarantined), the campaign continues"

# scoped dependencies (W2 tool user, live model): a dead dependency is infrastructure, never measured saturation
val() { echo "$2" >> "$T/$1/results_x/100_1_validation.txt"; }
mk depok OK 1 1 0;            val depok "dependency_post_check=ok"
expect depok 0 ok "dependency_post_check=ok keeps an OK cell ok"
expect_infra depok 0 measured "dependency up after the run: measured"
mk depdown OK 1 1 0
val depdown "dependency_post_check=FAIL dependency tool-user http://localhost:9091/users/summary/00000000-0000-0000-0000-000000000001 not ready within 60s at 12:00:00"
expect depdown 0 failed "dependency down after the run: failed, even though the cell looked OK"
expect_infra depdown 0 stop "dependency down after the run stops the campaign"
reason="$(campaign_attempt_infra_failure "$T/depdown" 0)"
[[ "$reason" == "a scoped dependency was down after the run (dependency tool-user "*"not ready within 60s"* ]] \
  && { pass=$((pass+1)); echo "ok   - the stop reason names the dependency"; } || { fail=$((fail+1)); echo "FAIL - reason '$reason'"; }
mk deptl TRANSPORT_LIMITED 1 1 0; val deptl "dependency_post_check=FAIL dependency live-model http://127.0.0.1:8081/v1/models not ready within 60s at 12:00:00"
expect deptl 0 failed "a dead model server is not quarantined as transport-limited load"
expect_infra deptl 0 stop "a dead model server after a TRANSPORT_LIMITED run stops the campaign"
mk depready READINESS_FAIL 0 0; val depready "readiness_detail=dependency live-model http://127.0.0.1:8081/v1/models not ready within 60s at 12:00:00; cell aborted."
reason="$(campaign_attempt_infra_failure "$T/depready" 0)"
[[ "$reason" == *"READINESS_FAIL: dependency live-model http://127.0.0.1:8081/v1/models not ready within 60s"* ]] \
  && { pass=$((pass+1)); echo "ok   - READINESS_FAIL stop reason carries the readiness detail"; } || { fail=$((fail+1)); echo "FAIL - reason '$reason'"; }

# campaign_assert_native: every measured listener must be a host process (fake lsof answers per port)
source "$SCRIPT_DIR/lib/preflight.sh"
FAKE="$T/fakebin"; mkdir -p "$FAKE"
cat > "$FAKE/lsof" <<'EOF'
#!/usr/bin/env bash
# fake `lsof -nP -iTCP:<port> -sTCP:LISTEN -Fc`: answers from FAKE_LSOF_MAP ("port=cmd[,cmd] ...")
port=""
for a in "$@"; do case "$a" in -iTCP:*) port="${a#-iTCP:}" ;; esac; done
for kv in ${FAKE_LSOF_MAP:-}; do
  if [[ "${kv%%=*}" == "$port" ]]; then
    IFS=, read -ra names <<< "${kv#*=}"
    for n in "${names[@]}"; do printf 'p%s\nc%s\n' "$RANDOM" "$n"; done
    exit 0
  fi
done
exit 1
EOF
chmod +x "$FAKE/lsof"
NOLSOF="$T/nolsof"; mkdir -p "$NOLSOF"
for b in sed sort tr python3; do ln -s "$(command -v "$b")" "$NOLSOF/$b"; done
BENCH_URL="http://localhost:9092"; AI_USER_SERVICE_URL="http://localhost:9091/"; LIVE_LLM_BASE_URL="http://127.0.0.1:8081"
HOST_MAP="9092=java 9091=java 54321=postgres 54322=postgres 54323=postgres 63790=redis-server 8200=vault"
# expect_native <pass|die> <backend> <path> <fake map> <description>
expect_native() {
  local out rc=0
  out="$( (log() { echo "LOG $*"; }; PATH="$3"; FAKE_LSOF_MAP="$4"; export FAKE_LSOF_MAP; campaign_assert_native "$2") 2>&1)" || rc=$?
  if [[ ( "$1" == pass && $rc -eq 0 ) || ( "$1" == die && $rc -ne 0 ) ]]; then
    pass=$((pass+1)); echo "ok   - $5"
  else
    fail=$((fail+1)); echo "FAIL - $5 (rc=$rc: $out)"
  fi
  NATIVE_OUT="$out"
}
expect_native pass mock "$FAKE:$PATH" "$HOST_MAP" "mock boot: every listener is a host process"
[[ "$NATIVE_OUT" == *"native listener ok: tweet-service :9092 (java)"* && "$NATIVE_OUT" == *"infra :8200 (vault)"* ]] \
  && { pass=$((pass+1)); echo "ok   - each verified listener is logged"; } || { fail=$((fail+1)); echo "FAIL - log '$NATIVE_OUT'"; }
expect_native pass mock "$FAKE:$PATH" "$HOST_MAP 8081=com.docke" "mock boot does not check the model port (no model server is used)"
expect_native die live "$FAKE:$PATH" "$HOST_MAP" "live boot without a model server listener is refused"
expect_native pass live "$FAKE:$PATH" "$HOST_MAP 8081=Python" "live boot with a host mlx_lm.server passes"
expect_native die live "$FAKE:$PATH" "$HOST_MAP 8081=com.docke" "a model server behind Docker is refused"
expect_native die mock "$FAKE:$PATH" "${HOST_MAP/54322=postgres/54322=com.docke}" "Docker-published Postgres is refused"
expect_native die mock "$FAKE:$PATH" "${HOST_MAP/9091=java/9091=java,com.docke}" "user-service port shared with Docker's forwarder is refused"
expect_native die mock "$FAKE:$PATH" "${HOST_MAP/63790=redis-server/}" "a missing infra listener is refused"
expect_native pass mock "$NOLSOF" "$HOST_MAP" "without lsof the check is reported, not enforced (macOS preflight requires lsof)"
[[ "$NATIVE_OUT" == *"WARN: PREFLIGHT: lsof unavailable"* ]] \
  && { pass=$((pass+1)); echo "ok   - missing lsof is logged as a warning"; } || { fail=$((fail+1)); echo "FAIL - log '$NATIVE_OUT'"; }
echo "---- $pass passed, $fail failed"; [[ $fail -eq 0 ]]
