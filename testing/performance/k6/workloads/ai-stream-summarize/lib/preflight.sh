#!/usr/bin/env bash
# Preflight helpers for the AI-streaming campaign. Sourced, not executed. bash 3.2 compatible
# (macOS default): no associative arrays, no mapfile, no ${var,,}.
#
# Offline testing: with AI_PROM_FIXTURE=<file> every scrape reads that file instead of curl,
# so the assertions can be exercised against mocked scrape fixtures until the backend patch
# that adds tweebyte_pool_dispatch_mode_info is available.

# Print the Prometheus text exposition for $1 (URL), or the fixture file.
prom_snapshot() {
  if [[ -n "${AI_PROM_FIXTURE:-}" ]]; then
    cat "$AI_PROM_FIXTURE"
  else
    curl -fs --max-time 5 "$1"
  fi
}

# prom_series_sum <snapshot> <metric> [labelspec]  -> sum, or EMPTY when no series matches.
# labelspec: ";"-separated literals that must ALL appear as {literal or ,literal (anchored, so `arm=`
# never matches inside another label name). Same semantics as lib/prom_extract.awk.
prom_series_sum() {
  printf '%s\n' "$1" | awk -v want="$2" -v spec="${3:-}" '
    function labels_match(line,    parts, k, m) {
      if (spec == "") return 1
      m = split(spec, parts, ";")
      for (k = 1; k <= m; k++)
        if (index(line, "{" parts[k]) == 0 && index(line, "," parts[k]) == 0) return 0
      return 1
    }
    /^#/ || $0 == "" { next }
    {
      name = $0; sub(/[{ \t].*$/, "", name)
      if (name != want) next
      if (!labels_match($0)) next
      v = $0; sub(/^[^ \t]*([{][^}]*[}])?[ \t]+/, "", v); sub(/[ \t].*$/, "", v)
      if (v == "NaN") next
      s += v + 0; seen = 1
    }
    END { if (seen) printf "%.15g", s }'
}

# preflight_dispatch_mode <snapshot> <expected: pinned|handoff>
# Contract (agreed with the backend owner): tweebyte_pool_dispatch_mode_info{mode="pinned|handoff"}
# is 1 for the configured mode. Fails (return 1, message on stderr) when the metric is absent,
# when the expected series is not exactly 1, or when the OTHER mode also reads 1.
preflight_dispatch_mode() {
  local snap="$1" expected="$2" other pinned handoff
  case "$expected" in
    pinned) other="handoff" ;;
    handoff) other="pinned" ;;
    *) echo "PREFLIGHT: unknown expected dispatch mode '${expected}' (want pinned|handoff)" >&2; return 1 ;;
  esac
  pinned="$(prom_series_sum "$snap" tweebyte_pool_dispatch_mode_info 'mode="pinned"')"
  handoff="$(prom_series_sum "$snap" tweebyte_pool_dispatch_mode_info 'mode="handoff"')"
  if [[ -z "$pinned" && -z "$handoff" ]]; then
    echo "PREFLIGHT: tweebyte_pool_dispatch_mode_info is absent from the scrape. The backend running here does not expose the dispatch mode (backend patch missing); cannot verify '${expected}'." >&2
    return 1
  fi
  local got_expected got_other
  if [[ "$expected" == "pinned" ]]; then got_expected="$pinned"; got_other="$handoff"; else got_expected="$handoff"; got_other="$pinned"; fi
  if [[ -z "$got_expected" ]] || ! awk -v v="$got_expected" 'BEGIN { exit !(v + 0 == 1) }'; then
    echo "PREFLIGHT: dispatch-mode mismatch: expected tweebyte_pool_dispatch_mode_info{mode=\"${expected}\"} == 1, scrape has pinned='${pinned:-absent}' handoff='${handoff:-absent}'." >&2
    return 1
  fi
  if [[ -n "$got_other" ]] && awk -v v="$got_other" 'BEGIN { exit !(v + 0 == 1) }'; then
    echo "PREFLIGHT: ambiguous dispatch mode: both mode=\"pinned\" and mode=\"handoff\" read 1." >&2
    return 1
  fi
  return 0
}

