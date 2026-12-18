# Deploy Tweebyte Collections

For portable Hibernate and Spring Data targets, deterministic schemas, local launchers, application replicas and database replication, see the [database and replica runbook](databases.md). For multiple app processes using the broader PostgreSQL stack selection, see [application replicas](replicas.md).

Collections lets a signed-in Tweebyte user save several posts together, group collections inside one another and rename a collection. The ordinary browser application uses the existing gateway, identity provider and service-owned databases. A separate, disposable PostgreSQL target runs the collection routes with selectable persistence implementations.

## Run the application

From a clone of the reviewed commit, use Git, Python 3.10+ and Docker Engine with Compose v2.24.4 or newer. The image builds supply Java, Maven and Node. Allow public registry and dependency access during the first build.

```sh
python3 deployment/collections/ui.py up --stack reactive
```

Open `http://127.0.0.1:8180`, register or sign in, publish a post, then open its detail and choose **Save to a collection**. Create a collection, select the post and save it. Select several of your recent posts to save them together. Open any collection to add a nested one or rename it. Two sessions editing the same revision exercise the stale-edit message. The user ID in each mutating API route must match the gateway identity. The tweet service checks ownership when it changes stored rows.

The launcher creates credentials and a local CA under the ignored `testing-results/collections-ui` directory, uses a dedicated Compose project and publishes the frontend on loopback. Use `--port` to change the browser port. The UI supports `async`, `loom`, `reactive`, `jooq`, `micronaut`, `hibernate-stage`, `hibernate-mutiny`, `quarkus` and `quarkus-orm`. The last option sends Collections through the authenticated gateway to the native Quarkus Hibernate Reactive service on gateway loopback. Other tweet routes keep using the reactive tweet service. Both services use the same migrated tweet database. Stop the stack with `python3 deployment/collections/ui.py down`. Accounts and posts persist in its named volumes.

The **Post previews** toggle switches between names-only pages and pages with saved-post links. Choosing **Rename** beside a collection fetches its latest revision. Opening its title loads the nested collections and their saved posts.

To populate a disposable UI account, register through the application and copy the UUID from the link to your profile. The sample populates four readers including that account, 1,024 posts, twelve accepted follows, 28 collections and 84 bookmarks. Refresh the feed or open Collections. Each service commits its own deterministic rows. Repeating the command after an interruption finishes the same dataset. The other generated profiles have no sign-in credentials.

```sh
python3 deployment/collections/ui.py seed --owner "$PROFILE_UUID" --preset sample
```

## Run the isolated API

```sh
python3 testing/collections/target.py --project demo up --stack spring --preset sample
python3 testing/collections/target.py --project demo smoke
python3 testing/collections/target.py --project demo trial --workload catalog --mode open --level 2 --warmup 3 --seconds 5 --repeats 2
python3 testing/collections/target.py --project demo down
```

`up` builds the selected image, applies checksum-verified migrations, seeds a new fixture and prints its loopback URL. `url` prints it again. All target traffic to PostgreSQL passes through Toxiproxy, including zero additional delay. `--latency` specifies milliseconds **per direction**. `--pool`, `--java` and `--fetch-batch` set the connection limit, JVM flags and Hibernate association batch size. The fixture uses the existing tweet table and the same collection migrations as the application. The measured requests do not call the identity provider or require an account.

| Target | Storage and execution |
|---|---|
| `jpa`, `loom` | Spring MVC and Hibernate ORM with the service's platform- or virtual-thread executor. Each pages root IDs before its fetch join. Lazy cards are resolved inside the transaction. |
| `spring` | WebFlux, Spring Data R2DBC repository reads and PostgreSQL projections for ordered graph assembly and writes. |
| `jooq` | The Collections repository uses the jOOQ DSL directly on the PostgreSQL R2DBC pool and executes each transaction with its scoped DSL configuration. Other Tweebyte service endpoints retain the existing Spring-to-jOOQ bridge. |
| `quarkus-orm` | Quarkus HTTP and native Hibernate Reactive Mutiny entity sessions. This independent API image serves the collection routes and uses explicit association fetches. |
| `micronaut` | WebFlux HTTP, Micronaut Data generated collection lookups and root pages, and the same Micronaut-managed session for graph SQL and transactional writes. |
| `hibernate-stage`, `hibernate-mutiny` | Native SQL through the corresponding Hibernate Reactive session API behind the existing Spring HTTP application. |
| `quarkus` | Reactive service with its Quarkus-managed PostgreSQL client. |

