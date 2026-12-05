#!/usr/bin/env bash
# Tests campaign_attempt_status (decides ok / quarantined / failed => resume behaviour).
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_DIR="$(cd "$HERE/.." && pwd)"
die() { echo "die: $*" >&2; exit 1; }
log() { :; }
source "$SCRIPT_DIR/campaign/campaign.sh"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
pass=0; fail=0
mk() { # name cell_status with_outcomes with_summary
  local d="$T/$1/results_x"; mkdir -p "$d"
  [[ -n "$2" ]] && echo "cell_status=$2" > "$d/100_1_validation.txt"
  [[ "$3" == 1 ]] && : > "$d/100_1_outcomes.jsonl.gz"
  if [[ "$4" == 1 ]]; then printf '{\n  "schema": 2\n}\n' > "$d/100_1.txt"; else printf '{\n  "workload": "W1"\n}\n' > "$d/100_1.txt"; fi
}
expect() { local got; got="$(campaign_attempt_status "$T/$1" "$2")"; if [[ "$got" == "$3" ]]; then pass=$((pass+1)); echo "ok   - $4"; else fail=$((fail+1)); echo "FAIL - $4 (got $got, want $3)"; fi; }
mk ok OK 1 1;                 expect ok 0 ok "clean cell with raw outcomes + schema-2 summary is ok"
mk nonzero OK 1 1;            expect nonzero 1 failed "non-zero driver exit is failed"
mk ready READINESS_FAIL 0 0;  expect ready 0 failed "READINESS_FAIL is failed"
mk tl TRANSPORT_LIMITED 1 1;  expect tl 0 quarantined "TRANSPORT_LIMITED is quarantined (evidence kept, retried)"
mk cont CONTAMINATED 1 1;     expect cont 0 quarantined "CONTAMINATED is quarantined"
mk noraw OK 0 1;              expect noraw 0 failed "OK without the raw outcome log is failed (evidence missing)"
mk legacy OK 1 0;             expect legacy 0 failed "OK without a schema-2 summary is failed"
mkdir -p "$T/empty"; expect empty 0 failed "no result directory at all is failed"
echo "---- $pass passed, $fail failed"; [[ $fail -eq 0 ]]
