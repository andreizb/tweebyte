#!/bin/sh
# The two launchers mount a dedicated, operator-owned directory for these credentials.
set -eu
umask 077
tls_dir=${1:-/tls}
generator=${2:-/generator.sh}

for file in ca.key ca.crt gateway-service.p12 user-service.p12 tweet-service.p12 \
    interaction-service.p12 postgres.key postgres.crt redis.key redis.crt truststore.p12; do
    if [ ! -s "$tls_dir/$file" ]; then
        cp "$generator" "$tls_dir/gen-certs.sh"
        FORCE=1 sh "$tls_dir/gen-certs.sh"
        exit
    fi
done
