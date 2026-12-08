#!/bin/zsh -f
set -euo pipefail
umask 077
here=${0:A:h}
repo=$(git -C "$here" rev-parse --show-toplevel)
dry=0
if [[ "${1:-}" == --dry-run ]]; then dry=1; shift; fi
[[ $# == 2 ]] || { print -u2 "Usage: $0 [--dry-run] <original-campaign-dir> <handoff-supplement-dir>"; exit 2; }
orig=${1:A}
supplement=${2:A}
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin"
export JAVA_HOME="$HOME/.sdkman/candidates/java/21.0.13.1+2-tem"
export PATH="$JAVA_HOME/bin:$HOME/.sdkman/candidates/maven/3.10.2/bin:$PATH"
export AI_JAVA_HOME="$JAVA_HOME" K6_BIN=/opt/homebrew/bin/k6 TOPOLOGY=native-local AI_K6_MODE=local KEEP_RAW=1
export AI_CAMPAIGN_CONFIG=controlled-followup AI_CAMPAIGN_ID=tweebyte-article-controlled-followup-v1 AI_MAX_ATTEMPTS=1
export AI_FROZEN_ORIGINAL_PLAN="$orig/plan.jsonl" AI_FROZEN_SUPPLEMENT_PLAN="$supplement/plan.jsonl"
unset AI_DRY_RUN AI_DRY_RUN_STRICT AI_W0_CHECKPOINTS
cd "$repo"
if [[ "$dry" == 1 ]]; then
  exec env AI_DRY_RUN=1 AI_DRY_RUN_STRICT=1 "$here/../run.sh" campaign
fi
[[ -t 0 && "${TERM_PROGRAM:-}" == Apple_Terminal ]] || { print -u2 "Use interactive Terminal.app."; exit 2; }
test -f "$orig/resume-rest-exit-status"
grep -Eq 'campaign (complete|INCOMPLETE):' "$supplement/run.log" || { print -u2 "The handoff supplement has not finished."; exit 2; }
python3 - "$supplement/ledger.jsonl" "$here/controlled-followup.json" <<'PY_LEDGER'
import json,sys
from pathlib import Path
ledger=[json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
for rid in json.loads(Path(sys.argv[2]).read_text())["supplement_pick_ids"]:
    if [(r["attempt"],r["status"]) for r in ledger if r["run_id"]==rid] != [(1,"quarantined")]:
        sys.exit(f"Review already retried or changed handoff supplement status: {rid}")
PY_LEDGER
[[ "$(/usr/sbin/sysctl -n kern.ipc.somaxconn)" == 4096 ]] || exit 2
for k in first hifirst; do
  [[ "$(/usr/sbin/sysctl -n "net.inet.ip.portrange.$k")" == 49152 ]] || exit 2
done
for k in last hilast; do
  [[ "$(/usr/sbin/sysctl -n "net.inet.ip.portrange.$k")" == 65535 ]] || exit 2
done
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
exec /usr/bin/caffeinate -dimsu "$here/../run.sh" campaign
