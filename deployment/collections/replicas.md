# Compare one and two Collections API instances

To vary the database engine, enable physical replication or send a declared share of reads to a standby, use the [database and replica runbook](databases.md).

This optional fixture changes the number of application processes serving one PostgreSQL primary. It tests whether separate processes affect response time and throughput at a fixed total resource budget, and whether concurrent writes remain consistent across processes. Run the existing single-instance smoke first. Use a disposable fixture and private addresses reachable from the router and load generator.

## Prepare matched cases

On the data host start the normal `node.py data up` fixture once. Both cases use its proxy, dataset and database. On the controller, prepare configurations at the reviewed commit. Supply the actual private addresses and aggregate budgets. The example uses four CPU cores, 2 GiB of container memory, 1 GiB of JVM heap and 16 database pool connections in each case.

```sh
python3 testing/collections/replicas.py prepare \
  --out testing-results/replicas/demo --project demo --stack spring \
  --primary 10.1.0.10:25432 --listen 10.1.0.20:9190 \
  --backend 10.1.0.31:9192 10.1.0.32:9192 \
  --total-cpus 4 --total-memory-mib 2048 --total-heap-mib 1024 --total-pool 16
```

The `one` and `two` directories each contain a case manifest, an nginx configuration and one launcher per active instance. Use the same software revision on each host. Copy the case files to their respective hosts and keep the independently generated database password in an owner-readable file. Example for the two-instance case, from the repository root on each application host:

```sh
# First application host
DB_PASSWORD_FILE=/secure/demo-db sh "$CASE_DIR/r1.sh" up
# Second application host
DB_PASSWORD_FILE=/secure/demo-db sh "$CASE_DIR/r2.sh" up
```

The launchers assign half the aggregate CPU quota, memory limit, JVM heap and database pool to each process in `two`. In `one`, the first process receives the full budget. The main control uses direct API access behind the router with both service and ORM caching off. PostgreSQL, the proxy, router, load generator, supporting services and their host allocations should be recorded separately and kept stable. Reserve the same aggregate application resources across hosts. When changing cases, stop each running launcher with `down`, then use the next case's launchers.

On the Linux routing host use its absolute `CASE_DIR` and start the same digest-pinned nginx for either case. The directory must be writable by the indicated UID. An unprivileged listener above port 1023 is suitable.

```sh
export CASE_DIR ROUTER_UID="$(id -u)" ROUTER_GID="$(id -g)"
docker compose -p twcoll-router -f deployment/collections/replica-router.yml up -d
```

nginx uses round-robin routing, reuses upstream connections and disables upstream retries. It replaces the replica header with the identity of the address that actually served the request. Stop it with the same Compose command and `down` before pointing it at the next case.

## Qualify correctness and routing

Run the following on a host that can reach the router and both individual APIs. The probe creates a unique synthetic collection, warms reads on each member, writes through each in turn and rereads the acknowledged revision and content on all members. Two simultaneous edits of the same version must produce one success and one conflict. For a separate cache experiment, use `--consistency bounded --freshness-ms N` to record stale reads and enforce a declared deadline per member. The deadline runs from client receipt of the write acknowledgement. Specify the effective cache topology explicitly; direct, per-process caches and one shared Redis are different cases. The generated control starts with both cache layers off.

```sh
python3 testing/collections/replicas.py check --case "$CASE_DIR" --output "$RUN_DIR/coherence.json"
# On the data host, using the matching private fixture, run its independent SQL assertion.
python3 testing/collections/node.py data verify-replica --project demo \
  --data-ip 10.1.0.10 --password-file "$DB_PASSWORD_FILE" --receipt "$RUN_DIR/coherence.json"
```

Use the ordinary k6 load-host template with `TARGET_URL` set to the router. Keep the **total** arrival rate or virtual users, request mix, data, network delay, warmup, duration and repeat count equal. Set `REPLICA_IDS=r1` for one process or `REPLICA_IDS=r1,r2` for two. Use a unique `REPLICA_WINDOW` for each warmup or measurement. Run the normal database write reset before each write window and `node.py data verify-writes` with k6's acknowledged-write count afterward.

For a measured run, collect a service snapshot immediately before and after the k6 window on every active application host using `sh "$CASE_DIR/r1.sh" snapshot --output "$RUN_DIR/r1-before.json"` (supply `DB_PASSWORD_FILE`; repeat for r2 and for the after files). On the data host, `node.py data snapshot --output FILE` with its ordinary connection arguments records primary status, client connections and the configured maximum. Include host CPU, memory, connection and database saturation observations in any performance interpretation.

```sh
python3 testing/collections/replicas.py audit --case "$CASE_DIR" \
  --window "$REPLICA_WINDOW" --summary "$RUN_DIR/measure.json" \
  --before "$RUN_DIR/r1-before.json" "$RUN_DIR/r2-before.json" \
  --after "$RUN_DIR/r1-after.json" "$RUN_DIR/r2-after.json" \
  --output "$RUN_DIR/routing.json"
```

Run the audit with the router's `requests.ndjson`. It reconciles **every HTTP request**, including retry attempts and conflicts, against the k6 counts by serving replica. It records request shares and status codes, rejects unknown or idle instances and supports a predeclared `--max-share-spread`. Resource snapshots bind CPU, memory, heap and pool settings to unchanged containers and images and record the per-instance CPU delta. Omitting snapshots produces a routing-only receipt. Keep both receipts, raw k6 and router evidence and the independent database check for each repetition; only compare performance after validating all controls. The database server is shared across app instances, and this fixture does not test database failover.
