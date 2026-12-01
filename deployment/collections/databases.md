# Run Collections on different SQL engines

Compare the same application operations within each database engine. A reader can browse pages, open a collection with its bookmarked posts, traverse nested collections, save a batch, and rename a collection with a revision check. The HTTP oracle verifies the actual content, order, owner, atomicity and concurrent outcomes. The load client uses the same IDs and expected results for every stack and engine.

## Start a local target

From the repository root, this command starts the API and a dedicated database, installs the synthetic data, checks the initial row counts with the native SQL client, and reads a known collection over HTTP. Choose `postgresql`, `mysql` or `mariadb`. The database images are pinned by digest. Choose `quarkus-orm` for Hibernate Reactive, `jpa` for Spring JPA with platform workers, `loom` for the same JPA repository on virtual threads, or `spring` for Spring Data R2DBC/WebFlux.

```sh
python3 testing/collections/db_local.py up --engine mariadb --stack loom --project maria-demo
python3 testing/collections/smoke.py --url http://127.0.0.1:9192 --owners 4
python3 testing/collections/db_local.py down --engine mariadb --project maria-demo
```

The API and database bind to loopback. `--port` and `--db-port` change the default 9192 and 25433. The project keeps its volume, credential files and fixture identity between starts. Use a fresh project for a different engine or dataset. The three presets use 4, 800 and 8,000 owners. Each owner has 256 posts, 142 collection nodes and 285 bookmarked posts. `--writers` separately controls the number of unshared write destinations.

For a local replicated database, add `--topology passive` or `--topology read` when creating a fresh project. The first sends all API traffic to the primary. The second builds separate application pools and gives eligible GETs a readable standby. The replica binds to loopback port 25434 by default. PostgreSQL takes a physical base backup and starts WAL recovery. MySQL and MariaDB start an empty second server with a distinct ID, attach one row-binlog channel before installing any application rows and wait for the primary's recorded log position. These launchers retain both volumes across stops. You can alternate `passive` and `read` on the same pair.

```sh
python3 testing/collections/db_local.py up --engine mysql --stack spring --project mysql-pair --topology read
```

## Use existing servers on a laptop or on private cloud hosts

Use a dedicated empty database or Oracle schema per fixture. For SQL Server and Oracle, supply a server and edition available to the operator. Generate the same data model and install it on the writer using a native client. The installer checks the hashes, creates a fixture identity and requires the expected row counts. Schema creation uses the engine's DDL transaction semantics. After an interrupted first install, inspect the dedicated schema or retry with a fresh empty one.

```sh
python3 testing/collections/portable.py --engine sqlserver --preset sample --out "$FIXTURE"
python3 testing/collections/db_client.py --fixture "$FIXTURE" --fixture-id "$FIXTURE_ID" install
```

Choose and keep a fresh UUID for `FIXTURE_ID`. These client settings select the database for installation, resets, independent write checks and replication observations.

| Engine flag | Operator SQL client | Connection configuration |
| --- | --- | --- |
| `postgresql` | `psql` | `PGSERVICE` or `PGDATABASE`, with normal libpq authentication |
| `mysql` | `mysql` | `COLLECTION_CLIENT_CNF` points to a private MySQL client option file, `COLLECTION_DATABASE` names the schema |
| `mariadb` | `mariadb` | Same variables, pointing to the actual MariaDB server and client option file |
| `sqlserver` | `sqlcmd` | `SQLCMDSERVER`, `SQLCMDDBNAME` and integrated authentication or the client's credential variables |
| `oracle` | `sqlplus` | `COLLECTION_ORACLE_WALLET_ALIAS` selects an external-password-store TNS alias |

Set the application writer connection using `COLLECTION_DB_URL`, `DB_USER` and `DB_PASSWORD`. Reader-routed cases additionally require `COLLECTION_READER_URL`, `COLLECTION_READER_USER` and `COLLECTION_READER_PASSWORD` for the same logical dataset on its actual standby. Use private addresses and configure the drivers' TLS trust for the deployment. Supply passwords at runtime from the host secret store. For direct role checks, grant the diagnostic user the vendor-specific monitoring privileges it needs.

