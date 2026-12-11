#!/usr/bin/env bash
# Functional Maven tests against a short-lived PostgreSQL database, with no host ports.
set -euo pipefail
case "${1:-all}" in all|pg-only|hibernate-only) ;; *) echo 'Usage: qualify-providers.sh [all|pg-only|hibernate-only]' >&2; exit 2 ;; esac
root=$(cd "$(dirname "$0")/../.." && pwd)
scratch="$root/testing-results/phase-b-preparation"
mkdir -p "$scratch/m2"
evidence=$(mktemp -d "$scratch/providers-XXXXXXXX")
source_commit=$(git -C "$root" rev-parse HEAD)
printf '%s\n' "$source_commit" > "$evidence/source-commit.txt"
snapshot=$(mktemp -d "$evidence/.source.XXXXXXXX")
git -C "$root" archive "$source_commit" backend/reactive | tar -x -C "$snapshot"
project=$(basename "$evidence" | tr '[:upper:]' '[:lower:]')
jdk='eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125'
pg='postgres:16-alpine@sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea'
tls=$(mktemp -d "$scratch/provider-tls-XXXXXXXX")
chmod 0700 "$tls"
db=
network=
cleanup() {
  rm -rf -- "$snapshot"
  if [[ -n $db ]]; then docker rm -fv "$db" >/dev/null; fi
  if [[ -n $network ]]; then docker network rm "$network" >/dev/null; fi
  rm -f "$tls/server.key" "$tls/database.crt" "$tls/request.cnf" "$tls/other.key" "$tls/other.crt"
  rmdir "$tls"
}
trap cleanup EXIT
cat > "$tls/request.cnf" <<'CNF'
[req]
distinguished_name = subject
x509_extensions = extensions
prompt = no
[subject]
CN = database
[extensions]
subjectAltName = DNS:database
basicConstraints = critical,CA:true
CNF
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -config "$tls/request.cnf" \
  -keyout "$tls/server.key" -out "$tls/database.crt" > /dev/null 2>&1
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -config "$tls/request.cnf" \
  -keyout "$tls/other.key" -out "$tls/other.crt" > /dev/null 2>&1
