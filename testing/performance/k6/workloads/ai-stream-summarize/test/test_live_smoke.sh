#!/usr/bin/env bash
# Tests campaign/live_smoke.py (the short native Qwen smoke check) against the loopback fixture's
# OpenAI-compatible endpoints: a passing model, a reasoning-only model, a down model, a remote URL, and one W1
# request through the (fixture) SUT. No model, no stack, no load.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
W="$(cd "$HERE/.." && pwd)"
T="$(mktemp -d)"; PORT="${SMOKE_PORT:-19194}"
cleanup() { [[ -n "${SRV:-}" ]] && kill "$SRV" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
pass=0; fail=0
ok()  { pass=$((pass+1)); echo "ok   - $1"; }
bad() { fail=$((fail+1)); echo "FAIL - $1"; }
mkdir -p "$T/Qwen3.5-4B-MLX-4bit" && echo '{"model_type": "qwen3_5"}' > "$T/Qwen3.5-4B-MLX-4bit/config.json"
head -c 4096 /dev/zero > "$T/Qwen3.5-4B-MLX-4bit/model.safetensors"
# a pin matching the fake model files (the real repository pin is checked in the no-pin case below)
python3 - "$T/Qwen3.5-4B-MLX-4bit" > "$T/pin.json" <<'PY'
import hashlib, json, sys, pathlib
d = pathlib.Path(sys.argv[1])
print(json.dumps({"repo": "test/fake-model", "hf_revision": "0" * 40,
                  "sha256": {n: hashlib.sha256((d / n).read_bytes()).hexdigest() for n in ("model.safetensors", "config.json")}}))
PY
: > "$T/control"
python3 "$W/fixtures/sse_fixture_server.py" --port "$PORT" --control-file "$T/control" > "$T/fixture.out" 2>&1 &
SRV=$!
for _ in $(seq 1 50); do curl -fs "http://127.0.0.1:$PORT/v1/models" >/dev/null 2>&1 && break; sleep 0.1; done
smoke() { LIVE_LLM_BASE_URL="$1" LIVE_LLM_MODEL="$T/Qwen3.5-4B-MLX-4bit" REALISM_BACKEND_VENV="$T/no-venv" \
          python3 "$W/campaign/live_smoke.py" --out "$T/out-$2" --model-pin "$T/pin.json" "${@:3}" > "$T/$2.log" 2>&1; }
res() { python3 -c "import json,sys;r=json.load(open(sys.argv[1]));print(r['result'],r.get('model_stream',{}).get('content_deltas'),r.get('model_revision','')[:15])" "$T/out-$1/live-smoke.json"; }

smoke "http://127.0.0.1:$PORT" pass && [[ "$(res pass)" == "PASS 16 content-digest:" ]] \
  && ok "a streaming local model passes and the receipt records deltas and the model revision" || bad "pass case: $(tail -4 "$T/pass.log")"
grep -q '"http_ttfb_ms"' "$T/out-pass/live-smoke.json" && ok "receipt labels first-byte time as http_ttfb_ms" || bad "no http_ttfb_ms"
echo reasoning > "$T/control"
smoke "http://127.0.0.1:$PORT" reason; rc=$?
[[ $rc -ne 0 ]] && grep -q 'enable_thinking' "$T/reason.log" && ok "reasoning-only stream fails with the enable_thinking hint" || bad "reasoning case rc=$rc"
echo model-down > "$T/control"
smoke "http://127.0.0.1:$PORT" down; rc=$?
[[ $rc -ne 0 ]] && grep -q 'FAIL - GET /v1/models' "$T/down.log" && ok "a down model server fails the check" || bad "down case rc=$rc"
: > "$T/control"
smoke "http://model.example:8081" remote; rc=$?
[[ $rc -ne 0 ]] && grep -q 'FAIL - LIVE_LLM_BASE_URL is a loopback URL' "$T/remote.log" && ok "a remote model URL is refused" || bad "remote case rc=$rc"
smoke "http://127.0.0.1:$PORT" sut --through-sut "http://127.0.0.1:$PORT" \
  && grep -q 'ok   - one W1 request through tweet-service' "$T/sut.log" && ok "one W1 request through the SUT is validated" || bad "sut case: $(tail -3 "$T/sut.log")"
# without --model-pin the repository pin applies: the fake model is refused
LIVE_LLM_BASE_URL="http://127.0.0.1:$PORT" LIVE_LLM_MODEL="$T/Qwen3.5-4B-MLX-4bit" REALISM_BACKEND_VENV="$T/no-venv" \
  python3 "$W/campaign/live_smoke.py" --out "$T/out-pin" > "$T/pin.log" 2>&1; rc=$?
[[ $rc -ne 0 ]] && grep -q 'FAIL - LIVE_LLM_MODEL matches the model pin mlx-community/Qwen3.5-4B-MLX-4bit@32f3e8ecf654' "$T/pin.log" \
  && grep -q 'model.safetensors sha256' "$T/pin.log" && ok "a model that is not the repository pin fails, naming the file" || bad "pin case rc=$rc: $(grep pin "$T/pin.log")"
echo "---- $pass passed, $fail failed"
[[ $fail -eq 0 ]]
