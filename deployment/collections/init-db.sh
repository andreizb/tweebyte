#!/bin/sh
# Called only by the PostgreSQL image when creating this project's empty volume.
set -eu
psql -X -v ON_ERROR_STOP=1 -v owner="$COLLECTION_OWNER_TOKEN" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
CREATE SCHEMA collection_fixture;
CREATE TABLE collection_fixture.custody (token text PRIMARY KEY);
INSERT INTO collection_fixture.custody VALUES (:'owner');
CREATE TABLE collection_fixture.migrations (version text PRIMARY KEY, digest text NOT NULL);
CREATE TABLE collection_fixture.dataset (preset text NOT NULL, owners integer NOT NULL, writers integer NOT NULL);
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
SQL
