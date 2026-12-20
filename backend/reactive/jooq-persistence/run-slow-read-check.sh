#!/usr/bin/env bash
set -euo pipefail

# Controlled native jOOQ proof; this does not replace the historical benchmark grid.
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
export MAVEN_ARGS="${MAVEN_ARGS:-} -Dtest=JooqPostgresTest#controlledSlowReadAndPerReadMeasurement+slowDemandAndCancelReturnTheConnectionAndPerReadReleasesBetweenQueries -Dtweebyte.slowProbe=true"
"$root/backend/reactive/jooq-persistence/run-postgres-check.sh"
