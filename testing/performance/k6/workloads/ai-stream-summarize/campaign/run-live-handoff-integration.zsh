#!/bin/zsh -f
set -euo pipefail
umask 077
here=${0:A:h}
repo=$(git -C "$here" rev-parse --show-toplevel)
dry=0
if [[ "${1:-}" == --dry-run ]]; then dry=1; shift; fi
[[ $# == 2 ]] || { print -u2 "Usage: $0 [--dry-run] <original-campaign-dir> <control-campaign-dir>"; exit 2; }
orig=${1:A}
control=${2:A}
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin"
export JAVA_HOME="$HOME/.sdkman/candidates/java/21.0.13.1+2-tem"
export PATH="$JAVA_HOME/bin:$HOME/.sdkman/candidates/maven/3.10.2/bin:$PATH"
export AI_JAVA_HOME="$JAVA_HOME" K6_BIN=/opt/homebrew/bin/k6 TOPOLOGY=native-local AI_K6_MODE=local KEEP_RAW=1
export AI_CAMPAIGN_CONFIG=live-handoff-integration AI_CAMPAIGN_ID=tweebyte-article-live-handoff-integration-v1 AI_MAX_ATTEMPTS=1
export LIVE_LLM_BASE_URL=http://127.0.0.1:8081 LIVE_LLM_MODEL="$HOME/.lmstudio/models/mlx-community/Qwen3.5-4B-MLX-4bit" LIVE_LLM_MAX_TOKENS=200
unset AI_DRY_RUN AI_DRY_RUN_STRICT AI_W0_CHECKPOINTS
cd "$repo"
if [[ "$dry" == 1 ]]; then
  exec env AI_DRY_RUN=1 AI_DRY_RUN_STRICT=1 "$here/../run.sh" campaign
fi
[[ -t 0 && "${TERM_PROGRAM:-}" == Apple_Terminal ]] || { print -u2 "Use interactive Terminal.app."; exit 2; }
test -f "$orig/resume-rest-exit-status"
grep -Eq 'campaign (complete|INCOMPLETE):' "$control/run.log" || { print -u2 "The controlled follow-up has not finished."; exit 2; }
[[ "$(/usr/sbin/sysctl -n kern.ipc.somaxconn)" == 4096 ]] || exit 2
if /bin/ps -axo comm | /usr/bin/grep -Ei 'Adguard.app/Contents/MacOS/Adguard|Ollama.app|opencode-cli|OpenCode.app'; then
  print -u2 "Quit active AdGuard, Ollama or OpenCode before running."; exit 2
fi
if /usr/sbin/lsof -nP -iTCP:9092 -sTCP:LISTEN; then
  print -u2 "The benchmark port is still occupied."; exit 2
fi
git diff --quiet 2a7d9ac596dd974d516f5650d8532222909884bc HEAD -- backend deployment
test -z "$(git status --porcelain --untracked-files=normal)"
for f in ca.crt truststore.p12 user-service.p12 tweet-service.p12; do
  test -s "$repo/deployment/docker-compose/tls/$f"
done
out="$repo/testing-results/performance/k6/ai-streaming-campaigns/$AI_CAMPAIGN_ID"
mkdir -p "$out"
printf '%s\n' 'INTEGRATION ONLY. No verified response completion or latency comparison.' > "$out/INTEGRATION_ONLY.txt"
if ! /usr/bin/curl -fSs --max-time 2 "$LIVE_LLM_BASE_URL/v1/models" > "$out/model-endpoint.json"; then
  export REALISM_MLX_LM_VERSION=0.32.2
  export REALISM_BACKEND_VENV="${orig%%/testing-results/*}/deployment/.venv-realism"
  export REALISM_BACKEND_PID_FILE="$out/started-mlx.pid" REALISM_BACKEND_LOG_FILE="$out/started-mlx.log"
  "$REALISM_BACKEND_VENV/bin/python" -c 'from importlib.metadata import version; import mlx_lm; assert tuple(version(p) for p in ("mlx-lm","mlx","transformers")) == ("0.32.2","0.32.5","5.26.0")'
  "$here/../realism-backend.sh" up --model "$LIVE_LLM_MODEL" --host 127.0.0.1 --port 8081 --parallel 8
  /usr/bin/curl -fSs --max-time 2 "$LIVE_LLM_BASE_URL/v1/models" > "$out/model-endpoint.json"
fi
server_pid="$(/usr/sbin/lsof -t -nP -iTCP:8081 -sTCP:LISTEN | /usr/bin/sort -u)"
server_cmd="$(/bin/ps -p "$server_pid" -o command=)"
[[ "$server_cmd" == *"-m mlx_lm.server --model $LIVE_LLM_MODEL"* && "$server_cmd" == *"--decode-concurrency 8 --prompt-concurrency 8"* && "$server_cmd" == *'"enable_thinking": false'* ]] || {
  print -u2 "The local model server does not match the recorded Qwen setup."; exit 2
}
printf '%s\n' "$server_cmd" > "$out/model-server-command.txt"
exec /usr/bin/caffeinate -dimsu "$here/../run.sh" campaign