### Data and correctness

| Preset | Synthetic owner IDs | Tweets | Browsable shelves | Initial bookmark links |
|---|---:|---:|---:|---:|
| `sample` | 4 | 1,024 | 568 | 1,140 |
| `community` | 800 | 204,800 | 113,600 | 228,000 |
| `archive` | 8,000 | 2,048,000 | 1,136,000 | 2,280,000 |

Each owner has 72 root shelves. Five roots have three levels of descendants. Ordered bookmarks reference actual tweet rows, and some shelves are empty. The fixture adds `--writers` empty destinations and one shared record for competing edits. Owner IDs in this isolated database are synthetic. Real accounts and social interactions belong to the full application.

`smoke` computes expected keys, titles, parent relationships, bookmark order, contents and revisions from an independent arithmetic model. It checks empty and missing reads, input bounds, nested creation, wrong-owner writes, duplicate and missing posts, batch atomicity and two competing editors. It creates a new synthetic owner for its writes. Changing presets on an existing fixture requires an explicit reset.

```sh
python3 testing/collections/target.py --project demo reset --preset community --writers 4096
```

Reset targets the named fixture, checks the ownership token set at volume initialization, stops its active API, and replaces only that fixture's tables in a single transaction. `down` retains data. Keep the local state directory with its matching volumes. A fresh project name creates an independent target.

### Workloads and receipts

| Workload | User operation | Verification |
|---|---|---|
| `lookup` | Choose Rename beside a collection to load its current title and revision | Exact header, key, owner and revision |
| `page` | Turn off post previews and page through collection names | Ordered values and page boundaries |
| `catalog` | Browse collections with saved-post previews | Complete parent page, ordered post IDs and text, empty collections |
| `tree` | Open nested collections | Bounded traversal order, parent links and bookmarks at each level |
| `bookmark` | Save a selected batch to one collection | Atomic ordered rows, revision and total acknowledged commits checked in PostgreSQL |
| `edit` | Rename a collection while others edit it | Expected revision, bounded retries, conflict count and final committed version |
| `mixed` | Open existing collections while other sessions rename a shared collection | `--read-percent` controls the mix. Completed reads and writes must sum to total operations, and every acknowledged change advances the stored revision. |

Use `--mode open` for a fixed arrival rate or `--mode closed` for fixed virtual users. `--level` sets that rate or concurrency. Other inputs include page size, traversal depth and width, write batch size, preallocated/max VUs, warmup, duration and repetitions. Size the write destinations for each whole window. Warmed write data is reset before measurement. Errors, incorrect responses, dropped arrivals, missing CPU counters and failed storage checks invalidate a trial.

Each new run directory under `testing-results/collections/<project>/runs` retains the inputs, source revision, actual runtime image IDs, workload and seed digests, warmup and measurement k6 summaries, and completion status. Receipts include successful-operation p95/p99/p99.9, failed-operation latency when present, throughput, dropped arrivals, retry conflicts, API-container CPU per completed operation and database-wide statement observations. Process startup and fixture generation are outside the timed interval. Database totals include all activity within the observation window.

On a cgroup v2 host, use `up --cpuset 0-1` to pin the API to specific CPUs. Every k6 window records its own cgroup usage, effective CPU set, quota and elapsed time. The trial rejects generator utilization above `--max-generator-cpu` (default 0.90 of available CPU capacity). Keep the measured images running from the revision recorded by `up`. Rebuild the fixture after changing revisions.

