#!/usr/bin/env bash
set -euo pipefail

module_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$module_dir/../../.." && pwd)"
wrapper="$repo_root/testing/functional-equivalence/mvnw"
port="$(python3 - <<'PY'
import socket
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"
container="native-micronaut-pg-$$"

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: Docker is required to start the isolated PostgreSQL fixture." >&2
  exit 2
fi

cleanup() {
  docker rm -f "$container" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

# The Postgres entrypoint reads init scripts as the unprivileged postgres user.
chmod 644 "$module_dir/src/main/resources/schema.sql"

docker run --detach --rm --name "$container" \
  --publish "127.0.0.1:${port}:5432" \
  --env POSTGRES_PASSWORD=rouse-fixture \
  --env POSTGRES_DB=rouse_fixture \
  --volume "$module_dir/src/main/resources/schema.sql:/docker-entrypoint-initdb.d/1-schema.sql:ro" \
  postgres:16.4-alpine >/dev/null

ready=0
for _ in $(seq 1 60); do
  table="$(docker exec -e PGPASSWORD=rouse-fixture "$container" \
      psql -XAtq -h 127.0.0.1 -U postgres -d rouse_fixture \
      -c "SELECT to_regclass('public.consumer_post')" 2>/dev/null || true)"
  if [[ "$table" == consumer_post ]]; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then
  echo "ERROR: PostgreSQL did not become ready; preserving its logs below." >&2
  docker logs "$container" >&2 || true
  exit 1
fi

export ROUSE_PG_USER=postgres
export ROUSE_PG_PASSWORD=rouse-fixture
export ROUSE_JDBC_URL="jdbc:postgresql://127.0.0.1:${port}/rouse_fixture"
export ROUSE_R2DBC_URL="r2dbc:postgresql://127.0.0.1:${port}/rouse_fixture"
if ! "$wrapper" -f "$module_dir/pom.xml" test; then
  echo "ERROR: Micronaut consumer tests failed; PostgreSQL logs follow." >&2
  docker logs "$container" >&2 || true
  exit 1
fi
