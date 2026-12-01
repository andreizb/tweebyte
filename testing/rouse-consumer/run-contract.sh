#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
requested="${1:-reference-jdbc}"
adapter="$requested"
module_pom="$repo_root/testing/rouse-consumer/pom.xml"
test_selector="FixtureContractTest"
benchmark=false
if [[ "${2:-}" == "--benchmark" ]]; then benchmark=true; fi
if [[ -n "${2:-}" && "$benchmark" != true ]]; then
  echo "ERROR: second argument, when present, must be --benchmark." >&2
  exit 2
fi
case "$adapter" in
  --help|-h)
    cat <<'EOF'
Usage: ./testing/rouse-consumer/run-contract.sh [adapter-id] [--benchmark]

Starts an ephemeral PostgreSQL 16.4 fixture and runs the public consumer contract.
Adapters: reference-jdbc, native-hr-stage, native-hr-mutiny, native-jpa-criteria,
  native-hibernate-stage, native-hibernate-mutiny, native-jooq-r2dbc,
  quarkus, vertx-transport, vertx-runtime, loom,
  jakarta-persistence, jakarta-criteria, hibernate-orm,
  hibernate-reactive-stage, hibernate-reactive-mutiny,
  spring-boot-starter, spring-data-jpa, spring-data-r2dbc, micronaut-data,
  r2dbc-postgresql.

External adapter ids require ROUSE_PROVIDER_CLASSPATH to point at an existing,
locally installed provider/classes directory. Nothing is uploaded or copied by this runner.
EOF
    exit 0
    ;;
esac

profile=""
provider_classpath=""
case "$requested" in
  reference-jdbc)
    ;;
  native-jpa-criteria)
    module_pom="$repo_root/testing/rouse-consumer/native-hibernate/pom.xml"
    test_selector='HibernatePostgresTest#jakartaPersistenceCriteriaCommitAndRollback'
    ;;
  native-hibernate-stage)
    module_pom="$repo_root/testing/rouse-consumer/native-hibernate/pom.xml"
    test_selector='HibernatePostgresTest#hibernateReactiveStageCommitAndRollback'
    ;;
  native-hibernate-mutiny)
    module_pom="$repo_root/testing/rouse-consumer/native-hibernate/pom.xml"
    test_selector='HibernatePostgresTest#hibernateReactiveMutinyCommitAndRollback'
    ;;
  native-jooq-r2dbc)
    adapter=reference-jooq-r2dbc
    profile=-Pnative-jooq-r2dbc
    ;;
  native-hr-stage)
    adapter=reference-hr-stage
    profile=-Pnative-hibernate-compare
    ;;
  native-hr-mutiny)
    adapter=reference-hr-mutiny
    profile=-Pnative-hibernate-compare
    ;;
  native-vertx|vertx-standalone)
    echo "INACTIVE: standalone Vert.x qualification is deferred by the current task scope." >&2
    exit 2
    ;;
  quarkus|vertx-transport|vertx-runtime|loom|jakarta-persistence|jakarta-criteria|hibernate-orm|hibernate-reactive-stage|hibernate-reactive-mutiny|spring-boot-starter|spring-data-jpa|spring-data-r2dbc|micronaut-data|r2dbc-postgresql)
    if [[ -z "${ROUSE_PROVIDER_CLASSPATH:-}" ]]; then
      echo "ERROR: $adapter requires ROUSE_PROVIDER_CLASSPATH from a local existing install." >&2
      exit 2
    fi
    IFS=':' read -r -a provider_entries <<< "$ROUSE_PROVIDER_CLASSPATH"
    for provider_entry in "${provider_entries[@]}"; do
      if [[ "$provider_entry" != /* || "$provider_entry" == *,* || ! -e "$provider_entry" ]]; then
        echo "ERROR: provider classpath entries must be existing absolute paths without commas." >&2
        exit 2
      fi
      provider_classpath+="${provider_classpath:+,}$provider_entry"
    done
    profile="-P$adapter"
    ;;
  *)
    echo "ERROR: Unknown adapter. Run $0 --help to list available adapters." >&2
    exit 2
    ;;
esac

if [[ "$benchmark" == true ]]; then
  if [[ "$module_pom" != "$repo_root/testing/rouse-consumer/pom.xml" ]]; then
    echo "ERROR: --benchmark applies to FixtureAdapter providers; native-hibernate uses separate per-adapter tests." >&2
    exit 2
  fi
  test_selector=FixtureBenchmarkTest
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: Docker is required to start the isolated PostgreSQL fixture." >&2
  exit 2
fi

container="rouse-consumer-pg-$$"
cleanup() {
  docker rm -f "$container" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

docker run --detach --rm --name "$container" \
  --publish "127.0.0.1::5432" \
  --env POSTGRES_PASSWORD=rouse-fixture \
  --env POSTGRES_DB=rouse_fixture \
  postgres:16.4-alpine >/dev/null
port="$(docker port "$container" 5432/tcp | sed -E 's#.*:([0-9]+)$#\1#' | head -n 1)"
export ROUSE_PG_IMAGE_ID="$(docker inspect --format '{{.Image}}' "$container")"

ready=0
for _ in $(seq 1 60); do
  if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres -d rouse_fixture >/dev/null 2>&1; then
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

export ROUSE_PG_URL="jdbc:postgresql://127.0.0.1:${port}/rouse_fixture"
export ROUSE_PG_USER=postgres
export ROUSE_PG_PASSWORD=rouse-fixture
wrapper="$repo_root/testing/functional-equivalence/mvnw"
export MAVEN_USER_HOME="${MAVEN_USER_HOME:-${TMPDIR:-/tmp}/rouse-consumer-maven-home}"
mkdir -p "$MAVEN_USER_HOME/repository"
args=(-B -ntp -f "$module_pom")
if [[ "$module_pom" == "$repo_root/testing/rouse-consumer/pom.xml" ]]; then
  args+=(-Drouse.adapter="$adapter")
fi
if [[ -n "$test_selector" ]]; then args+=("-Dtest=$test_selector"); fi
args+=("-Dmaven.repo.local=$MAVEN_USER_HOME/repository")
if [[ -n "$profile" ]]; then args+=("$profile"); fi
if [[ -n "$provider_classpath" ]]; then
  args+=("-Dmaven.test.additionalClasspath=$provider_classpath")
fi
if [[ -n "${ROUSE_BENCHMARK_REPETITIONS:-}" ]]; then
  args+=("-Drouse.benchmark.repetitions=$ROUSE_BENCHMARK_REPETITIONS")
fi
if [[ -n "${ROUSE_BENCHMARK_WARMUPS:-}" ]]; then
  args+=("-Drouse.benchmark.warmups=$ROUSE_BENCHMARK_WARMUPS")
fi
"$wrapper" "${args[@]}" clean test
