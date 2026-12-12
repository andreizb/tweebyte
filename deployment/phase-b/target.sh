#!/usr/bin/env bash
# Render the selected target or start a separately authorized frozen target.
set -euo pipefail
if [[ $# != 5 || ( $1 != render && $1 != check && $1 != up ) ]]; then
  echo 'Usage: target.sh render|check|up PLAN.json IMAGES.json FIXTURE_DIR OUTPUT.json' >&2
  exit 2
fi
action=$1
plan=$2
images=$3
fixture=$4
output=$5
root=$(cd "$(dirname "$0")/../.." && pwd)
base=$(mktemp)
candidate=$(mktemp "${output}.tmp.XXXXXXXX")
trap 'rm -f "$base" "$candidate"' EXIT
stack=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["stack"])' "$plan")
case "$stack" in async) compose_stack=async ;; reactive|jooq|micronaut|hibernate-stage|hibernate-mutiny) compose_stack=reactive ;;
  *) echo "Unsupported whole-application deployment profile: $stack" >&2; exit 2 ;; esac
fragment="$root/deployment/docker-compose"
compose=(docker compose --project-directory "$root" -p "${TWEEBYTE_PROJECT:-tweebyte-phase-b}")
files=(-f "$fragment/infrastructure.yml" -f "$fragment/$compose_stack.yml")
if [[ $stack != "$compose_stack" ]]; then files+=(-f "$fragment/$stack.yml"); fi
files+=(-f "$fragment/frontend.yml")
"${compose[@]}" --profile '*' "${files[@]}" config --format json --no-interpolate > "$base"
set -- --base "$base" --plan "$plan" --images "$images" --fixture "$fixture"
if [[ -n ${TWEEBYTE_INTEGRATION_FREEZE:-} ]]; then
  set -- "$@" --integration-freeze "$TWEEBYTE_INTEGRATION_FREEZE"
fi
python3 "$root/testing/phase_b/render.py" "$@" \
  --listen "${TWEEBYTE_LISTEN:-127.0.0.1}" --infra-listen "${TWEEBYTE_INFRA_LISTEN:-127.0.0.1}" > "$candidate"
"${compose[@]}" -f "$candidate" config --quiet --no-interpolate
if [[ $action != render ]]; then
  if [[ -z ${TWEEBYTE_SERVICE_USER:-} && $(id -u) != 0 ]]; then
    export TWEEBYTE_SERVICE_USER="$(id -u):$(id -g)"
  fi
  # Expanded credentials stay in the pipe. Only the redacted check result goes to stdout.
  "${compose[@]}" -f "$candidate" config --format json |
    python3 "$root/testing/phase_b/check_target.py" --plan "$plan" --images "$images" --fixture "$fixture"
fi
mv "$candidate" "$output"
if [[ $action == up ]]; then
  "${compose[@]}" -f "$output" up --detach --no-build --wait
fi