network=$(docker network create "$project")
export POSTGRES_PASSWORD
POSTGRES_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
db=$(docker run -d --network "$network" --network-alias database --network-alias other-database-name --cpus=.5 --memory=256m \
  --tmpfs /var/lib/postgresql/data:rw,size=128m --label "tweebyte.qualification=$project" \
  --mount "type=bind,src=$tls,dst=/qualification-tls,readonly" -e POSTGRES_PASSWORD -e POSTGRES_DB=qualification \
  --entrypoint sh "$pg" -ec 'cp /qualification-tls/server.key /tmp/qualification.key
    cp /qualification-tls/database.crt /tmp/qualification.crt
    chown postgres:postgres /tmp/qualification.key; chmod 600 /tmp/qualification.key
    exec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/tmp/qualification.crt -c ssl_key_file=/tmp/qualification.key')
ready=0
for attempt in {1..60}; do
  if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres -d qualification >/dev/null; then ready=1; break; fi
  sleep 1
done
[[ $ready == 1 ]] || { docker logs "$db" > "$evidence/database.log"; exit 1; }
sql=(docker exec -i "$db" psql -X -v ON_ERROR_STOP=1 -U postgres -d qualification)
# This provider test intentionally reads all three V1 layouts through its one test connection.
# Application deployments keep separate service-owned databases/schemas.
for role in user tweet interaction; do
  "${sql[@]}" < "$snapshot/backend/reactive/$role-service/src/main/resources/db/migration/V1__baseline.sql" >/dev/null
done
"${sql[@]}" -Atc 'select version()' > "$evidence/db-version.txt"
docker image inspect "$pg" --format '{{json .RepoDigests}}' > "$evidence/db-digest.json"
export HIBERNATE_PROVIDER_TEST_PASSWORD="$POSTGRES_PASSWORD" TWEEBYTE_QUARKUS_IT_PASSWORD="$POSTGRES_PASSWORD"
export TWEEBYTE_PG_PASSWORD="$POSTGRES_PASSWORD" MICRONAUT_PG_PASSWORD="$POSTGRES_PASSWORD"
runner=(docker run --rm --cpus=1 --memory=2048m --network "$network"
  --mount "type=bind,src=$snapshot/backend/reactive,dst=/src"
  --mount "type=bind,src=$scratch/m2,dst=/root/.m2"
  --mount "type=bind,src=$evidence,dst=/evidence"
  --workdir /src/tweet-service -e MAVEN_OPTS=-Xmx768m
  --mount "type=bind,src=$tls/database.crt,dst=/db-ca.crt,readonly"
  --mount "type=bind,src=$tls/other.crt,dst=/other-ca.crt,readonly"
  -e TWEEBYTE_QUARKUS_IT_SSL_MODE=VERIFY_FULL -e TWEEBYTE_QUARKUS_IT_SSL_ROOT_CERT=/db-ca.crt
  -e TWEEBYTE_PG_URL=jdbc:postgresql://database:5432/qualification -e TWEEBYTE_PG_USER=postgres -e TWEEBYTE_PG_PASSWORD
  -e MICRONAUT_PG_URL=postgresql://database:5432/qualification -e MICRONAUT_PG_USERNAME=postgres
  -e MICRONAUT_PG_PASSWORD -e MICRONAUT_PG_SSL_MODE=verify-full -e MICRONAUT_PG_SSL_ROOT_CERT=/db-ca.crt
  -e HIBERNATE_PROVIDER_TEST=1 -e HIBERNATE_PROVIDER_TEST_URI=postgresql://database:5432/qualification
  -e HIBERNATE_PROVIDER_TEST_SSL_MODE=VERIFY_FULL -e HIBERNATE_PROVIDER_TEST_SSL_ROOT_CERT=/db-ca.crt
  -e HIBERNATE_PROVIDER_TEST_OTHER_CA=/other-ca.crt
  -e HIBERNATE_PROVIDER_TEST_OTHER_HOST_URI=postgresql://other-database-name:5432/qualification
  -e HIBERNATE_PROVIDER_TEST_USER=postgres -e HIBERNATE_PROVIDER_TEST_PASSWORD
  -e TWEEBYTE_QUARKUS_IT_URL=postgresql://database:5432/qualification
  -e TWEEBYTE_QUARKUS_IT_USERNAME=postgres -e TWEEBYTE_QUARKUS_IT_PASSWORD)
"${runner[@]}" "$jdk" java -XshowSettings:properties -version >"$evidence/java.txt" 2>&1
maven() { "${runner[@]}" "$jdk" ./mvnw -B -ntp "$@"; }
maven -f ../sql-provider-spi/pom.xml -DskipTests install >"$evidence/spi.log" 2>&1
status=0
# Exercise the exact application client with the shared Vert.x release even when the Quarkus augmentation itself fails.
if [[ ${1:-all} != hibernate-only ]]; then
  if maven -f ../quarkus-persistence/pom.xml -Pphase-b -DskipTests test-compile dependency:build-classpath \
      -DincludeScope=test -Dmdep.outputFile=/evidence/transport-classpath.txt > "$evidence/transport-build.log" 2>&1; then
    "${runner[@]}" "$jdk" sh -ec 'cd /src/quarkus-persistence
      exec java -Xlog:class+load=info:file=/evidence/transport-classes.log -cp "target/classes:target/test-classes:$(cat /evidence/transport-classpath.txt)" ro.tweebyte.persistence.quarkus.PgTransportProbe' \
      > "$evidence/transport.log" 2>&1 || status=1
  else
    status=1
  fi
fi
providers=(hibernate micronaut jooq quarkus)
if [[ ${1:-all} == pg-only ]]; then providers=(quarkus); fi
if [[ ${1:-all} == hibernate-only ]]; then providers=(hibernate); fi
for provider in "${providers[@]}"; do
  module="../$provider-persistence/pom.xml"
  opts=()
  test_class=HibernateProviderPostgresTest
  if [[ $provider == quarkus ]]; then opts+=(-Pphase-b); test_class=QuarkusPgPoolSqlProviderPostgresTest; fi
  selection=$test_class
  if [[ $provider == micronaut ]]; then
    test_class=MicronautDataPostgresIntegrationTest
    selection=$test_class
  elif [[ $provider == jooq ]]; then
    test_class=JooqPostgresTest
    selection="$test_class#appProfileRunsDomainWritesQueriesAndRollbacksThroughJooq+statementBindingAndResultMetadataUseTheR2dbcContract+batchesGeneratedValuesAndResultSegmentsUseTheSameConnection"
  fi
  if ! maven -f "$module" "${opts[@]}" dependency:tree -Dscope=runtime -DoutputType=json \
      "-DoutputFile=/evidence/$provider-tree.json" >"$evidence/$provider-resolve.log" 2>&1; then status=1; continue; fi
  if ! maven -f "$module" "${opts[@]}" "-Dtest=$selection" package >"$evidence/$provider.log" 2>&1; then status=1; fi
  report="$snapshot/backend/reactive/$provider-persistence/target/surefire-reports"
  [[ ! -d "$report" ]] || cp -R "$report" "$evidence/$provider-reports"
  # The JUnit classes support assumption skips when invoked without their connection settings.
  python3 - "$evidence/$provider-reports" "$test_class" <<'PY' || status=1
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
reports = list(Path(sys.argv[1]).glob("TEST-*." + sys.argv[2] + ".xml"))
if len(reports) != 1:
    raise SystemExit("missing live-provider test report")
suite = ET.parse(reports[0]).getroot()
if int(suite.get("tests")) < 1 or any(int(suite.get(k, 0)) for k in ("skipped", "errors", "failures")):
    raise SystemExit("incomplete live-provider tests")
PY
done
printf 'Provider qualification evidence: %s\n' "$evidence"
exit "$status"
