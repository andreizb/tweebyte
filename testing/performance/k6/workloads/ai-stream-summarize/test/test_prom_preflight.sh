#!/usr/bin/env bash
# Tests for lib/preflight.sh and lib/prom_extract.awk against mocked scrapes that mirror the backend contract
# (fixtures/make_prom_fixtures.py).
#   bash testing/performance/k6/workloads/ai-stream-summarize/test/test_prom_preflight.sh
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
W="$(cd "$HERE/.." && pwd)"
source "$W/lib/preflight.sh"
FX="$W/fixtures/prom"
SPEC="$W/lib/prom_metrics.tsv"
AWK="$W/lib/prom_extract.awk"
pass=0; fail=0
ok()   { pass=$((pass+1)); echo "ok   - $1"; }
bad()  { fail=$((fail+1)); echo "FAIL - $1"; }
expect_ok()   { local name="$1"; shift; if "$@" 2>/dev/null; then ok "$name"; else bad "$name"; fi; }
expect_fail() { local name="$1"; shift; if "$@" 2>/dev/null; then bad "$name"; else ok "$name"; fi; }
snap() { cat "$FX/$1"; }
hdr="$(awk -F'\t' -v mode=header -f "$AWK" "$SPEC")"
col() { echo "$hdr" | tr ',' '\n' | grep -nx "$1" | cut -d: -f1; }
row() { awk -F'\t' -v mode=row -f "$AWK" "$SPEC" "$FX/$1"; }
val() { echo "$2" | cut -d, -f"$(col "$1")"; }

echo "# MVC dispatch-mode gate (tweebyte_pool_dispatch_mode_info{mode} == 1)"
expect_ok   "pinned scrape satisfies expected=pinned"         preflight_dispatch_mode "$(snap async-pinned.prom)" pinned
expect_ok   "handoff scrape satisfies expected=handoff"       preflight_dispatch_mode "$(snap async-handoff.prom)" handoff
expect_fail "handoff scrape rejects expected=pinned"          preflight_dispatch_mode "$(snap async-handoff.prom)" pinned
expect_fail "pinned scrape rejects expected=handoff"          preflight_dispatch_mode "$(snap async-pinned.prom)" handoff
expect_ok   "application tag absent: still matches"           preflight_dispatch_mode "$(snap async-pinned-no-app-tag.prom)" pinned
expect_fail "pre-patch backend (metric absent) fails the gate" preflight_dispatch_mode "$(snap async-legacy-no-dispatch-metric.prom)" pinned
expect_fail "both modes == 1 is ambiguous"                    preflight_dispatch_mode "$(snap async-dispatch-ambiguous.prom)" handoff
expect_fail "unknown expected mode"                           preflight_dispatch_mode "$(snap async-pinned.prom)" turbo
msg="$(preflight_dispatch_mode "$(snap async-legacy-no-dispatch-metric.prom)" pinned 2>&1 >/dev/null)"
[[ "$msg" == *"absent from the scrape"* ]] && ok "absent-metric message names the cause" || bad "absent-metric message ($msg)"
expect_ok   "gate passes when only the configured mode is registered (the real backend shape)" preflight_dispatch_mode "$(snap async-dispatch-only.prom)" handoff
AI_PROM_FIXTURE="$FX/async-handoff.prom" prom_snapshot ignored | grep -q 'mode="handoff"' && ok "AI_PROM_FIXTURE replaces the scrape" || bad "AI_PROM_FIXTURE"

echo "# WebFlux is verified separately and must not need MVC series"
expect_ok   "reactive in-flight gauge present"                preflight_reactive_inflight "$(snap reactive.prom)"
expect_fail "reactive scrape without the in-flight gauge fails" preflight_reactive_inflight "$(snap reactive-no-inflight.prom)"
r="$(row reactive.prom)"
for c in worker_busy_s dispatch_mode_pinned dispatch_mode_handoff term_w1_pinned_completed res_w1_pinned_completed_count pool_max_size; do
  [[ -z "$(val "$c" "$r")" ]] && ok "reactive: MVC series $c is unavailable (empty), not required, not invented" || bad "reactive $c not empty"
done
[[ "$(val reactive_in_flight "$r")" == "64" ]] && ok "reactive in-flight read from tweebyte_reactive_inflight_streams" || bad "reactive in-flight"
[[ "$(val ai_e2e_success_count "$r")" == "7000" ]] && ok "reactive keeps the pre-existing ai_e2e terminal series" || bad "reactive ai_e2e"

echo "# MVC evidence series warning (never fails)"
w="$(preflight_mvc_evidence_series "$(snap async-dispatch-only.prom)" w1 handoff 2>&1)"; rc=$?
[[ $rc -eq 0 && "$w" == *"worker_busy_seconds_total"* && "$w" == *"stream_terminal_total"* ]] && ok "partial backend: warns about each missing series, returns 0" || bad "evidence warn ($rc,$w)"
w="$(preflight_mvc_evidence_series "$(snap async-handoff.prom)" w1 handoff 2>&1)"
[[ -z "$w" ]] && ok "complete backend: silent" || bad "complete backend warned: $w"

