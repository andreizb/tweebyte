#!/usr/bin/env bash
# realism-backend.sh — host-side mlx_lm.server lifecycle for the §5.13 realism subset.
#
# Why this script exists. The realism subset (RESULTS.md
# §5.13) needs a *concurrent-batching* OpenAI-compatible LLM endpoint serving
# the same Qwen3.5-4B-MLX-4bit weights the mock was calibrated against (§5.2).
# LM Studio's MLX runtime hard-rejects --parallel > 1 for vision-architecture
# models (the empirical probe is in §5.13.1). The cleanest pivot is Apple's
# mlx-lm package — `mlx_lm.server` accepts --decode-concurrency / --prompt-
# concurrency and serves the *same on-disk MLX weights* with continuous
# batching, so calibration source and realism path differ only in the runtime
# (not in the model architecture or quantization).
#
# This script does NOT go in deployment/docker-compose/compose.sh. That script orchestrates
# Docker stacks; mlx_lm.server is a host-side process because Docker Desktop
# on macOS cannot pass through Apple Silicon Metal to containers, and
# vision-arch MLX models need Metal.
#
# Usage:
#   ./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh up [--port 8081] [--parallel 8] [--model <path>]
#   ./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh down
#   ./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh status
#
# Once this script is up, point the SUT at it for a native-local live run with
# no Docker on the measured path. The `realism-live` runner
# profile sets AI_BACKEND/LIVE_LLM_* (and keeps LIVE_LLM_MAX_TOKENS consistent with the
# recorded tokens_per_response) for you:
#
#   ./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh up
#   LIVE_LLM_BASE_URL=http://127.0.0.1:8081 \
#     LIVE_LLM_MODEL=<local dir of mlx-community/Qwen3.5-4B-MLX-4bit> \
#     TOPOLOGY=native-local \
#     ./testing/performance/k6/workloads/ai-stream-summarize/run.sh realism-live both
# The standard campaign's live probe uses the same server (campaign/README.md); check it first with
# campaign/live_smoke.py.
#
# Heap: native-local has no compose `mem_limit`, so the runner's default `-Xmx4g`
# posture applies (AGENTS.md). The old Docker recipe (`-Xms1g -Xmx1500m
# -XX:+AlwaysPreTouch`, sized to dodge an 8 GB compose mem_limit) is OBSOLETE here —
# only narrow the heap as a clearly labelled live exception via
# AI_TWEET_JAVA_TOOL_OPTIONS if you need to free host RAM for mlx_lm.server.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../../../.." && pwd)"

VENV_DIR="${REALISM_BACKEND_VENV:-${REPO_ROOT}/deployment/.venv-realism}"
PID_FILE="${REALISM_BACKEND_PID_FILE:-/tmp/realism-backend.pid}"
LOG_FILE="${REALISM_BACKEND_LOG_FILE:-/tmp/realism-backend.log}"

# The model directory comes from LIVE_LLM_MODEL (the same variable the campaign fingerprints) or --model.
DEFAULT_MODEL="${LIVE_LLM_MODEL:-}"
DEFAULT_PORT=8081
DEFAULT_PARALLEL=8
# Loopback only: the native-local measured path never needs the model server on another interface.
DEFAULT_HOST="${REALISM_BACKEND_HOST:-127.0.0.1}"
# Pinned mlx-lm: the version the realism subset recorded (old RESULTS.md 5.13.1). A venv with another version is
# refused, not silently upgraded; set REALISM_MLX_LM_VERSION deliberately to change it (and record why).
MLX_LM_VERSION="${REALISM_MLX_LM_VERSION:-0.31.3}"
RECEIPT_FILE="${PID_FILE%.pid}.json"
# enable_thinking=false disables Qwen3.5's reasoning-mode token emission.
# Without this the streaming response emits delta.reasoning chunks that
# Spring AI's OpenAI client filters out, leaving the SUT-visible response
# empty. See §5.13.2 for the empirical evidence and pivot decision.
DEFAULT_CHAT_TEMPLATE_ARGS='{"enable_thinking": false}'

usage() {
  cat <<EOF
Usage:
  ./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh up   [options]
  ./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh down
  ./testing/performance/k6/workloads/ai-stream-summarize/realism-backend.sh status

Options for 'up':
  --model <path>      MLX model dir (default: \$LIVE_LLM_MODEL)
  --host <addr>       Listen address (default: $DEFAULT_HOST, loopback)
  --port <int>        Listen port (default: $DEFAULT_PORT)
  --parallel <int>    --decode-concurrency / --prompt-concurrency
                      (default: $DEFAULT_PARALLEL)
  --chat-template-args <json>
                      Forwarded to mlx_lm.server. Default disables Qwen
                      reasoning mode: $DEFAULT_CHAT_TEMPLATE_ARGS

Environment overrides:
  REALISM_BACKEND_VENV       venv path (default: ./deployment/.venv-realism)
  REALISM_BACKEND_PID_FILE   pid file path; the launch receipt is written next to it as <name>.json
  REALISM_BACKEND_LOG_FILE   log file path
  REALISM_MLX_LM_VERSION     pinned mlx-lm version (default $MLX_LM_VERSION)

'status --json' prints the launch receipt (model, host, port, flags, python, mlx-lm, mlx and transformers
versions). mlx-lm is pinned; pip resolves mlx (>= 0.31.2) and transformers (>= 5.0.0) once when the venv is
created, so keep the same venv for the pilot and the campaign; the campaign records and then pins all three.
EOF
}