| Engine | Quarkus reactive URL | Spring JDBC URL | Spring R2DBC URL |
| --- | --- | --- | --- |
| PostgreSQL | `postgresql://db:5432/collections` | `jdbc:postgresql://db:5432/collections` | `r2dbc:postgresql://db:5432/collections` |
| MySQL | `mysql://db:3306/collections` | `jdbc:mysql://db:3306/collections` | `r2dbc:mysql://db:3306/collections` |
| MariaDB | `mysql://db:3306/collections` | `jdbc:mariadb://db:3306/collections` | `r2dbc:mariadb://db:3306/collections` |
| SQL Server | `sqlserver://db:1433/collections` | `jdbc:sqlserver://db:1433;databaseName=collections` | `r2dbc:mssql://db:1433/collections` |
| Oracle | `oracle:thin:@//db:1521/SERVICE` | `jdbc:oracle:thin:@//db:1521/SERVICE` | `r2dbc:oracle://db:1521/SERVICE` |

The JDBC target compiles the application's Collections controller and Hibernate repository and projects only the post fields a bookmark consumes. The worker-thread diagnostic reads the actual thread and JDBC isolation. Spring Data uses its entity template for point reads and pagination and a transaction-bound database client for graph assembly and writes. The native Quarkus target uses Hibernate Reactive and separate persistence units for writer and reader. MariaDB uses the Vert.x MySQL client with the MariaDB Hibernate dialect. The wider PostgreSQL fixture also includes direct jOOQ, Micronaut Data and other provider modes. Their PostgreSQL results apply to the tested PostgreSQL implementation.

## Vary application instances and database replication independently

Generate configurations for one engine and stack. Reuse the same workload definition for every matched comparison. The following example reserves four application CPU cores, 2 GiB of memory, 1 GiB of JVM heap and 16 total database connections.

```sh
python3 testing/collections/db_topology.py --engine sqlserver --stack quarkus-orm \
  --listen 10.1.0.20:9190 --backend 10.1.0.31:9192 10.1.0.32:9192 \
  --total-cpus 4 --total-memory-mib 2048 --total-heap-mib 1024 --total-pool 16 --out "$CASES"
```

| Generated cases | Database setup supplied by the operator | Read policy |
| --- | --- | --- |
| `single-1`, `single-2` | One writable primary | All application operations use the primary |
| `passive-1`, `passive-2` | Primary plus an actively replicating standby | All application traffic uses the primary, exposing the cost of data replication |
| `read-1`, `read-2` | Primary plus a readable standby applying changes | The load driver sends a declared share of eligible reads to the standby |

Use `--applications 1` or `--applications 2` to select the service process count. `--database-topology single-primary|primary-standby` selects the physical database layout. `--read-policy primary-only|controlled` selects the read behavior. A single-app selection needs only one `--backend` address. Omitting these filters produces all six listed configurations. Establish each engine's standalone primary first, then attach the standby and run the primary-only and controlled-read configurations.

Each directory contains a case manifest, an nginx configuration and one launcher per application process. Assign the aggregate application CPU, heap, memory and connection budgets shown in the manifest. For read-routed cases the planner divides the connection budget evenly between read and write pools. Record primary and standby hardware, durability, replication mode, isolation, cache state, collation and network delay. A second database host changes the available database resources.

From the same source revision on each private application host, run the launcher for that member. From the router host, export the absolute path to the matching case and start nginx. Stop each member with `sh "$CASE_DIR/r1.sh" down` when switching cases. The router uses host networking on Linux and logs the actual upstream chosen for each HTTP request.

```sh
export CASE_DIR="$CASES/read-2"
sh "$CASE_DIR/r1.sh" up
# On the second host:
sh "$CASE_DIR/r2.sh" up
# On the routing host:
export ROUTER_UID="$(id -u)" ROUTER_GID="$(id -g)"
docker compose -p twcoll-router -f deployment/collections/replica-router.yml up -d
```