To interleave selected targets with a repeatable order, use the paired runner. It retains every trial, computes medians of per-run tails and emits bootstrap intervals when three or more repetitions exist.

```sh
python3 testing/collections/paired.py --project compare --seed 813 --rounds 3 \
  --stacks jpa loom spring jooq quarkus-orm --workloads lookup catalog
```

### Test another implementation of the HTTP contract

Point a compatible service at its own seeded collection fixture and supply its base URL. The same checks work for each target. Use the same preset, write destinations and request settings on both sides. The smoke creates disposable data and belongs on an isolated fixture.

```sh
python3 testing/collections/smoke.py --url "$TARGET_URL" --owners 4
```

The load template below also takes the base URL directly. Its PostgreSQL write checks must run on the database belonging to that URL.

### Caching

`--cache pass|local|redis` sends every request through the same private HTTP process. These choices give pass-through, a bounded Caffeine response cache and asynchronous Redis responses. The default `direct` omits that extra hop. Use `pass` for the comparable control. A successful mutation advances the namespace before returning. Cached reads also expire using the configured lifetime. A single gateway instance owns this namespace. Run each cache condition independently.

The `--entity-cache` option on `jpa` or `loom` enables Hibernate's JCache/Caffeine region for collection headers. The query cache stays off. The target's cache check reads observed cache hit counters, verifies a completed HTTP edit and polls for an independent database edit. `--ttl` sets the lifetime in milliseconds.

```sh
python3 testing/collections/target.py --project cachetest up --stack jpa --entity-cache --cache local --ttl 250
python3 testing/collections/target.py --project cachetest cache-check
```

### One and two application instances

The optional replica fixture splits a fixed CPU, memory, JVM heap and connection budget across one or two application instances behind the same private router. It checks cross-instance write visibility, concurrent edits and per-instance delivery against a single PostgreSQL primary. [Replica deployment and verification](replicas.md).

### Portable deployment on private hosts

`cloud-init.yaml` starts a single-VM target on an existing Docker-equipped Linux image. Supply a reviewed 40-character Git revision in the template, choose the application or fixture entry point, and use an SSH tunnel to its loopback port. The template creates no provider-specific billable resources. Use private network access rules on split hosts.

For separate database and application hosts, check out the same commit on each host. Provide the same independently generated, owner-readable database password file through the operator's secret distribution system. Its contents must be 24–128 letters, digits, underscores or hyphens. Put the database proxy on its private interface and expose only that port to the application host. The default application port is 9192, or 9193 for its optional response-cache gateway.

```sh
# Database host
python3 testing/collections/node.py data up --project demo --data-ip "$DB_LAN_IP" \
  --password-file "$DB_PASSWORD_FILE" --preset community
# Application host
python3 testing/collections/node.py service up --project demo --stack quarkus-orm \
  --data-ip "$DB_LAN_IP" --service-ip "$APP_LAN_IP" --password-file "$DB_PASSWORD_FILE"
# Load host, after assigning these environment variables and a fresh writable RUN_DIR
docker compose --project-directory . -f deployment/collections/cloud-load.yml run --rm load
```

The load template takes `TARGET_URL`, `WORKLOAD`, `MODE`, `WINDOW`, `LEVEL`, `OWNERS`, `WRITERS`, `LOAD_UID`, `LOAD_GID` and `RUN_DIR`. Use a fresh output directory per window. On the data host run `node.py data reset-writes` before each write window. Afterward run `node.py data verify-writes --workload bookmark --commits N --batch 4` (or `--workload edit`) with the committed write count from k6 and the same project, address and password-file flags. Collect API CPU and database observations on their owning hosts. Run `node.py data down` or `node.py service down` with those flags to stop a role. Use the normal authenticated application for browser traffic. Dedicated fixture ports are for trusted hosts.
