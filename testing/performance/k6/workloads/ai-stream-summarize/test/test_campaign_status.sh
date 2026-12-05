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
echo "---- $pass passed, $fail failed"; [[ $fail -eq 0 ]]
