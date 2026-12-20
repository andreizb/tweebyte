#!/usr/bin/env bash
# Assemble native service bundles and record their effective classpaths. No applications start.
set -euo pipefail
usage() { echo 'Usage: build-native.sh FRESH_OUTPUT_DIRECTORY [--host HOST] [--revision GIT_REVISION]'; }
if [[ ${1:-} == --help ]]; then usage; exit 0; fi
if [[ $# -lt 1 || $1 == -* ]]; then usage >&2; exit 2; fi
destination=$1
shift
requested_host=
revision=HEAD
while [[ $# -gt 0 ]]; do
  if [[ $# -lt 2 || -z $2 || $2 == -* ]]; then usage >&2; exit 2; fi
  case "$1" in
    --host) requested_host=$2 ;;
    --revision) revision=$2 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift 2
done
hosts=(spring-jpa spring-r2dbc jooq hibernate-stage micronaut)
matrix_hosts=()
if [[ -n $requested_host ]]; then
  case "$requested_host" in
    hibernate-stage|hibernate-mutiny) hosts=(hibernate-stage); matrix_hosts=(--host hibernate-stage --host hibernate-mutiny) ;;
    spring-jpa|entity-manager|hibernate-session) hosts=(spring-jpa); matrix_hosts=(--host spring-jpa --host entity-manager --host hibernate-session) ;;
    spring-r2dbc|jooq|micronaut) hosts=("$requested_host"); matrix_hosts=(--host "$requested_host") ;;
    *) echo "Unknown native package host $requested_host" >&2; exit 2 ;;
  esac
fi
root=$(cd "$(dirname "$0")/../.." && pwd)
source_commit=$(git -C "$root" rev-parse --verify --end-of-options "$revision^{commit}")
mkdir -p "$(dirname "$destination")"
mkdir "$destination"
out=$(cd "$destination" && pwd)
mkdir "$out/bundles"
cache=${TWEEBYTE_MAVEN_CACHE:-"$root/testing-results/phase-b-preparation/m2"}
mkdir -p "$cache"
cache=$(cd "$cache" && pwd)
jdk=eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125
printf '%s\n' "$source_commit" > "$out/source-commit.txt"
snapshot=$(mktemp -d "$out/.source.XXXXXXXX")
trap 'rm -rf -- "$snapshot"' EXIT
git -C "$root" archive "$source_commit" backend deployment/phase-b testing/phase_b | tar -x -C "$snapshot"
git -C "$root" status --porcelain --untracked-files=normal > "$out/source-status.txt"
printf '%s\n' "$jdk" > "$out/jdk-image.txt"
build_bundle() {
  local role=$1 package_host=$2 key="$2-$1" attempt
  for attempt in 1 2; do
    if docker run --rm --cpus 1 --memory 1792m \
        --mount "type=bind,src=$snapshot/backend,dst=/src/backend" \
        --mount "type=bind,src=$snapshot/deployment/phase-b/package-native.sh,dst=/src/package-native.sh,readonly" \
        --user "$(id -u):$(id -g)" -e HOME=/tmp -e MAVEN_USER_HOME=/maven \
        --mount "type=bind,src=$cache,dst=/maven" --mount "type=bind,src=$out/bundles,dst=/bundles" \
        -e "MAVEN_OPTS=-Xmx640m -Duser.home=/tmp -Dmaven.repo.local=/maven/repository" \
        "$jdk" bash /src/package-native.sh "$role" "$package_host" "/bundles/$key" > "$out/$key.log" 2>&1; then
      return 0
    fi
    printf 'Native package failed for %s (attempt %s).\n' "$key" "$attempt" >&2
    tail -n 40 "$out/$key.log" >&2
    if [[ $attempt == 2 ]] || ! grep -Eiq 'too many requests|toomanyrequests|(status|error|HTTP( response code)?)[^0-9]{0,15}(429|502|503|504)|TLS handshake timeout|connection reset by peer|temporary failure in name resolution' "$out/$key.log"; then
      return 1
    fi
    mv -- "$out/$key.log" "$out/$key.first-attempt.log"
    if [[ -d $out/bundles/$key ]]; then mv -- "$out/bundles/$key" "$out/$key.first-attempt"; fi
    sleep 10
  done
}

status=0
for host in "${hosts[@]}"; do
  roles=(user tweet interaction)
  if [[ $host == spring-* || -n $requested_host ]]; then roles+=(gateway); fi
  for role in "${roles[@]}"; do
    package_host=$host
    if [[ $role == gateway && $host != spring-jpa ]]; then package_host=spring-r2dbc; fi
    key="$package_host-$role"
    if ! build_bundle "$role" "$package_host"; then
      printf '%s\n' "$key" >> "$out/failed-bundles.txt"
      status=1
    fi
  done
done
if [[ $status == 0 ]]; then
  python3 "$snapshot/testing/phase_b/package_matrix.py" --require-supported --bundles "$out/bundles" "${matrix_hosts[@]}" > "$out/package-register.json"
fi
exit "$status"