The read-routed service defaults eligible GETs to the standby. The optional `X-Tweebyte-Read-Preference: primary` header requests a primary read, including a strict read after a write. Mutations always use the writer. An explicit standby read against a writer-only configuration returns HTTP 503. Requests that first read a revision and then edit the object pin that read to the writer. A bounded standby read can initially observe an older revision or a missing newly created row. Record its first observed visibility from the client's acknowledgement, including stale reads. Client-observed visibility includes network and scheduling time.

```sh
python3 testing/collections/storage_check.py --case "$CASE_DIR" --max-staleness-ms 500 \
  --output "$RUN_DIR/visibility.json"
python3 testing/collections/db_client.py --fixture "$FIXTURE" --fixture-id "$FIXTURE_ID" \
  verify-row --receipt "$RUN_DIR/visibility.json"
```

Point the native client separately at primary and standby and take database witnesses before and after each window. For a readable standby, also run `verify-row` through the standby's native client after it catches up. For a passive replica record receipt and application of the log even if the edition keeps the database closed to application reads. Preserve the selected cluster identity, replication channel and commit mode with the samples. An empty transport result, an idle unconnected standby or a second seeded independent database gives insufficient replication evidence.

```sh
python3 testing/collections/db_witness.py --engine postgresql --side primary --output "$RUN_DIR/primary-before.json"
# Change native client settings to the standby for this command.
python3 testing/collections/db_witness.py --engine postgresql --side standby --output "$RUN_DIR/standby-before.json"
```