# preflight_reactive_inflight <snapshot>
# WebFlux is verified on its OWN signal: tweebyte_reactive_inflight_streams (the registered gauge).
# Nothing MVC-specific is required here: no dispatch mode, no pool gauges, no terminal counters. Reactive
# terminal counts the backend does not emit are reported unavailable by the analysis, never invented.
preflight_reactive_inflight() {
  local snap="$1" got
  got="$(prom_series_sum "$snap" tweebyte_reactive_inflight_streams)"
  if [[ -z "$got" ]]; then
    echo "PREFLIGHT: tweebyte_reactive_inflight_streams is absent from the scrape (reactive in-flight gauge not registered)." >&2
    return 1
  fi
  return 0
}

# preflight_mvc_evidence_series <snapshot> <workload: w0|w1|w2> <arm: pinned|handoff>
# WARN-only (returns 0): counters may be registered lazily at first increment, so an absent series is
# not proof of a broken backend. The analysis reports whatever is absent as unavailable. Prints one
# line per missing series so the operator sees it at boot.
preflight_mvc_evidence_series() {
  local snap="$1" wl="$2" arm="$3" missing="" v
  v="$(prom_series_sum "$snap" tweebyte_pool_worker_busy_seconds_total)"
  [[ -n "$v" ]] || missing="$missing tweebyte_pool_worker_busy_seconds_total"
  v="$(prom_series_sum "$snap" tweebyte_stream_terminal_total "arm=\"${arm}\"")"
  [[ -n "$v" ]] || missing="$missing tweebyte_stream_terminal_total{arm=\"${arm}\"}"
  v="$(prom_series_sum "$snap" tweebyte_stream_worker_residency_seconds_count "arm=\"${arm}\"")"
  [[ -n "$v" ]] || missing="$missing tweebyte_stream_worker_residency_seconds_count{arm=\"${arm}\"}"
  if [[ -n "$missing" ]]; then
    echo "PREFLIGHT WARN: MVC evidence series not yet present (will be reported unavailable if they never appear):${missing}" >&2
  fi
  return 0
}

# preflight_expected_ai_config <snapshot> <tokens> <backend>
preflight_ai_config() {
  local snap="$1" tokens="$2" backend="$3" got
  got="$(prom_series_sum "$snap" tweebyte_ai_mock_tokens_per_response)"
  if [[ -z "$got" ]] || ! awk -v a="$got" -v b="$tokens" 'BEGIN { exit !(a + 0 == b + 0) }'; then
    echo "PREFLIGHT: tokens-per-response mismatch: expected ${tokens}, scrape has '${got:-absent}'" >&2
    return 1
  fi
  if ! printf '%s\n' "$snap" | grep -Eq '^tweebyte_ai_backend_info\{[^}]*backend="'"$backend"'"[^}]*\}[[:space:]]+1(\.0)?([[:space:]]|$)'; then
    echo "PREFLIGHT: ai-backend mismatch: expected '${backend}' in tweebyte_ai_backend_info" >&2
    return 1
  fi
  return 0
}

# preflight_native_listener <port> <label>
# The TCP listener on <port> must be a host process (java, postgres, redis-server, vault, python for mlx_lm.server),
# never Docker Desktop's port forwarder. Prints the listening command names and returns 0; returns 1 (message on
# stderr) when nothing listens or Docker owns the port; returns 2 when lsof is unavailable (unverifiable).
# lsof truncates command names (com.docker.backend -> com.docke), so the patterns match the prefix.
preflight_native_listener() {
  local port="$1" label="$2" names
  if ! command -v lsof >/dev/null 2>&1; then
    echo "PREFLIGHT: lsof unavailable; cannot verify that ${label} :${port} is a host process" >&2
    return 2
  fi
  names="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -Fc 2>/dev/null | sed -n 's/^c//p' | sort -u | tr '\n' ' ')"
  if [[ -z "$names" ]]; then
    echo "PREFLIGHT: nothing listens on :${port} (${label})" >&2
    return 1
  fi
  case "$names" in
    *com.docke*|*docker*|*Docker*|*vpnkit*|*qemu*)
      echo "PREFLIGHT: ${label} :${port} is served by Docker (${names% }); the campaign measures host processes only" >&2
      return 1 ;;
  esac
  printf '%s\n' "$names"
  return 0
}

# sha256 of a file, portable across Linux (sha256sum) and macOS (shasum).
sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else shasum -a 256 "$1" | awk '{print $1}'; fi
}

# Epoch milliseconds, portable (BSD date has no %N).
epoch_ms() {
  perl -MTime::HiRes=time -e 'printf "%d", time()*1000' 2>/dev/null \
    || python3 -c 'import time;print(int(time.time()*1000))'
}
