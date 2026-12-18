#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
work="$(mktemp -d)"
pg="tweebyte-provider-check-${work##*.}"
cleanup() {
  docker rm -f -v "$pg" >/dev/null 2>&1 || true
  rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

openssl req -x509 -newkey rsa:2048 -noenc -days 1 -subj /CN=localhost \
  -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1' \
  -keyout "$work/server.key" -out "$work/server.crt" >/dev/null 2>&1
POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export POSTGRES_PASSWORD
docker run --detach --rm --name "$pg" --publish '127.0.0.1::5432' \
  --env POSTGRES_PASSWORD --env POSTGRES_DB=provider_fixture \
  --volume "$work:/fixture:ro" postgres:16.4-alpine sh -ec '
    cp /fixture/server.crt /fixture/server.key /var/lib/postgresql/
    chown postgres:postgres /var/lib/postgresql/server.crt /var/lib/postgresql/server.key
    chmod 600 /var/lib/postgresql/server.key
    exec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/var/lib/postgresql/server.crt -c ssl_key_file=/var/lib/postgresql/server.key
  ' >/dev/null

ready=false
for _ in $(seq 1 45); do
  if docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres -d provider_fixture >/dev/null 2>&1; then
    ready=true
    break
  fi
  sleep 1
done
if [[ "$ready" != true ]]; then
  docker logs "$pg" >&2
  exit 1
fi
port="$(docker inspect --format '{{(index (index .NetworkSettings.Ports "5432/tcp") 0).HostPort}}' "$pg")"
url="postgresql://127.0.0.1:$port/provider_fixture"
for service in user tweet interaction; do
  docker exec -i "$pg" psql -q -v ON_ERROR_STOP=1 -U postgres -d provider_fixture \
    < "$root/backend/reactive/$service-service/src/main/resources/db/migration/V1__baseline.sql"
done
export TWEEBYTE_QUARKUS_IT_URL="$url" TWEEBYTE_QUARKUS_IT_USERNAME=postgres
export TWEEBYTE_QUARKUS_IT_PASSWORD="$POSTGRES_PASSWORD" TWEEBYTE_QUARKUS_IT_SSL_MODE=VERIFY_CA
export TWEEBYTE_QUARKUS_IT_SSL_ROOT_CERT="$work/server.crt"
export MICRONAUT_PG_URL="$url" MICRONAUT_PG_USERNAME=postgres MICRONAUT_PG_PASSWORD="$POSTGRES_PASSWORD"
export MICRONAUT_PG_SSL_MODE=VERIFY_CA MICRONAUT_PG_SSL_ROOT_CERT="$work/server.crt"
export HIBERNATE_PROVIDER_TEST=1 HIBERNATE_PROVIDER_TEST_URI="$url" HIBERNATE_PROVIDER_TEST_USER=postgres
export HIBERNATE_PROVIDER_TEST_PASSWORD="$POSTGRES_PASSWORD" HIBERNATE_PROVIDER_TEST_SSL_MODE=VERIFY_CA
export HIBERNATE_PROVIDER_TEST_SSL_ROOT_CERT="$work/server.crt"
unset POSTGRES_PASSWORD

wrapper="$root/backend/reactive/interaction-service/mvnw"
for module in sql-provider-spi sql-provider-spring; do
  "$wrapper" -B -ntp -f "$root/backend/reactive/$module/pom.xml" install "$@"
done
for module in quarkus-persistence micronaut-persistence hibernate-persistence; do
  "$wrapper" -B -ntp -f "$root/backend/reactive/$module/pom.xml" verify "$@"
done
