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
primary_host=${TWEEBYTE_PRIMARY_HOST:-db}
stream_user=${TWEEBYTE_REPLICATION_USER:-collections_stream}
standby_name=${TWEEBYTE_STANDBY_NAME:-collections_standby}
printf '%s:5432:replication:%s:%s\n' "$primary_host" "$stream_user" "$COLLECTION_REPL_PASSWORD" > "$PGPASSFILE"
unset COLLECTION_REPL_PASSWORD
if [ ! -e "$PGDATA" ]; then
    scratch=$(mktemp -d "$parent/.basebackup.XXXXXX")
    trap 'rm -rf -- "$scratch"' EXIT
    PGHOST="$primary_host" PGPORT=5432 PGUSER="$stream_user" PGAPPNAME="$standby_name" pg_basebackup \
      --checkpoint="${TWEEBYTE_BACKUP_CHECKPOINT:-spread}" \
      -D "$scratch" -R -X stream --no-password
    test -s "$scratch/PG_VERSION" && test -f "$scratch/standby.signal"
    mv "$scratch" "$PGDATA"
    trap - EXIT
fi
test -s "$PGDATA/PG_VERSION" && test -f "$PGDATA/standby.signal"
if [ "${TWEEBYTE_VERIFY_READER_IDENTITY:-0}" = "1" ]; then
    set -- -c "cluster_name=$standby_name"
else
    set --
fi
exec postgres -D "$PGDATA" -c hot_standby=on -c listen_addresses='*' "$@"