dist_version() {
  "$VENV_DIR/bin/python" -c "import importlib.metadata as m; print(m.version('$1'))" 2>/dev/null || true
}

ensure_venv() {
  if [ ! -d "$VENV_DIR" ]; then
    echo "Creating venv at $VENV_DIR ..." >&2
    python3 -m venv "$VENV_DIR"
  fi
  if ! "$VENV_DIR/bin/python" -c 'import mlx_lm' 2>/dev/null; then
    echo "Installing mlx-lm==$MLX_LM_VERSION into venv ..." >&2
    "$VENV_DIR/bin/pip" install --quiet "mlx-lm==$MLX_LM_VERSION"
  fi
  local have
  have="$(dist_version mlx-lm)"
  if [ "$have" != "$MLX_LM_VERSION" ]; then
    echo "mlx-lm in $VENV_DIR is $have, the pin is $MLX_LM_VERSION; rebuild the venv or set REALISM_MLX_LM_VERSION" >&2
    exit 1
  fi
}

cmd_up() {
  local model="$DEFAULT_MODEL"
  local host="$DEFAULT_HOST"
  local port="$DEFAULT_PORT"
  local parallel="$DEFAULT_PARALLEL"
  local chat_template_args="$DEFAULT_CHAT_TEMPLATE_ARGS"

  while [ $# -gt 0 ]; do
    case "$1" in
      --model) model="$2"; shift 2 ;;
      --host) host="$2"; shift 2 ;;
      --port) port="$2"; shift 2 ;;
      --parallel) parallel="$2"; shift 2 ;;
      --chat-template-args) chat_template_args="$2"; shift 2 ;;
      *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
    esac
  done

  if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "realism-backend already running (pid $(cat "$PID_FILE"))" >&2
    exit 0
  fi

  [ -n "$model" ] && [ -d "$model" ] || { echo "model directory not found: '${model}' (set LIVE_LLM_MODEL or --model)" >&2; exit 1; }
  ensure_venv

  echo "Starting mlx_lm.server: model=$model host=$host port=$port parallel=$parallel" >&2
  echo "  chat-template-args=$chat_template_args" >&2
  # Loopback by default: host-local clients reach it at 127.0.0.1:PORT (the native-local path).
  "$VENV_DIR/bin/python" -m mlx_lm.server \
    --model "$model" \
    --host "$host" \
    --port "$port" \
    --decode-concurrency "$parallel" \
    --prompt-concurrency "$parallel" \
    --chat-template-args "$chat_template_args" \
    --log-level INFO \
    > "$LOG_FILE" 2>&1 &
  local pid=$!
  echo "$pid" > "$PID_FILE"
  MODEL="$model" HOST="$host" PORT="$port" PARALLEL="$parallel" CTA="$chat_template_args" PID="$pid" \
    MLX_LM="$(dist_version mlx-lm)" MLX="$(dist_version mlx)" TRANSFORMERS="$(dist_version transformers)" \
    PY="$("$VENV_DIR/bin/python" -V 2>&1)" \
    python3 -c 'import json, os, time
e = os.environ
print(json.dumps({"server": "mlx_lm.server", "pid": int(e["PID"]), "model": e["MODEL"], "host": e["HOST"],
  "port": int(e["PORT"]), "decode_concurrency": int(e["PARALLEL"]), "prompt_concurrency": int(e["PARALLEL"]),
  "chat_template_args": e["CTA"], "python": e["PY"], "mlx_lm": e["MLX_LM"], "mlx": e["MLX"],
  "transformers": e["TRANSFORMERS"], "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=2))' > "$RECEIPT_FILE"
  echo "Started pid=$pid; waiting for readiness ..." >&2
  for _ in $(seq 1 30); do
    if curl -sS --max-time 2 -X POST "http://127.0.0.1:$port/v1/chat/completions" \
         -H "Content-Type: application/json" \
         -d "{\"model\":\"$model\",\"messages\":[{\"role\":\"user\",\"content\":\"ping\"}],\"max_tokens\":5,\"stream\":false}" \
         2>/dev/null | grep -q '"choices"'; then
      echo "realism-backend ready on port $port (pid $pid)" >&2
      exit 0
    fi
    sleep 2
  done
  echo "realism-backend did not become ready in 60s; check $LOG_FILE" >&2
  exit 1
}

cmd_down() {
  if [ ! -f "$PID_FILE" ]; then
    echo "no pid file at $PID_FILE; nothing to stop" >&2
    exit 0
  fi
  local pid
  pid="$(cat "$PID_FILE")"
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid"
    echo "Stopped pid=$pid" >&2
  fi
  rm -f "$PID_FILE" "$RECEIPT_FILE"
}

cmd_status() {
  if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    if [ "${1:-}" = "--json" ] && [ -f "$RECEIPT_FILE" ]; then cat "$RECEIPT_FILE"; exit 0; fi
    echo "realism-backend running (pid $(cat "$PID_FILE"))"
    exit 0
  fi
  echo "realism-backend not running"
  exit 1
}

if [ $# -lt 1 ]; then
  usage
  exit 1
fi

action="$1"
shift
case "$action" in
  up) cmd_up "$@" ;;
  down) cmd_down ;;
  status) cmd_status "$@" ;;
  *) usage; exit 1 ;;
esac
