#!/bin/zsh -f
set -euo pipefail
umask 077
here=${0:A:h}
repo=$(git -C "$here" rev-parse --show-toplevel)
dry=0
if [[ "${1:-}" == --dry-run ]]; then dry=1; shift; fi
[[ $# == 1 ]] || { print -u2 "Usage: $0 [--dry-run] <original-campaign-dir>"; exit 2; }
orig=${1:A}
[[ -f "$orig/plan.jsonl" && -f "$orig/ledger.jsonl" && -f "$orig/resume-rest-shell.pid" ]] || {
  print -u2 "Original campaign artifacts missing"; exit 2;
}
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin"
export JAVA_HOME="$HOME/.sdkman/candidates/java/21.0.13.1+2-tem"
export PATH="$JAVA_HOME/bin:$HOME/.sdkman/candidates/maven/3.10.2/bin:$PATH"
export AI_JAVA_HOME="$JAVA_HOME" K6_BIN=/opt/homebrew/bin/k6 TOPOLOGY=native-local AI_K6_MODE=local KEEP_RAW=1
export AI_CAMPAIGN_CONFIG=handoff-completion AI_CAMPAIGN_ID=tweebyte-article-handoff-completion-v1
unset AI_DRY_RUN AI_DRY_RUN_STRICT AI_W0_CHECKPOINTS
cd "$repo"
if [[ "$dry" == 1 ]]; then
  exec env AI_DRY_RUN=1 AI_DRY_RUN_STRICT=1 "$here/../run.sh" campaign
fi
[[ -t 0 && "${TERM_PROGRAM:-}" == Apple_Terminal ]] || { print -u2 "Use interactive Terminal.app."; exit 2; }
[[ -f "$orig/resume-rest-exit-status" ]] || { print -u2 "Original campaign has not exited."; exit 2; }
p=$(<"$orig/resume-rest-shell.pid")
if /bin/ps -p "$p" -o command= | /usr/bin/grep -q 'tweebyte-resume-rest.sh'; then
  print -u2 "Original campaign launcher is still alive."; exit 2;
fi
[[ "$(/usr/sbin/sysctl -n kern.ipc.somaxconn)" == 4096 ]] || exit 2
for k in first hifirst; do
  [[ "$(/usr/sbin/sysctl -n "net.inet.ip.portrange.$k")" == 49152 ]] || exit 2
done
for k in last hilast; do
  [[ "$(/usr/sbin/sysctl -n "net.inet.ip.portrange.$k")" == 65535 ]] || exit 2
done
if /bin/ps -axo comm | /usr/bin/grep -Ei 'Adguard.app/Contents/MacOS/Adguard|Ollama.app|opencode-cli|OpenCode.app'; then
  print -u2 "Quit active AdGuard, Ollama or OpenCode before running."; exit 2;
fi
/usr/bin/git diff --quiet 2a7d9ac596dd974d516f5650d8532222909884bc HEAD -- backend deployment
test -z "$(git status --porcelain --untracked-files=normal)"
# Stop if another run has already filled W1/190 r1, or if the original did not finish its other planned work.
python3 - "$orig" <<'PY'
import json,sys
from pathlib import Path
d=Path(sys.argv[1])
planned={json.loads(l)['run_id'] for l in (d/'plan.jsonl').read_text().splitlines()}
ok={json.loads(l)['run_id'] for l in (d/'ledger.jsonl').read_text().splitlines() if json.loads(l)['status']=='ok'}
gaps={'primary.W0.async-handoff.sse.r650.p400.k150.canonical.mock.n1',
      'primary.W1.async-handoff.sse.r190.p400.k150.canonical.mock.n1',
      'pool-sweep.W0.async-pinned.sse.r415.p800.k150.canonical.mock.n3',
      'pool-sweep.W0.async-pinned.sse.r435.p800.k150.canonical.mock.n1',
      'pool-sweep.W0.async-pinned.sse.r435.p800.k150.canonical.mock.n3',
      'probe-output.W1.reactive.sse.r400.p400.k400.canonical.mock.n1'}
if len(planned)!=496 or len(ok)!=490 or planned-ok!=gaps:
    sys.exit('Original ledger is not the expected terminal state. Review remaining cells before starting.')
PY
exec /usr/bin/caffeinate -dimsu "$here/../run.sh" campaign