| Engine | Evidence to check on the actual pair |
| --- | --- |
| PostgreSQL | Matching system identifiers, recovery role, a streaming sender and receiver, durable and replayed WAL positions. [PostgreSQL standby guide](https://www.postgresql.org/docs/16/warm-standby.html) |
| MySQL | Distinct server identities, source UUID, active I/O and SQL threads, received and executed GTIDs or binlog positions. [MySQL replica status](https://dev.mysql.com/doc/refman/8.4/en/show-replica-status.html) |
| MariaDB | Distinct server IDs, active I/O and SQL threads, GTID and executed binlog positions for the selected channel. [MariaDB replica status](https://mariadb.com/docs/server/reference/sql-statements/administrative-sql-statements/show/show-replica-status) |
| SQL Server | Actual Availability Group role, commit mode, synchronization state, hardened/redone log positions, and an endpoint configured for readable-secondary access. [Microsoft readable secondaries](https://learn.microsoft.com/en-us/sql/database-engine/availability-groups/windows/active-secondaries-readable-secondary-replicas-always-on-availability-groups?view=sql-server-ver16) |
| Oracle | Data Guard roles and open modes, transport and apply progress, and an authorized edition/configuration for simultaneous reads and redo apply. [Oracle physical standby operations](https://docs.oracle.com/en/database/oracle/oracle-database/19/sbydb/managing-oracle-data-guard-physical-standby-databases.html) |

Promotion and failover require a separate experiment. Specify the failure, client reconnection, committed-write survival, unavailable interval and recovery criterion before inducing it. These steady-state fixtures never promote an instance.

## Run matched performance windows

The workload launchers disable k6 usage reporting. Their measurements and summaries stay on the load host.

Use a load host with the pinned k6 version, the matching SQL client for the writer and read access to the nginx request log. The source branch supplies k6 0.54.0 in the split-host Compose template. `db_trial.py` resets only the identified fixture's synthetic write destinations before each warmup and measurement. It checks every k6 window against the writer database, reconciles HTTP counts to each serving instance, and keeps raw k6 metrics and per-run receipts. Supply one Docker context per running app to collect CPU, heap, pool and memory evidence. A bounded `--functional-only` check omits application CPU admission.

```sh
python3 testing/collections/db_trial.py --case "$CASE_DIR" --fixture "$FIXTURE" --fixture-id "$FIXTURE_ID" \
  --router-log "$CASE_DIR/requests.ndjson" --workload mixed --mode open --level 4 \
  --warmup 5 --seconds 10 --repeats 3 --read-percent 80 --standby-read-percent 50 \
  --standby-client "$STANDBY_CLIENT" --max-staleness-ms 2000 \
  --app-context r1=app-one r2=app-two --out "$RUN_DIR/trial"
```

The primary uses the current native-client environment. For either replicated configuration set `STANDBY_CLIENT` to a private JSON file containing the standby's native-client selectors. For example, a PostgreSQL file can contain `{"PGSERVICE":"collections-standby"}`. MySQL and MariaDB accept `COLLECTION_CLIENT_CNF` and `COLLECTION_DATABASE`. Give the primary monitoring login a direct global `PROCESS` grant so it can count all binlog senders. SQL Server accepts `SQLCMDSERVER` and `SQLCMDDBNAME`. A passive secondary that only allows login to `master` can set `COLLECTION_WITNESS_DATABASE` to the availability-group database. Oracle accepts `COLLECTION_ORACLE_WALLET_ALIAS` and `TNS_ADMIN`. Use the vendor client credential store for each endpoint. Omit `--standby-client` for a standalone primary. Use zero standby-read percent for the single and passive cases.

Before timing, the runner streams the reserved synthetic rows from each table in stable key order, normalizes UUIDs, text, nulls and numbers, and compares SHA-256 digests with the generated model. Independent SQL reads match a new HTTP write on the primary and on readable standbys. The trial records the server role, edition and version, loaded driver build, actual app stack and workload hash. A native check before and after each window confirms the chosen database layout and records engine activity, replication positions and lag. The router and k6 cross-check serving app, read preference and optimistic conflict counts. Each window retains its reset, k6 export, native SQL postcondition, process CPU observations and HTTP/SQL evidence. `finished.json` includes the successful throughput, latency percentiles, errors, conflicts and per-run receipts. A failing run keeps `failed.json` and the observations already collected.

Use the same offered rate, client mix, dataset hashes, write destinations, batch size, warmup and repetitions within a comparison. Keep database and load-host hardware telemetry alongside the trial directory and randomize the stack order within each engine. Short functional windows establish operational readiness. Performance comparisons require separately provisioned resources and repeated measurements.

A distribution comment can identify the vendor without naming the edition. For a resource-observed run with an ambiguous banner, pass `--distribution-proof "$PROOF"`. The JSON contains `engine`, `edition`, the live numeric `version`, `kind` (`package`, `source`, `image-manifest` or `provider-inventory`), `artifact` and its lowercase `sha256`. Select the binary package, signed source archive, OCI manifest or provider inventory actually used for these servers. The runner hashes the file, checks the version on each application route and retains its digest and stated edition. File paths and inventory contents stay with the operator. Supply separate runs for mixed distributions. Functional checks without an identifiable edition record the raw server banner as unresolved.

The trial requires a dedicated seeded database. Before warmup it verifies total table counts, removes its temporary visibility-check collection by its exact owner, key, revision and value, and verifies its removal on each readable standby. A standalone `storage_check.py` leaves its last row available for independent checks. When finished with that disposable probe, run `db_client.py --fixture "$FIXTURE" --fixture-id "$FIXTURE_ID" remove-probe --receipt "$RUN_DIR/visibility.json"` on the writer.

## Exercise a portable store from the authenticated UI

The browser gateway can direct Collections requests to the portable service while account, feed and interaction services keep their existing databases. Use a separate fixture for this UI demo. Start the portable API on a private address reachable from the gateway and keep access to that API restricted to trusted hosts. The gateway authenticates the browser and checks ownership. For Docker Desktop, use `host.docker.internal` with a host binding reachable by the gateway.

```sh
python3 deployment/collections/ui.py up --collections-url "$PRIVATE_COLLECTIONS_ORIGIN"
# Register a demo user in the browser. Seed the same preset used by the portable fixture.
python3 deployment/collections/ui.py seed --owner "$PROFILE_UUID" --preset sample \
  --collections-url "$PRIVATE_COLLECTIONS_ORIGIN" --collections-fixture "$FIXTURE" --fixture-id "$FIXTURE_ID"
```

The UI seed generates the same synthetic demo post IDs in the feed and the portable bookmark projection. Open a collection, rename it and save one of the seeded feed posts. Arbitrary live feed writes have no cross-database replication in this demo. Stop the browser stack with `ui.py down` and the same origin. The production social services still use PostgreSQL.
