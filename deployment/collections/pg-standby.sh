#!/bin/sh
# Bootstrap only the dedicated replica volume. An interrupted base backup cannot become PGDATA.
set -eu
parent=${PGDATA%/*}
if [ "$(id -u)" -eq 0 ]; then
    install -d -m 0700 -o postgres -g postgres "$parent"
    exec gosu postgres sh "$0"
fi
umask 077
export PGPASSFILE="$parent/.pgpass"
printf 'db:5432:replication:collections_stream:%s\n' "$COLLECTION_REPL_PASSWORD" > "$PGPASSFILE"
unset COLLECTION_REPL_PASSWORD
if [ ! -e "$PGDATA" ]; then
    scratch=$(mktemp -d "$parent/.basebackup.XXXXXX")
    trap 'rm -rf -- "$scratch"' EXIT
    pg_basebackup -d "host=db port=5432 user=collections_stream application_name=collections_standby passfile=$PGPASSFILE" \
      -D "$scratch" -R -X stream --no-password
    test -s "$scratch/PG_VERSION" && test -f "$scratch/standby.signal"
    mv "$scratch" "$PGDATA"
    trap - EXIT
fi
test -s "$PGDATA/PG_VERSION" && test -f "$PGDATA/standby.signal"
exec postgres -D "$PGDATA" -c hot_standby=on -c listen_addresses='*'
