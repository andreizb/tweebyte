#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
container="tweebyte-jooq-check-$$"
docker run --detach --rm --name "$container" --publish 127.0.0.1::5432 \
  --env POSTGRES_USER=fixture --env POSTGRES_PASSWORD=fixture-password --env POSTGRES_DB=tweebyte_fixture \
  postgres:16.4-alpine >/dev/null
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT

port="$(docker port "$container" 5432/tcp)"
for ((attempt=0; attempt < 60; attempt++)); do
  if docker exec "$container" pg_isready -U fixture -d tweebyte_fixture >/dev/null 2>&1; then
    export TWEEBYTE_PG_URL="jdbc:postgresql://${port}/tweebyte_fixture" TWEEBYTE_PG_USER=fixture TWEEBYTE_PG_PASSWORD=fixture-password
    "$root/testing/functional-equivalence/mvnw" -B -ntp -f "$root/backend/reactive/jooq-persistence/pom.xml" verify
    exit
  fi
  sleep 1
done

docker logs "$container" >&2
exit 1
