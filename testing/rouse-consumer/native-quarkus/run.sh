#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
module="$repo_root/testing/rouse-consumer/native-quarkus"
wrapper="$repo_root/testing/functional-equivalence/mvnw"
image="${ROUSE_PG_IMAGE:-postgres:16.4-alpine}"
container="rouse-native-quarkus-pg-$$"
mode="${1:-jvm}"

if [[ $# -gt 1 || ( "$mode" != jvm && "$mode" != --native ) ]]; then
  echo 'Usage: run.sh [--native]' >&2
  exit 2
fi

if ! command -v docker >/dev/null 2>&1; then
  echo 'ERROR: Docker is required for the PostgreSQL integration fixture.' >&2
  exit 2
fi
if [[ ! -x "$wrapper" ]]; then
  echo "ERROR: Maven wrapper is unavailable: $wrapper" >&2
  exit 2
fi

if ! command -v java >/dev/null 2>&1 && [[ ! -x "${JAVA_HOME:-}/bin/java" ]]; then
  echo 'ERROR: Set JAVA_HOME to a Java 25 JDK.' >&2
  exit 2
fi
if [[ "$mode" == --native ]] && ! command -v native-image >/dev/null 2>&1 \
  && [[ ! -x "${JAVA_HOME:-}/bin/native-image" ]]; then
  echo 'ERROR: A GraalVM JDK with native-image is required for --native.' >&2
  exit 2
fi

unused_port() {
  python3 - <<'PY'
import socket
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
}
port="$(unused_port)"
cleanup() {
  if [[ -n "${native_pid:-}" ]]; then
    kill "$native_pid" >/dev/null 2>&1 || true
    wait "$native_pid" >/dev/null 2>&1 || true
  fi
  docker rm -f "$container" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

docker run --detach --rm --name "$container" \
  --publish "127.0.0.1:${port}:5432" \
  --env POSTGRES_PASSWORD=rouse-fixture \
  --env POSTGRES_DB=rouse_fixture \
  "$image" >/dev/null

ready=0
for _ in $(seq 1 60); do
  if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres -d rouse_fixture >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then
  echo 'ERROR: PostgreSQL did not become ready; container logs follow.' >&2
  docker logs "$container" >&2 || true
  exit 1
fi

export ROUSE_PG_REACTIVE_URL="postgresql://127.0.0.1:${port}/rouse_fixture"
export ROUSE_PG_USER=postgres
export ROUSE_PG_PASSWORD=rouse-fixture
args=(-B -ntp -f "$module/pom.xml")
if [[ -n "${MAVEN_SETTINGS:-}" ]]; then
  args+=(-s "$MAVEN_SETTINGS" "-Dmaven.settings=$MAVEN_SETTINGS")
fi
if [[ -n "${MAVEN_REPO_LOCAL:-}" ]]; then
  args+=("-Dmaven.repo.local=$MAVEN_REPO_LOCAL")
fi
if [[ -n "${JAVA_TRUSTSTORE:-}" ]]; then
  args+=("-Djavax.net.ssl.trustStore=$JAVA_TRUSTSTORE")
fi
if [[ "$mode" == jvm ]]; then
  "$wrapper" "${args[@]}" verify
  exit
fi

"$wrapper" "${args[@]}" -DskipTests package quarkus:build \
  -Dquarkus.native.enabled=true -Dquarkus.package.jar.enabled=false
binary=("$module"/target/*-runner)
if [[ ${#binary[@]} != 1 || ! -x "${binary[0]}" ]]; then
  echo "ERROR: Expected one native executable in $module/target." >&2
  exit 1
fi

http_port="$(unused_port)"
native_log="$module/target/native-http.log"
QUARKUS_HTTP_HOST=127.0.0.1 QUARKUS_HTTP_PORT="$http_port" \
  "${binary[0]}" >"$native_log" 2>&1 &
native_pid=$!
if ! python3 "$module/check-native-http.py" "$http_port"; then
  cat "$native_log" >&2
  exit 1
fi
