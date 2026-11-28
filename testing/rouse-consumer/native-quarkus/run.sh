#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
module="$repo_root/testing/rouse-consumer/native-quarkus"
wrapper="$repo_root/testing/functional-equivalence/mvnw"
image="${ROUSE_PG_IMAGE:-postgres:16.4-alpine}"
container="rouse-native-quarkus-pg-$$"

if ! command -v docker >/dev/null 2>&1; then
  echo 'ERROR: Docker is required for the PostgreSQL integration fixture.' >&2
  exit 2
fi
if [[ ! -x "$wrapper" ]]; then
  echo "ERROR: Maven wrapper is unavailable: $wrapper" >&2
  exit 2
fi

export JAVA_HOME="${JAVA_HOME:-/tmp/tweebyte-tools/jdk25}"
export PATH="$JAVA_HOME/bin:$PATH"
if [[ ! -x "$JAVA_HOME/bin/java" ]]; then
  echo "ERROR: Java 25 runtime is unavailable at $JAVA_HOME." >&2
  exit 2
fi

port="$(python3 - <<'PY'
import socket
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"
cleanup() {
  docker rm -f "$container" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

docker run --detach --rm --name "$container" \
  --publish "127.0.0.1:${port}:5432" \
  --env POSTGRES_PASSWORD=rouse-fixture \
  --env POSTGRES_DB=rouse_fixture \
  "$image" >/dev/null

ready=0
for _ in $(seq 1 60); do
  if docker exec "$container" pg_isready -U postgres -d rouse_fixture >/dev/null 2>&1; then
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
maven_repo="$repo_root/testing-results/campaign/cache/maven/repository"
settings="${MAVEN_SETTINGS:-/tmp/tweebyte-tools/maven-settings.xml}"
mkdir -p "$maven_repo"
export MAVEN_USER_HOME="$repo_root/testing-results/campaign/cache/maven"
export MAVEN_SETTINGS="$settings"
export MAVEN_REPO_LOCAL="$maven_repo"
export JAVA_TRUSTSTORE="${JAVA_TRUSTSTORE:-/etc/ssl/certs/java/cacerts}"
export MAVEN_OPTS="${MAVEN_OPTS:-} -Djavax.net.ssl.trustStore=$JAVA_TRUSTSTORE -Dmaven.settings=$settings -Dmaven.repo.local=$maven_repo"

"$wrapper" -B -ntp \
  -s "$settings" \
  -Dmaven.settings="$settings" \
  -Dmaven.repo.local="$maven_repo" \
  -f "$module/pom.xml" verify
