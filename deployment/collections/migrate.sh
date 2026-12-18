#!/bin/sh
set -eu
export PGDATABASE=tweet_service_db PGUSER=postgres
# The guard and migration records live only in an explicitly provisioned fixture.
# All migrations and their receipts commit together. A different checksum aborts.
{
  cat <<'SQL'
BEGIN;
SELECT pg_advisory_xact_lock(772178);
SELECT 1 / (EXISTS (SELECT FROM collection_fixture.custody WHERE token=:'owner'))::int;
SQL
  for file in /migrations/V*.sql; do
    version=$(basename "$file")
    digest=$(sha256sum "$file" | cut -d' ' -f1)
    printf "\\nSELECT 1 / (NOT EXISTS (SELECT FROM collection_fixture.migrations WHERE version='%s' AND digest<>'%s'))::int;\\n" "$version" "$digest"
    printf "SELECT NOT EXISTS (SELECT FROM collection_fixture.migrations WHERE version='%s') AS apply \\\\gset\\n" "$version"
    printf '%s\n' '\if :apply'
    cat "$file"
    printf "\\nINSERT INTO collection_fixture.migrations VALUES ('%s','%s');\\n" "$version" "$digest"
    printf '%s\n' '\endif'
  done
  printf '%s\n' 'COMMIT;'
} | psql -Xq -v ON_ERROR_STOP=1 -v owner="$COLLECTION_OWNER_TOKEN"