echo "# matching labels: the run's own workload + arm + outcome, nothing else"
p="$(row async-pinned.prom)"; h="$(row async-handoff.prom)"
[[ "$(val term_w1_pinned_completed "$p")" == "1500" ]] && ok "w1/pinned/completed = 1500" || bad "w1 pinned completed"
[[ "$(val term_w0_pinned_completed "$p")" == "777" && "$(val term_w2_pinned_completed "$p")" == "555" ]] && ok "other workloads are separate columns (w0=777, w2=555)" || bad "workload split"
[[ "$(val term_w1_pinned_failed "$p")" == "12" && "$(val term_w1_pinned_rejected "$p")" == "30" ]] && ok "outcomes are separate columns (failed=12, rejected=30)" || bad "outcome split"
[[ "$(val term_w1_handoff_completed "$p")" == "41" && "$(val term_w1_handoff_completed "$h")" == "1500" ]] && ok "arms are separate columns" || bad "arm split"
[[ "$(val term_w1_pinned_cancelled "$p")" == "0" ]] && ok "eagerly registered zero series reads 0, not empty" || bad "eager zero"
[[ "$(val res_w1_pinned_completed_count "$p")" == "1500" && "$(val res_w1_pinned_completed_sum_s "$p")" == "3000" ]] && ok "residency count/sum read for completed streams only" || bad "residency pinned"
[[ "$(val res_w1_handoff_completed_sum_s "$h")" == "150" ]] && ok "handoff residency sum" || bad "residency handoff"
[[ "$(val worker_busy_s "$p")" == "3600.25" && "$(val worker_busy_s "$h")" == "150.5" ]] && ok "pool-wide busy seconds scraped" || bad "busy"
[[ "$(val tasks_completed "$h")" == "480000" ]] && ok "tasks_completed scraped as a diagnostic only (480000 tasks vs 1500 streams)" || bad "tasks_completed"
p2="$(row async-pinned-no-app-tag.prom)"
[[ "$(val term_w1_pinned_completed "$p2")" == "1500" && "$(val worker_busy_s "$p2")" == "3600.25" ]] && ok "no application tag: labels still match; unlabelled busy counter read" || bad "no-app-tag"
# the summary's quantile / _max lines must never be mistaken for _count/_sum
[[ "$(val res_w1_pinned_completed_sum_s "$p")" != "99.9" && "$(val res_w1_pinned_completed_sum_s "$p")" != "888" ]] && ok "quantile and _max lines are never read as sum/count" || bad "quantile mixed in"
# `arm=` must not match inside another label name
printf 'tweebyte_stream_terminal_total{farm="pinned",outcome="completed",workload="w1"} 5.0\n' > /tmp/farm.$$.prom
x="$(awk -F'\t' -v mode=row -f "$AWK" "$SPEC" /tmp/farm.$$.prom)"; rm -f /tmp/farm.$$.prom
[[ -z "$(val term_w1_pinned_completed "$x")" ]] && ok "label match is anchored: farm=\"pinned\" is not arm=\"pinned\"" || bad "unanchored label match"

echo "# availability: missing != 0"
l="$(row async-legacy-no-dispatch-metric.prom)"
for c in term_w1_pinned_completed res_w1_pinned_completed_count worker_busy_s; do
  [[ -z "$(val "$c" "$l")" ]] && ok "pre-patch backend: $c is unavailable (empty)" || bad "legacy $c not empty"
done
grep -q 'tweebyte_reactive_streams_in_flight' "$SPEC" && bad "wrong reactive in-flight name present in spec" || ok "wrong in-flight spelling absent from spec"
grep -q 'stream_write_rejected\|proposed' "$SPEC" && bad "stale proposed metrics still in spec" || ok "no stale proposed metrics in the spec"

echo "# native-local listener check (preflight_native_listener with a fake lsof)"
FAKE="$(mktemp -d)"; trap 'rm -rf "$FAKE"' EXIT
cat > "$FAKE/lsof" <<'EOF'
#!/usr/bin/env bash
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
mkdir -p "$FAKE/nolsof"; for b in sed sort tr; do ln -s "$(command -v "$b")" "$FAKE/nolsof/$b"; done
export FAKE_LSOF_MAP="9092=java,java 8081=Python 54322=com.docke 9998=vpnkit-bridge 9997=java,com.docke 9996=qemu-system-aarch64"
listener() { local p="$1"; shift; ( PATH="$p"; preflight_native_listener "$@" ); }
out="$(listener "$FAKE:$PATH" 9092 tweet-service 2>/dev/null)"; rc=$?
[[ $rc -eq 0 && "$out" == "java " ]] && ok "host JVM: returns 0 and names the process once" || bad "host JVM ($rc,'$out')"
out="$(listener "$FAKE:$PATH" 8081 mlx_lm.server 2>/dev/null)"; rc=$?
[[ $rc -eq 0 && "$out" == "Python " ]] && ok "host mlx_lm.server (Python) passes" || bad "mlx ($rc,'$out')"
for p in 54322 9998 9997 9996; do
  msg="$(listener "$FAKE:$PATH" "$p" infra 2>&1 >/dev/null)"; rc=$?
  [[ $rc -eq 1 && "$msg" == *"is served by Docker"* ]] && ok "Docker-owned :$p is refused (rc 1)" || bad "docker :$p ($rc,'$msg')"
done
msg="$(listener "$FAKE:$PATH" 1234 user-service 2>&1 >/dev/null)"; rc=$?
[[ $rc -eq 1 && "$msg" == *"nothing listens on :1234 (user-service)"* ]] && ok "no listener is refused (rc 1)" || bad "no listener ($rc,'$msg')"
msg="$(listener "$FAKE/nolsof" 9092 tweet-service 2>&1 >/dev/null)"; rc=$?
[[ $rc -eq 2 && "$msg" == *"lsof unavailable"* ]] && ok "no lsof: rc 2 (unverifiable), never a pass" || bad "no lsof ($rc,'$msg')"

echo "---- $pass passed, $fail failed"
[[ "$fail" -eq 0 ]]
