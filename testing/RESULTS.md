# Tweebyte Testing — Results and Methodology

This file is the source of truth for current functional-equivalence status, benchmark configuration, recorded measurements, and maintenance rules. It contains only the retained result set; older comparison tables and execution notes are intentionally omitted.

## Native whole-application functional qualification

The native target keeps the user, tweet and interaction databases separate. Its fixture generates the same social graph and workloads on PostgreSQL, Oracle, SQL Server, MySQL and MariaDB. The gateway, application services and background jobs run as packaged services.

Independent primary SQL checks passed on PostgreSQL 16.15, Oracle AI Database 26ai Free 23.26.3.0.0, SQL Server 2022 Developer CU27, MySQL Community 8.4.11 and MariaDB 11.4.13. On each engine the sample fixture reproduced the original ordered profile and feed pages after reset and reseed. Two updates to the same revision produced one commit and one conflict. A rolled-back edit left the committed revision unchanged. The SQL Server check used the x86-64 server image under ARM-host emulation.

Run the fixture check with `python3 testing/phase_b/check_fixture.py --engine postgresql --out testing-results/native-postgresql` from the repository root. Supply another engine and a fresh output directory for each repeat. The receipt contains the database image and server version, schema probes, ordered IDs, interaction counts, conflict result and reset outcome. The workload runbook gives the package, gateway, driver and per-execution verification commands. [Native target runbook](../deployment/phase-b/README.md)

### Published Spring JPA website qualification, 11 December 2026

Four service JARs from public commit `563cf4fe49d0c29ed8f53b74b4db3f42e610916b` were packaged once for Linux ARM64 and AMD64. The same service and frontend images ran on all five engines with one application instance per role, one primary and READ COMMITTED. The observed repository callers used platform threads. Each data service loaded Hibernate ORM 7.4.15.Final on Eclipse Temurin 25.0.5.1+2-LTS.

| Server | Loaded JDBC driver | Gateway journeys | Full Cucumber suite | Browser registration, post and reload |
|---|---|---|---|---|
| PostgreSQL 16.15 | `org.postgresql.jdbc.PgConnection` 42.7.14 | 16/16 | 401/401 | Passed, committed user and tweet verified |
| Oracle AI Database 26ai Free 23.26.3.0.0 | `oracle.jdbc.driver.T4CConnection` 23.26.4.0.0 | 16/16 | 401/401 | Passed, committed user and tweet verified |
| SQL Server 2022 Developer CU27 (16.0.4295.3, x86-64 emulation) | `com.microsoft.sqlserver.jdbc.SQLServerConnection` 13.6.2.jre11 | 16/16 | 401/401 | Passed, committed user and tweet verified |
| MySQL Community 8.4.11 | `com.mysql.cj.jdbc.ConnectionImpl` 26.10.0 | 16/16 | 401/401 | Passed, committed user and tweet verified |
| MariaDB 11.4.13 | `org.mariadb.jdbc.Connection` 3.5.11 | 16/16 | 401/401 | Passed, committed user and tweet verified |

The gateway checks included authenticated profile reads, ordered feed pagination, follow relationships, search, hashtags, counts, media and racing edits. The Collections checks exercised owner rejection, a conflicting write, forced rollback, post-commit reads and the bookmark graph. Each engine also served four synthetic AI requests covering streaming and buffering. These functional checks produced no timing measurements. The full suite used the same Cucumber revision `4edd413a03b2a00cbea40f5f15482086f195882c` across all five databases. All 2,005 scenarios passed with zero failures, errors or skips. This qualification used a single application instance and primary database.

| Service | Packaged JAR SHA-256 | Multi-platform OCI index digest |
|---|---|---|
| gateway | `b8d94df51faa6559600c42ae36e76172130641ff244557767104cb123864f2cd` | `sha256:64dc6c0691e00e4af48f9495c8dc4777c84d4519fff382ae153fcdda42ace638` |
| user | `15f13cfb33985306f005daeaf153b84b71987fa6374f115e72c4ca7d724c89d2` | `sha256:76039864ca42a5000b631098ea3b046647cf0630f3d4b99c5e207870f43d756c` |
| tweet | `786c7b4ad3bd55061c43b9cb70b7bfe199772970176154ad5b46d21a9b641cda` | `sha256:30ae73efa768df9a6df25e53650ad13445a5bde584e4686ff9dcae3b04a81f75` |
| interaction | `942522c874b77e5a6251d72acfa7ac614feec70287526e4aa40117d3d1b9b54b` | `sha256:9d94cce9f033d1c238baa9a57a2aec9c7b444dcffb1c4950d8ce9a7b1e063f3d` |

The OCI register SHA-256 is `8425427e3f735957800b4554e284a7177a98ddcfab51facb0cd26e1aa1820e22`. The loader checks both platforms’ manifests and the archive digest before use. The per-engine receipt records loaded JDBC and provider JAR digests, the database image, server edition, process identity, browser result and independent database assertions. [Reproduction commands](../deployment/phase-b/README.md)

### Ordered feed response qualification

A second functional pass used the same four Spring JPA service packages on all five engines. The new synthetic dataset put the enriched tweet on the first page under each engine’s native ordering. For each engine, independent primary SQL supplied the tweet order, interaction counts, hashtag IDs and text, and mention IDs, user IDs and text. The actual gateway returned the matching two pages. Eleven corruptions of copies of those responses were rejected per engine, including a relation moved to the wrong tweet and a mention with the wrong user.

The five profile and five feed input bundles have the same logical seed SHA-256, `146adada6c157233138a7f74aec4add87b30bf6fec03ee601baa328f477097c7`. All five engines produced the same offered schedule within each workload. The generator and checker are recorded at `d366c7e403c43d6465f4d573a547a45c756da64e`. These functional checks issued individual HTTP requests.

### Micronaut Data and PostgreSQL XA qualification, 11 December 2026

The native Micronaut user-directory JAR from `b2127593df2c9d16cc93deb1acd9339129a9551b` had SHA-256 `a55e03c7f2e4139bf0a70fa40c3a3d442f958874d5392b6af87c52d1b1be6f20`. Through the gateway it served generated-repository lookups on PostgreSQL, Oracle, SQL Server, MySQL and MariaDB. Each workload connection reported READ COMMITTED. On each engine the gateway returned the committed edit, independent SQL found one committed row and zero rolled-back rows, and the trace check rejected a control read that skipped the generated repository.

The stock JDBC XA harness from the same commit had SHA-256 `8102b05546566c13b9c4d32766dff1402cd9d3eb586e6b345db513f1dc4709d8`. Narayana 7.3.4.Final and PostgreSQL JDBC 42.7.14 passed five controls on two independent PostgreSQL servers. Both servers agreed after ordinary commit and rollback. A fresh JVM rolled back prepared branches after a crash before the commit decision, and completed both commits after a crash after the decision or after the first participant committed. Independent SQL found zero prepared transactions on both servers after each case. The receipt SHA-256 is `c4d86127b738f79e06d35d87fd50e74444de5b8cc50892b9b2983c03e57793ef`.

### Quarkus 4.0.2 Collections qualification

The service built from `edd286dff58837ec4abd4ef44792bebea072f013` passed lookup, pagination, catalog, tree, create, rename and append through the authenticated gateway on all five engines. All 35 route-and-engine checks passed. JVM method-entry recordings identified the REST and Hibernate Mutiny session threads. The native SQL checks verified committed bookmarks and revisions and zero residual rows after a forced failed batch. The five-engine Java archive SHA-256 is `c12a22a15932a28f2be4c5e2c6228ff34e987c0463fbe7f0fd2314e61e82800e`.

The stock Quarkus 4.0.2 platform is a separately qualified Collections host. Its loaded libraries and the two augmentation failures under the shared stack are recorded in the [native runbook](../deployment/phase-b/README.md).

## 1. Functional Equivalence

The current FE sign-off rests on three repo-local checks:

| Evidence | Current state |
|---|---|
| Unit tests | 2446 `@Test` methods: 1231 async / 1215 reactive. Unit-only line + branch coverage clears 0.90 on all 8 modules, and every service pair is within 5 % count parity. |
| Cucumber | The current suite contains 401 scenarios. The July 5, 2026 async and reactive runs each passed the 400 scenarios present at that revision. |
| Cucumber coverage | `coverage-gate.sh cucumber` clears 0.90 line + branch on all 8 modules using the FE black-box boundary denominator. |
| Runtime path isolation | FE uses the `functional-equivalence` compose profile; `prod` and `benchmark` paths do not load the JaCoCo overlay. |

### Collections application dry run

A disposable Codex Cloud environment ran the public HTTP contract against nine process-hosted targets at `474b66899721d6d74380e7dc1df022479bdebb49` with Java 25.0.5.1 and PostgreSQL 16.4. Every target passed the same independent value and transaction checks, including rollback of an invalid batch and exactly one successful writer in a two-client edit. Each target also completed three short k6 windows for catalog, bookmark and edit, with the acknowledged writes checked in PostgreSQL. Across those 27 windows there were no reported dropped iterations or operation failures. These runs establish correctness on the sample fixture. Their short durations do not support performance comparisons.

Six provider test suites passed all 58 tests. The pass-through, local Caffeine and Redis HTTP configurations passed the API checks. Dedicated probes observed hits in each enabled cache and verified read-after-write and eventual visibility of an external SQL update. The probes observed 6 local Caffeine hits, 7 Redis hits and 7 Hibernate entity-cache hits at a configured 100 ms lifetime.

The frontend at Git tree `4d7ad36642371aa2b2ebe8d2c84d44a754699ca9` passed the production Angular build and 364 tests in 52 files. Line coverage was 97.12% and branch coverage was 91%. The Docker daemon was unavailable in this environment. Container startup, volume recovery and multi-host network behavior require a Docker-capable host. See the [deployment and workload instructions](../deployment/collections/README.md).

### Collections database and replica dry run

The managed Linux dry run used synthetic fixtures and process-hosted services. PostgreSQL 16.4, MySQL Community 8.4.13 and MariaDB Community 11.8.9 each passed the same independently generated HTTP expectations for Hibernate Reactive, Spring Data R2DBC and Spring JPA on platform and virtual workers. The JDBC diagnostic observed the actual worker kind and READ COMMITTED isolation. The sample on each engine contained 1,024 tweets, 1,593 collection rows and 1,140 bookmark rows before the write checks. Rechecking the nine original PostgreSQL modes after the shared SQL change also passed. The affected reactive tweet module passed 403 tests.

| Source revision | Bounded evidence |
| --- | --- |
| `b4f6c5962803` | One and two native app instances, the same nginx router and one PostgreSQL primary. Every one of 80 HTTP requests in four k6 windows reconciled to its servicing instance. Concurrent edits produced one winner and one conflict. |
| `50da0163543d` | Hibernate Reactive passed all three community engines, including the MariaDB-specific lock syntax. SQL fixture install, reset, acknowledgement checks and database-local row checks passed on all three. Fourteen short k6 windows across primary and readable-standby configurations completed without dropped arrivals or failed operations. |
| `16410865770a`, `8deae053233f`, `70f12b1` | Portable JDBC platform/virtual and Spring R2DBC WebFlux workload and route checks. On real PostgreSQL and MariaDB replication pairs, suspending apply exposed stale reads, forced-primary reads saw committed changes, and resuming apply restored agreement with native SQL. |
| `16925474741b` | Real Chromium registration and fresh-session sign-in through Keycloak and the Spring gateway. Saving an existing feed post reached MariaDB-backed Spring Data Collections and native SQL verified its ID. Thirteen Collections responses succeeded. An anonymous write received 401 and a foreign-owner write received 403. The original UI seed and three portable engines matched on all 1,024 posts, 28 shelves and 84 bookmarks across two seed invocations. |
| `761de0f` | The published MySQL and MariaDB binlog bootstrap each ran twice through native processes and real SQL clients. The replica caught up to the recorded position and both database sides had the expected custody and cardinalities. All 36 community Compose configurations rendered, the PostgreSQL standby shell was syntax-checked, and 17 Python tests passed. |

The final MySQL and MariaDB runs exercised platform JPA, virtual JPA and WebFlux during paused replay. For each combination both 0% and 50% standby-read windows reconciled against nginx and native SQL. At `17cec39feb06`, Spring's actual Oracle dialect rendered an unquoted parameterized SELECT against the portable mapping and all five driver families were present in the R2DBC package.

The managed verifier packaged all five client profiles. It ran native processes and real database replication with independent HTTP and SQL checks. Docker and the container CPU controller were unavailable in that environment. [Portable deployment and workload procedures](../deployment/collections/databases.md).

### Matched database workload readiness

At `793a1a80c7637dfe03fc5a461c97858b140396c2`, Spring Data R2DBC ran the same HTTP workload against PostgreSQL 16.4, MySQL Community 8.4.13 and MariaDB Community 11.8.9. On each engine it used one app on a standalone primary, one app on a primary with an applying standby and primary-only reads, and one and two apps with 60% of eligible reads directed to the standby. The 12 cases produced 24 two-second windows. Across warmup and measurement, the client validated 281 reads and 120 commits. Nginx recorded 521 successful HTTP requests. Every window reconciled with SQL and reported zero failures, dropped iterations or conflicts. All three passive measurements sent zero reads to the standby.

Each database stored the same 1,024 posts, 1,593 collections and 1,140 bookmark links. All three sorted table digests matched across engines. Each engine detected a changed fixture value at unchanged cardinality, an endpoint supplied as both sides of a pair, and an active pair labeled as standalone. The trial verified its temporary visibility row and removed it before timed requests. Route diagnostics identified the live driver and database for all four application variants on each of the three primaries and pairs. The Java packages cover all five database families.

At `ec9a3b7171af09111f5eb1c447e39998b798f569`, one additional PostgreSQL case confirmed that both warmup and measurement disabled k6 usage reporting via the published launcher. The 24 Python regression tests passed on both revisions. The two-JVM Cloud checks doubled the aggregate JVM heap and database connection pool limits. Physical CPU and memory quotas were shared on that host. These short runs establish functional readiness. The public reports retain per-window routing, latency, CPU, operation counts and the hashes of the packages, data and raw receipt sets. [Cloud report](collections/evidence/driver-topology-2026-12-01.md) · [Machine-readable results](collections/evidence/driver-topology-2026-12-01.json).

### Oracle and SQL Server on a single primary

On December 1, 2026, all 16 Collections cases passed on Oracle AI Database 26ai Free (23.26.3.0.0) and SQL Server 2022 Developer (16.0.4295.3). The source was `0b214cf81c769fa694bf41684a98f387056ee404`. Its three storage probes recognize the Oracle AI Database banner as well as the earlier Oracle Database banner. Each of four application stacks ran against a real Docker database with both one and two JVMs. All application reads went to the primary. The runs requested READ COMMITTED. The JDBC probes confirmed isolation level 2 and the actual platform or virtual worker on every member.

Each database container had a 4 CPU, 4,608 MiB memory limit. The applications shared an aggregate limit of 2 CPUs, 2,048 MiB memory, 640 MiB maximum JVM heap and 8 writer connections. The two-JVM runs gave each container half of every aggregate limit. Before and after every window, container observations confirmed the application limits and image identity. Native SQL verified the same table counts and data hashes as the three community engines, and confirmed the committed writes observed through HTTP.

The open mixed workload used k6 2.4.0, four arrivals per second, 60% configured logical reads, four owners and 1,024 write destinations. Each case had one three-second warmup and one four-second measurement. Warmup produced 128 reads, 77 commits and 282 HTTP 200 responses. Measurement produced 152 reads, 112 commits and 376 HTTP 200 responses. All 32 windows had zero failed operations, dropped arrivals, optimistic conflicts or unexpected HTTP responses. The table shows successful reads / SQL-verified commits for each case.

| Database | Application | 1 JVM warmup | 1 JVM measurement | 2 JVMs warmup | 2 JVMs measurement |
| --- | --- | ---: | ---: | ---: | ---: |
| Oracle | Spring JPA, platform threads | 8 / 5 | 9 / 7 | 8 / 5 | 9 / 7 |
| Oracle | Spring JPA, virtual threads | 8 / 4 | 10 / 7 | 8 / 5 | 10 / 7 |
| Oracle | Spring Data R2DBC | 8 / 5 | 9 / 7 | 8 / 4 | 9 / 7 |
| Oracle | Quarkus Hibernate Reactive | 8 / 5 | 9 / 7 | 8 / 4 | 9 / 7 |
| SQL Server | Spring JPA, platform threads | 8 / 5 | 10 / 7 | 8 / 5 | 10 / 7 |
| SQL Server | Spring JPA, virtual threads | 8 / 5 | 9 / 7 | 8 / 5 | 10 / 7 |
| SQL Server | Spring Data R2DBC | 8 / 5 | 10 / 7 | 8 / 5 | 10 / 7 |
| SQL Server | Quarkus Hibernate Reactive | 8 / 5 | 10 / 7 | 8 / 5 | 9 / 7 |

Oracle ran on arm64. SQL Server used its amd64 image on the Apple Silicon host. The SQL Server container exited with code 139 during earlier attempts. The operator checked the database state through native SQL and used bounded retries. Each of the eight final SQL Server cases has its own passing receipt. The Oracle Hibernate Reactive URI used `oracle:thin:@host:1521/SERVICE`, while JDBC used `jdbc:oracle:thin:@//host:1521/SERVICE`. Standby topologies on these two engines, additional isolation levels and comparative performance require separate runs.

<details>
<summary>Per-window results and original receipt checksums</summary>

Nginx request counts were checked against k6 by HTTP status and application instance. SQL checked each reset and final write count. Rates and latency percentiles below are rounded to three decimal places. CPU values are microseconds consumed during that window. These brief windows establish functional behavior.

```csv
engine,stack,apps,window,reads,sql_verified_commits,http_requests,app_1_requests,app_2_requests,failed_operations,dropped_arrivals,optimistic_conflicts,unexpected_http,successful_ops_per_s,p50_ms,p95_ms,p99_ms,app_cpu_us,load_generator_cpu_us
oracle,jpa,1,warmup,8,5,18,18,,0,0,0,0,4.316,8.000,20.400,23.280,193693,80648
oracle,jpa,1,measure,9,7,23,23,,0,0,0,0,4.000,7.000,15.000,17.400,224348,82781
oracle,jpa,2,warmup,8,5,18,9,9,0,0,0,0,4.310,12.000,24.600,26.520,405002,119482
oracle,jpa,2,measure,9,7,23,12,11,0,0,0,0,4.000,12.000,25.500,31.500,353969,85477
oracle,loom,1,warmup,8,4,16,16,,0,0,0,0,3.998,7.000,19.950,24.790,174945,88356
oracle,loom,1,measure,10,7,24,24,,0,0,0,0,4.244,9.000,18.200,25.240,307742,88416
oracle,loom,2,warmup,8,5,18,9,9,0,0,0,0,4.284,11.000,52.200,75.240,313808,69876
oracle,loom,2,measure,10,7,24,12,12,0,0,0,0,4.242,11.000,26.000,29.200,311597,97265
oracle,spring,1,warmup,8,5,18,18,,0,0,0,0,4.298,13.000,37.600,53.920,277687,75738
oracle,spring,1,measure,9,7,23,23,,0,0,0,0,4.000,15.000,25.750,27.550,399695,97407
oracle,spring,2,warmup,8,4,16,8,8,0,0,0,0,3.997,8.500,18.450,18.890,269337,87086
oracle,spring,2,measure,9,7,23,12,11,0,0,0,0,4.000,10.000,17.500,23.500,290885,91441
oracle,quarkus-orm,1,warmup,8,5,18,18,,0,0,0,0,4.311,8.000,20.000,20.000,233313,66330
oracle,quarkus-orm,1,measure,9,7,23,23,,0,0,0,0,3.985,8.500,28.500,29.700,257500,84707
oracle,quarkus-orm,2,warmup,8,4,16,8,8,0,0,0,0,4.000,11.500,27.350,28.670,292204,80084
oracle,quarkus-orm,2,measure,9,7,23,12,11,0,0,0,0,4.000,8.500,31.250,31.850,414905,84431
sqlserver,jpa,1,warmup,8,5,18,18,,0,0,0,0,4.305,9.000,20.600,22.520,219001,83164
sqlserver,jpa,1,measure,10,7,24,24,,0,0,0,0,4.239,13.000,39.000,42.200,340586,96420
sqlserver,jpa,2,warmup,8,5,18,9,9,0,0,0,0,4.308,11.000,25.000,25.000,299975,78157
sqlserver,jpa,2,measure,10,7,24,12,12,0,0,0,0,4.241,9.000,23.200,23.840,314824,78862
sqlserver,loom,1,warmup,8,5,18,18,,0,0,0,0,4.299,16.000,42.000,44.400,298063,79981
sqlserver,loom,1,measure,9,7,23,23,,0,0,0,0,4.000,14.500,32.000,46.400,381178,77176
sqlserver,loom,2,warmup,8,5,18,9,9,0,0,0,0,4.292,23.000,36.400,36.880,370508,137487
sqlserver,loom,2,measure,10,7,24,12,12,0,0,0,0,4.239,14.000,41.800,63.560,464364,81202
sqlserver,spring,1,warmup,8,5,18,18,,0,0,0,0,4.292,15.000,28.400,28.880,339081,71071
sqlserver,spring,1,measure,10,7,24,24,,0,0,0,0,4.235,16.000,46.200,69.240,395920,93808
sqlserver,spring,2,warmup,8,5,18,9,9,0,0,0,0,4.298,13.000,30.400,33.280,413943,71377
sqlserver,spring,2,measure,10,7,24,12,12,0,0,0,0,4.240,19.000,34.000,37.200,487142,76579
sqlserver,quarkus-orm,1,warmup,8,5,18,18,,0,0,0,0,4.302,9.000,30.200,38.840,224393,65956
sqlserver,quarkus-orm,1,measure,10,7,24,24,,0,0,0,0,4.239,6.000,26.600,47.720,200777,73972
sqlserver,quarkus-orm,2,warmup,8,5,18,9,9,0,0,0,0,4.247,17.000,51.000,55.800,389226,150248
sqlserver,quarkus-orm,2,measure,9,7,23,12,11,0,0,0,0,3.998,17.000,29.750,31.550,405424,107212
```

The diagnostics reported these driver builds. The image ID is the local Docker content ID observed for the database container.

| Database | JDBC | Spring R2DBC driver | Vert.x SQL client | Database image ID |
| --- | --- | --- | --- | --- |
| Oracle | Oracle JDBC 23.26.4.0.0 | Oracle R2DBC 1.3.0 | OracleDriver 4.5.35 | `sha256:6d61d267a3b978c24c5ac1790e62e927416a0aec446bd86e4b3a1527562757bd` |
| SQL Server | Microsoft JDBC 13.6.2.0 | R2DBC MSSQL 1.0.7.RELEASE | MSSQLDriver 4.5.35 | `sha256:4402d880dd4c34bfa7d8705e56a86cd6c88da80a1f6bbbe741f999e76264a090` |

Each SHA-256 identifies the original `finished.json` for that engine, stack and application count. The supporting workload script has SHA-256 `e2f46758d12364c9a55602d8211443b2d2e25e0c9039bb24feb23c4e4142f1b6`.

```csv
engine,stack,apps,finished_json_sha256
oracle,jpa,1,02e34a33222cf196dcbf4da26846207c27e5c90122663c1e53bebd853a521903
oracle,jpa,2,900c1e491c1367410e9cc26262e4aeada71766684602141ac7a5377a0a40f504
oracle,loom,1,a022072de045691fc20464c3303d4def34b7c1bde73422f287067a2997050c22
oracle,loom,2,f6ce57dd7d21f95800897c39bc88103103960086c1ca9974c5d9b1c751833478
oracle,spring,1,7a560a0534340b5c7e26ed0f1eb0b5e8b28a0a90bcdeb2152967029d8ec3eed5
oracle,spring,2,fe9828a15b63c5bcd53dc58b43eb5c16129b7aa002fd147dbadd567b55adfe97
oracle,quarkus-orm,1,523496d117e3f869d9251d4304bc3654690853541ee517ccba31604b03b5c8ed
oracle,quarkus-orm,2,78b4cca8143849d2fd5349156b9f0e758e3b3963d159c73bd45ac1547da98476
sqlserver,jpa,1,fc3618c7482cf8ffe983bf5ba41d0d3d61617f15fa8405f55702a430870426fa
sqlserver,jpa,2,725bc29c99d8419b3d2b5a4811843166afe9f7ba4459c5e6ff1a54ea4a427ee2
sqlserver,loom,1,22599ac429e49220bffac61bf5d2e37c99340c59310c2930d7066cbe0ded022c
sqlserver,loom,2,a1a07e676db070999639e0f5601ee552af45a1577261cef40de0a1d873b8d3b0
sqlserver,spring,1,73b5b8cbf3f1face355ea128f723c585a80f2ba611539196b12e49b5affab35a
sqlserver,spring,2,f164503f1063f659815279282ed841f0eb40df7d23c7454bdcfc74873a721f08
sqlserver,quarkus-orm,1,a7a69c3669e4c5faf0afd565ee2fec00246793242ec04dca4a73c665ed6d3451
sqlserver,quarkus-orm,2,db48e3367471afbba9007cb728a331fb6d7239e867c6845a7a26d98d4e88816a
```

</details>

### 1.1 Unit tests — current state

Counts are exact `@Test`-annotated method counts in the service modules. Each row is one Maven module. JaCoCo line + branch are unit-only (`./testing/functional-equivalence/coverage-gate.sh unit`). `@ParameterizedTest` is not included in this count, matching the maintenance grep below.

| Stack | Service | @Test count | parity gap | line | branch | unit gate | count parity |
|---|---|---:|---:|---:|---:|---|---|
| async | gateway-service | **60** | 0.0 % | 0.9806 | 0.9535 | PASS | PASS |
| async | user-service | **300** | 1.3 % | 0.9456 | 0.9579 | PASS | PASS |
| async | tweet-service | **421** | 4.75 % | 0.9889 | 0.9628 | PASS | PASS |
| async | interaction-service | **450** | 0.0 % | 0.9892 | 0.9626 | PASS | PASS |
| async | **subtotal** | **1231** | — | | | | |
| reactive | gateway-service | **60** | 0.0 % | 0.9608 | 0.9355 | PASS | PASS |
| reactive | user-service | **304** | 1.3 % | 0.9401 | 0.9068 | PASS | PASS |
| reactive | tweet-service | **401** | 4.75 % | 0.9817 | 0.9369 | PASS | PASS |
| reactive | interaction-service | **450** | 0.0 % | 0.9763 | 0.9246 | PASS | PASS |
| reactive | **subtotal** | **1215** | — | | | | |
| **Total** | | **2446** | — | | | | |

Maven executed 425 async and 404 reactive tweet-service unit cases. The source counts in the table are the separate parity measure.

**FE acceptance criteria:**
1. **Per-service unit-only line + branch ≥ 0.90** on every module (`./testing/functional-equivalence/coverage-gate.sh unit`).
2. **Per-service `@Test`-count parity** between async and reactive: `|async − reactive| / max ≤ 5 %` on every service.
3. **Cucumber FE proof:** the same `.feature` files in `testing/functional-equivalence/src/test/resources/features/` execute on both stacks (`mvn -f testing/functional-equivalence/pom.xml verify -Pasync` and `... -Preactive`) and pass identically.
4. **Cucumber coverage gate:** `./testing/functional-equivalence/coverage-gate.sh cucumber` passes at ≥ 0.90 line + branch per service module on both stacks.

**Maintenance:** choose checks using [`README.md`](README.md#choose-verification-for-the-change). When `@Test` methods are added or removed, recount the affected service pair and update its rows, stack subtotals, and total. Count only source tests, for example `rg -o '@Test\b' backend/async/user-service/src/test | wc -l`. When code or tests change, verify the affected modules' line and branch coverage; full FE sign-off still requires all eight modules and both stacks. Restore any affected service pair exceeding 5% count divergence or module falling below 0.90 coverage before merge.

### 1.2 Behavior-Driven tests — Cucumber

The 31 feature files in `testing/functional-equivalence/src/test/resources/features/` define **401 scenarios**. Both stacks use the same files. The harness uses Cucumber 7.34.4 and JUnit Platform Suite. The `functional-equivalence` Compose profile adds JaCoCo to each service JVM. Run the suite with `mvn -f testing/functional-equivalence/pom.xml verify -Pasync` or `-Preactive`.

Scenario distribution:

| Area | Scenarios | Files |
|---|---:|---|
| user-service: signup, login, profile, search, auth-errors, validation, media, conflicts, edges | 113 | `features/user_service/*.feature` |
| tweet-service: CRUD, search, validation, AI streaming, hashtags, media, edges | 107 | `features/tweet_service/*.feature` |
| interaction-service: likes, retweets, replies, follows, recommendations, edges | 130 | `features/interaction_service/*.feature` |
| gateway: routing, JWT enforcement | 35 | `features/gateway/*.feature` |
| cross-service end-to-end | 16 | `features/cross_service/*.feature` |
| **total** | **401** | 31 feature files |

Source-of-truth count (must restrict to source resources to avoid double-counting against `target/test-classes/`):
```
find testing/functional-equivalence/src/test/resources/features -name '*.feature' \
  | xargs grep -c '^\s*Scenario' | awk -F: '{s+=$2} END {print s}'
```

**FE design properties enforced by the suite:**
- Async/reactive parity across URL/config injection, Spring/R2DBC setup semantics, security validation, exception handling, Cacheable SpEL, JSR310 serialisation, Reactor non-blocking discipline, update/delete/like authorisation symmetry, GlobalExceptionHandler presence on both stacks, scheduled-cleanup symmetry, async create-tweet residency shape (`thenComposeAsync + allOf` so the mention/hashtag handlers join the response future).
- Coverage exclusions (DTO/entity) are configured per pom.xml; service modules carry `≥ 0.90` line + branch via unit tests alone.
- Cucumber-mode coverage uses the FE black-box boundary denominator and is enforced at ≥ 0.90 line + branch. Measured line/branch coverage: async gateway 0.9706/0.9194, async user 1.0000/1.0000, async tweet 1.0000/1.0000, async interaction 1.0000/1.0000; reactive gateway 0.9913/0.9091, reactive user 1.0000/1.0000, reactive tweet 1.0000/1.0000, reactive interaction 1.0000/1.0000.

The FE suite lives under `testing/functional-equivalence/`. The suite covers auth flows, tweet CRUD, follow/like/retweet/reply chains, the Redis-backed caching surface, the CPU-bound media surface, gateway routing/JWT, cross-service end-to-end chains, AND the AI streaming surface (W0/W1/W2). Cucumber connects to gateway-service over HTTPS via the `functional-equivalence` compose profile, so the same `.feature` files exercise both stacks and equivalence is observable per scenario, not just through test-count parity.

Forward maintenance:
1. New scenarios go under `testing/functional-equivalence/src/test/resources/features/<service>/`. Step phrasing follows the existing `Auth/User/Tweet/Interaction Steps.java` catalogue — extend if an idiom isn't represented yet.
2. Investigate any FE divergence across service code, shared test steps, fixtures, and topology; fix the demonstrated root cause while preserving the shared API contract. Intentional behavioral differences require a documented contract decision with severity, repro, and rationale; do not hide a service defect with stack-specific test expectations.
3. Re-run the cucumber-mode coverage gate (`./testing/functional-equivalence/coverage-gate.sh cucumber <stack>`) when the suite expands; keep line + branch ≥ 0.90 on every service module.

### 1.3 AI streaming tests

The mock model and its calibration have 10 unit tests per stack:
- `MockStreamingChatModelTest` (4 tests): token-count, indexed-token order, call-concatenation, accessor parity.
- `MockCalibrationTest` (6 tests): blank/null path → defaults, missing file → defaults, incomplete JSON → defaults, parse-error → defaults, valid JSON → fitted params.

Counts are included in the per-service table in §1.1.

**Maintenance rule:** if you add an AI endpoint or a new mock parameter, write the unit test in **both** stacks symmetrically. The 10/10 split is intentional and maintained as an explicit parity invariant.

---

## 2. Benchmark methodology

All recorded service-workload measurements use the Spring `benchmark` profile and the `native-local` topology: PostgreSQL, Redis, Vault, application JVMs, and the load generator run on the host. JMeter and k6 call the backend services directly on `localhost:9091`, `localhost:9092`, or `localhost:9093`; the gateway is outside the measured path.

The service workloads use a closed-loop 14-level concurrency grid:

`1 5 10 15 20 25 50 75 100 200 400 600 800 1000`

Each cell has two repetitions, a 60-second warmup, and a 120-second measured interval. JMeter drives the CRUD and database-heavy workloads. k6 `constant-vus` drives the cache, CPU, blocking-I/O, and HTTP fan-out workloads. RPS is calculated from requests completed during the measured interval. Resource figures are process CPU and JVM heap-used averages sampled through Actuator.

AI streaming uses a separate open-loop arrival-rate design documented in §4.

---

## 3. Service workload results

All ten service-workload tables use the same schema and follow the AI-grid ordering where the metrics overlap: load, stack, repetitions, RPS, latency, errors, CPU, and heap.

### 3.1 User summary

Workload: `throughput-user-summary`, direct `GET /users/{id}/summary` on user-service.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 78.31 | 12.702 | 14.000 | 0.00% | 0.74 | 92.09 |
| 1 | reactive | 2 | 144.61 | 6.876 | 8.000 | 0.00% | 1.17 | 72.56 |
| 5 | async | 2 | 389.76 | 12.775 | 15.000 | 0.00% | 2.82 | 100.95 |
| 5 | reactive | 2 | 708.33 | 7.018 | 9.000 | 0.00% | 4.34 | 73.31 |
| 10 | async | 2 | 766.53 | 12.999 | 15.000 | 0.00% | 3.93 | 214.73 |
| 10 | reactive | 2 | 1,516.54 | 6.555 | 9.000 | 0.00% | 7.03 | 74.27 |
| 15 | async | 2 | 1,175.20 | 12.716 | 15.000 | 0.00% | 4.91 | 216.08 |
| 15 | reactive | 2 | 2,341.47 | 6.365 | 8.000 | 0.00% | 10.00 | 78.74 |
| 20 | async | 2 | 1,681.62 | 11.849 | 15.000 | 0.00% | 6.49 | 215.00 |
| 20 | reactive | 2 | 3,207.68 | 6.197 | 8.000 | 0.00% | 12.32 | 79.08 |
| 25 | async | 2 | 2,257.20 | 11.040 | 14.000 | 0.00% | 8.20 | 215.77 |
| 25 | reactive | 2 | 4,097.47 | 6.072 | 8.000 | 0.00% | 13.62 | 82.20 |
| 50 | async | 2 | 4,908.45 | 10.167 | 12.000 | 0.00% | 10.21 | 223.68 |
| 50 | reactive | 2 | 8,955.40 | 5.566 | 8.000 | 0.00% | 17.05 | 219.79 |
| 75 | async | 2 | 8,176.62 | 9.158 | 10.000 | 0.00% | 14.48 | 231.21 |
| 75 | reactive | 2 | 16,013.66 | 4.668 | 5.000 | 0.00% | 29.63 | 221.75 |
| 100 | async | 2 | 11,063.31 | 9.022 | 10.000 | 0.00% | 20.79 | 237.27 |
| 100 | reactive | 2 | 21,756.78 | 4.582 | 5.000 | 0.00% | 40.03 | 234.99 |
| 200 | async | 2 | 20,823.69 | 9.587 | 11.000 | 0.00% | 40.26 | 255.39 |
| 200 | reactive | 2 | 33,871.72 | 5.892 | 8.000 | 0.00% | 65.08 | 252.10 |
| 400 | async | 2 | 23,817.86 | 16.773 | 19.000 | 0.00% | 43.55 | 319.23 |
| 400 | reactive | 2 | 35,312.43 | 11.308 | 31.000 | 0.00% | 64.00 | 285.82 |
| 600 | async | 2 | 23,735.64 | 25.248 | 28.000 | 0.00% | 43.81 | 329.88 |
| 600 | reactive | 2 | 36,680.71 | 16.330 | 55.500 | 0.00% | 63.45 | 318.30 |
| 800 | async | 2 | 23,627.97 | 33.823 | 37.000 | 0.00% | 43.89 | 362.57 |
| 800 | reactive | 2 | 36,905.90 | 21.648 | 56.500 | 0.00% | 62.89 | 329.88 |
| 1000 | async | 2 | 23,445.94 | 42.609 | 47.000 | 0.00% | 44.00 | 388.00 |
| 1000 | reactive | 2 | 36,586.41 | 27.298 | 53.500 | 0.00% | 62.50 | 368.80 |

Headline at conc=1000: reactive RPS is **1.56x** async (36,586.41 / 23,445.94), and reactive heap-used average is **0.95x** async (368.80 MB / 388.00 MB).

### 3.2 User-profile fan-out

Workload: `dbread-fanout-user-profile`, direct `GET /users/{id}` on user-service, including downstream tweet and interaction data.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 19.63 | 50.653 | 56.000 | 0.00% | 0.55 | 86.42 |
| 1 | reactive | 2 | 19.39 | 51.278 | 56.500 | 0.00% | 0.54 | 72.44 |
| 5 | async | 2 | 101.85 | 48.933 | 53.500 | 0.00% | 2.34 | 141.81 |
| 5 | reactive | 2 | 100.73 | 49.499 | 54.500 | 0.00% | 1.85 | 71.74 |
| 10 | async | 2 | 214.29 | 46.562 | 50.000 | 0.00% | 3.60 | 194.05 |
| 10 | reactive | 2 | 203.75 | 48.983 | 54.000 | 0.00% | 3.21 | 70.84 |
| 15 | async | 2 | 340.06 | 44.032 | 48.000 | 0.00% | 3.96 | 241.09 |
| 15 | reactive | 2 | 317.05 | 47.224 | 51.500 | 0.00% | 3.58 | 74.45 |
| 20 | async | 2 | 469.59 | 42.523 | 46.000 | 0.00% | 4.09 | 244.92 |
| 20 | reactive | 2 | 438.83 | 45.502 | 49.000 | 0.00% | 3.84 | 73.47 |
| 25 | async | 2 | 605.84 | 41.216 | 43.000 | 0.00% | 4.58 | 244.76 |
| 25 | reactive | 2 | 567.72 | 43.969 | 48.000 | 0.00% | 3.84 | 74.59 |
| 50 | async | 2 | 1,293.66 | 38.603 | 41.000 | 0.00% | 8.02 | 250.01 |
| 50 | reactive | 2 | 1,210.68 | 41.253 | 44.000 | 0.00% | 5.77 | 80.32 |
| 75 | async | 2 | 1,951.61 | 38.382 | 41.000 | 0.00% | 11.13 | 257.86 |
| 75 | reactive | 2 | 1,944.88 | 38.522 | 41.000 | 0.00% | 8.23 | 218.25 |
| 100 | async | 2 | 2,381.41 | 41.941 | 46.000 | 0.00% | 15.42 | 267.65 |
| 100 | reactive | 2 | 2,633.47 | 37.927 | 41.000 | 0.00% | 11.48 | 217.12 |
| 200 | async | 2 | 2,952.41 | 67.663 | 80.000 | 0.00% | 17.33 | 280.98 |
| 200 | reactive | 2 | 3,722.59 | 53.663 | 63.000 | 0.00% | 18.17 | 239.74 |
| 400 | async | 2 | 3,048.51 | 131.082 | 147.500 | 0.00% | 17.87 | 307.74 |
| 400 | reactive | 2 | 4,030.72 | 99.129 | 129.000 | 0.00% | 18.27 | 270.69 |
| 600 | async | 2 | 3,058.44 | 195.966 | 215.500 | 0.00% | 17.27 | 353.29 |
| 600 | reactive | 2 | 4,050.39 | 147.916 | 181.500 | 0.00% | 18.20 | 290.07 |
| 800 | async | 2 | 3,028.39 | 263.878 | 285.000 | 0.00% | 17.42 | 365.24 |
| 800 | reactive | 2 | 4,020.80 | 198.707 | 233.000 | 0.00% | 18.18 | 315.45 |
| 1000 | async | 2 | 3,004.35 | 332.502 | 356.000 | 0.00% | 17.48 | 359.12 |
| 1000 | reactive | 2 | 4,004.89 | 249.303 | 284.500 | 0.00% | 18.09 | 346.18 |

Headline at conc=1000: reactive RPS is **1.33x** async (4,004.89 / 3,004.35), and reactive heap-used average is **0.96x** async (346.18 MB / 359.12 MB).

### 3.3 Follow creation

Workload: `dbwrite-light-follow-create`, direct `POST /follows/{targetId}/{id}` on interaction-service.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 22.88 | 43.137 | 47.000 | 0.00% | 0.57 | 114.81 |
| 1 | reactive | 2 | 32.59 | 30.249 | 34.000 | 0.00% | 0.65 | 80.81 |
| 5 | async | 2 | 117.03 | 42.359 | 48.000 | 0.00% | 1.98 | 114.56 |
| 5 | reactive | 2 | 164.31 | 30.165 | 35.000 | 0.00% | 2.12 | 80.52 |
| 10 | async | 2 | 251.04 | 39.564 | 48.000 | 0.00% | 3.12 | 136.75 |
| 10 | reactive | 2 | 345.55 | 28.779 | 35.500 | 0.00% | 3.07 | 81.28 |
| 15 | async | 2 | 416.49 | 35.795 | 42.000 | 0.00% | 4.43 | 137.12 |
| 15 | reactive | 2 | 530.11 | 28.094 | 34.500 | 0.00% | 4.00 | 82.77 |
| 20 | async | 2 | 558.00 | 35.635 | 40.000 | 0.00% | 6.23 | 140.07 |
| 20 | reactive | 2 | 725.04 | 27.392 | 33.000 | 0.00% | 5.05 | 81.70 |
| 25 | async | 2 | 731.69 | 33.982 | 38.000 | 0.00% | 6.92 | 141.37 |
| 25 | reactive | 2 | 916.98 | 27.083 | 32.000 | 0.00% | 5.80 | 84.59 |
| 50 | async | 2 | 1,579.59 | 31.495 | 35.000 | 0.00% | 9.51 | 149.26 |
| 50 | reactive | 2 | 1,985.83 | 25.045 | 28.000 | 0.00% | 7.23 | 89.06 |
| 75 | async | 2 | 2,495.31 | 29.909 | 32.000 | 0.00% | 14.41 | 284.85 |
| 75 | reactive | 2 | 3,044.69 | 24.519 | 26.000 | 0.00% | 7.80 | 118.65 |
| 100 | async | 2 | 3,336.87 | 29.820 | 31.500 | 0.00% | 18.83 | 295.03 |
| 100 | reactive | 2 | 4,242.34 | 23.459 | 25.000 | 0.00% | 10.66 | 149.93 |
| 200 | async | 2 | 5,586.74 | 35.627 | 39.500 | 0.00% | 34.02 | 309.88 |
| 200 | reactive | 2 | 9,015.00 | 22.062 | 24.000 | 0.00% | 29.45 | 271.26 |
| 400 | async | 2 | 6,551.10 | 60.784 | 73.500 | 0.00% | 41.80 | 365.01 |
| 400 | reactive | 2 | 11,455.75 | 34.744 | 44.500 | 0.00% | 34.16 | 311.28 |
| 600 | async | 2 | 7,096.14 | 84.155 | 100.000 | 0.00% | 39.86 | 390.30 |
| 600 | reactive | 2 | 11,957.45 | 49.901 | 67.000 | 0.00% | 33.75 | 373.53 |
| 800 | async | 2 | 7,023.82 | 113.386 | 130.000 | 0.00% | 39.83 | 407.91 |
| 800 | reactive | 2 | 11,997.85 | 66.255 | 92.500 | 0.00% | 33.55 | 398.19 |
| 1000 | async | 2 | 7,025.13 | 141.723 | 160.500 | 0.00% | 40.08 | 506.63 |
| 1000 | reactive | 2 | 11,900.30 | 83.516 | 119.500 | 0.00% | 33.47 | 488.65 |

Headline at conc=1000: reactive RPS is **1.69x** async (11,900.30 / 7,025.13). Errors are 0.00% throughout the grid.

### 3.4 Tweet update

Workload: `dbwrite-heavy-tweet-update`, direct `PUT /tweets/{userId}/{tweetId}` on tweet-service.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 14.82 | 67.23 | 72.00 | 0.00% | 0.58 | 131.48 |
| 1 | reactive | 2 | 15.79 | 63.12 | 68.00 | 0.00% | 0.62 | 83.47 |
| 5 | async | 2 | 75.25 | 66.29 | 72.50 | 0.00% | 1.94 | 126.54 |
| 5 | reactive | 2 | 81.88 | 60.91 | 67.00 | 0.00% | 2.25 | 83.94 |
| 10 | async | 2 | 151.05 | 66.08 | 75.00 | 0.00% | 3.06 | 129.43 |
| 10 | reactive | 2 | 161.50 | 61.76 | 73.50 | 0.00% | 3.42 | 85.04 |
| 15 | async | 2 | 237.19 | 63.14 | 72.00 | 0.00% | 4.28 | 130.12 |
| 15 | reactive | 2 | 252.95 | 59.16 | 71.50 | 0.00% | 4.67 | 88.69 |
| 20 | async | 2 | 329.41 | 60.62 | 69.50 | 0.00% | 5.38 | 133.55 |
| 20 | reactive | 2 | 353.90 | 56.40 | 67.50 | 0.00% | 5.73 | 85.59 |
| 25 | async | 2 | 420.10 | 59.42 | 66.00 | 0.00% | 6.59 | 192.75 |
| 25 | reactive | 2 | 450.59 | 55.38 | 66.00 | 0.00% | 6.53 | 86.74 |
| 50 | async | 2 | 935.81 | 53.37 | 59.00 | 0.00% | 8.12 | 245.32 |
| 50 | reactive | 2 | 993.20 | 50.28 | 57.50 | 0.00% | 7.61 | 111.97 |
| 75 | async | 2 | 1,446.39 | 51.76 | 55.00 | 0.00% | 13.48 | 251.98 |
| 75 | reactive | 2 | 1,528.87 | 49.00 | 55.00 | 0.00% | 9.07 | 231.53 |
| 100 | async | 2 | 2,049.18 | 48.72 | 53.50 | 0.00% | 16.77 | 257.96 |
| 100 | reactive | 2 | 2,139.65 | 46.67 | 50.00 | 0.00% | 12.12 | 240.89 |
| 200 | async | 2 | 3,915.63 | 50.98 | 55.00 | 0.00% | 31.16 | 286.60 |
| 200 | reactive | 2 | 4,543.64 | 43.95 | 47.00 | 0.00% | 31.71 | 266.35 |
| 400 | async | 2 | 4,441.27 | 89.97 | 100.50 | 0.00% | 33.41 | 330.55 |
| 400 | reactive | 2 | 5,420.78 | 73.72 | 91.00 | 0.00% | 37.95 | 321.51 |
| 600 | async | 2 | 4,402.69 | 136.14 | 149.00 | 0.00% | 33.61 | 352.95 |
| 600 | reactive | 2 | 5,377.22 | 111.49 | 129.50 | 0.00% | 37.86 | 332.36 |
| 800 | async | 2 | 4,407.35 | 181.40 | 195.50 | 0.00% | 33.26 | 370.97 |
| 800 | reactive | 2 | 5,308.40 | 150.58 | 170.00 | 0.00% | 37.50 | 356.94 |
| 1000 | async | 2 | 4,344.30 | 230.02 | 246.50 | 0.00% | 33.38 | 373.38 |
| 1000 | reactive | 2 | 5,254.72 | 190.12 | 211.00 | 0.00% | 37.28 | 352.16 |

Headline at conc=1000: reactive RPS is **1.21x** async (5,254.72 / 4,344.30), and reactive heap-used average is **0.94x** async (352.16 MB / 373.38 MB). Errors are 0.00% throughout the grid.

### 3.5 Bulk tweet summaries

Workload: `serialize-tweets-bulk`, direct `GET /tweets/user/{id}?size=1000` on tweet-service.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 11.65 | 85.65 | 89.00 | 0.00% | 1.2 | 138 |
| 1 | reactive | 2 | 10.02 | 99.51 | 105.50 | 0.00% | 3.7 | 101 |
| 5 | async | 2 | 108.83 | 45.87 | 115.50 | 0.00% | 10.6 | 231 |
| 5 | reactive | 2 | 58.44 | 85.46 | 121.50 | 0.00% | 23.3 | 239 |
| 10 | async | 2 | 192.56 | 51.87 | 131.50 | 0.00% | 20.1 | 272 |
| 10 | reactive | 2 | 101.86 | 98.07 | 151.00 | 0.00% | 44.9 | 248 |
| 15 | async | 2 | 214.66 | 69.78 | 181.50 | 0.00% | 24.0 | 363 |
| 15 | reactive | 2 | 108.82 | 137.66 | 219.50 | 0.00% | 49.7 | 302 |
| 20 | async | 2 | 226.62 | 88.17 | 224.00 | 0.00% | 25.6 | 409 |
| 20 | reactive | 2 | 109.58 | 182.26 | 300.50 | 0.00% | 50.3 | 357 |
| 25 | async | 2 | 227.11 | 109.94 | 291.50 | 0.00% | 26.0 | 460 |
| 25 | reactive | 2 | 110.97 | 225.04 | 359.50 | 0.00% | 50.4 | 409 |
| 50 | async | 2 | 246.92 | 202.47 | 531.50 | 0.00% | 28.2 | 645 |
| 50 | reactive | 2 | 107.41 | 464.96 | 779.00 | 0.00% | 49.9 | 650 |
| 75 | async | 2 | 247.41 | 302.64 | 719.00 | 0.00% | 28.6 | 885 |
| 75 | reactive | 2 | 105.26 | 711.91 | 1,267.50 | 0.00% | 50.8 | 787 |
| 100 | async | 2 | 244.98 | 408.03 | 968.50 | 0.00% | 28.8 | 1,266 |
| 100 | reactive | 2 | 103.48 | 965.55 | 1,761.50 | 0.00% | 50.6 | 1,013 |
| 200 | async | 2 | 239.14 | 836.25 | 1,827.00 | 0.00% | 31.0 | 1,603 |
| 200 | reactive | 2 | 102.12 | 1,950.05 | 3,808.50 | 0.00% | 50.5 | 1,468 |
| 400 | async | 2 | 228.09 | 1,750.69 | 2,853.00 | 0.00% | 32.6 | 2,883 |
| 400 | reactive | 2 | 97.09 | 4,076.51 | 6,704.50 | 0.00% | 49.0 | 1,844 |
| 600 | async | 2 | 218.53 | 2,733.79 | 3,915.00 | 0.00% | 32.5 | 2,910 |
| 600 | reactive | 2 | 96.44 | 6,089.65 | 8,599.50 | 0.00% | 48.1 | 2,332 |
| 800 | async | 2 | 212.85 | 3,734.26 | 5,030.50 | 0.00% | 32.7 | 2,856 |
| 800 | reactive | 2 | 94.47 | 8,276.85 | 10,989.50 | 0.00% | 47.4 | 2,562 |
| 1000 | async | 2 | 208.98 | 4,760.86 | 5,935.50 | 0.00% | 32.5 | 3,019 |
| 1000 | reactive | 2 | 93.48 | 10,382.73 | 13,537.50 | 0.00% | 47.2 | 2,726 |

Headline at conc=1000: reactive RPS is **0.45x** async (93.48 / 208.98), while reactive heap-used average is **0.90x** async. This result reflects the ORM-style relationship loading limitation.

### 3.6 Database-bound tweet search

Workload: `dbread-heavy-tweet-search`, direct PostgreSQL `pg_trgm` similarity search over the one-million-row tweet seed.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 2.74 | 364.126 | 455.000 | 0.00% | 0.11 | 95.92 |
| 1 | reactive | 2 | 2.78 | 359.577 | 383.000 | 0.00% | 0.07 | 83.73 |
| 5 | async | 2 | 13.23 | 377.623 | 465.000 | 0.00% | 0.19 | 98.21 |
| 5 | reactive | 2 | 13.41 | 372.508 | 467.500 | 0.00% | 0.17 | 84.69 |
| 10 | async | 2 | 26.20 | 381.236 | 480.000 | 0.00% | 0.26 | 98.72 |
| 10 | reactive | 2 | 26.51 | 377.072 | 411.000 | 0.00% | 0.27 | 84.21 |
| 15 | async | 2 | 36.23 | 413.482 | 483.000 | 0.00% | 0.66 | 98.64 |
| 15 | reactive | 2 | 36.49 | 410.702 | 554.500 | 0.00% | 0.74 | 83.50 |
| 20 | async | 2 | 38.33 | 521.396 | 658.500 | 0.00% | 0.65 | 99.20 |
| 20 | reactive | 2 | 38.33 | 521.626 | 653.000 | 0.00% | 0.73 | 85.22 |
| 25 | async | 2 | 38.25 | 652.663 | 801.500 | 0.00% | 0.69 | 99.63 |
| 25 | reactive | 2 | 38.22 | 653.029 | 780.500 | 0.00% | 0.79 | 85.20 |
| 50 | async | 2 | 38.81 | 1285.514 | 1629.000 | 0.00% | 0.70 | 101.09 |
| 50 | reactive | 2 | 38.75 | 1287.242 | 1615.500 | 0.00% | 0.80 | 85.94 |
| 75 | async | 2 | 38.30 | 1954.574 | 2407.500 | 0.00% | 0.64 | 105.40 |
| 75 | reactive | 2 | 38.23 | 1956.350 | 2426.000 | 0.00% | 0.72 | 88.69 |
| 100 | async | 2 | 37.94 | 2624.868 | 3192.500 | 0.00% | 0.61 | 111.62 |
| 100 | reactive | 2 | 37.92 | 2625.206 | 3219.500 | 0.00% | 0.69 | 90.59 |
| 200 | async | 2 | 37.62 | 5271.974 | 6098.500 | 0.00% | 0.56 | 134.62 |
| 200 | reactive | 2 | 37.50 | 5286.725 | 6160.500 | 0.00% | 0.68 | 122.50 |
| 400 | async | 2 | 37.55 | 10572.433 | 11756.000 | 0.00% | 0.54 | 180.09 |
| 400 | reactive | 2 | 37.42 | 10607.745 | 11731.000 | 0.00% | 0.66 | 180.16 |
| 600 | async | 2 | 37.74 | 15821.733 | 16924.500 | 0.00% | 0.53 | 225.55 |
| 600 | reactive | 2 | 37.42 | 15964.280 | 17104.500 | 0.00% | 0.66 | 211.56 |
| 800 | async | 2 | 37.78 | 21096.653 | 22229.500 | 0.00% | 0.53 | 279.29 |
| 800 | reactive | 2 | 37.32 | 21345.933 | 22502.000 | 0.00% | 0.65 | 251.55 |
| 1000 | async | 2 | 37.75 | 26401.039 | 27453.000 | 0.00% | 0.53 | 330.81 |
| 1000 | reactive | 2 | 37.35 | 26688.914 | 27820.500 | 0.00% | 0.66 | 298.03 |

Headline at conc=1000: reactive RPS is **0.99x** async (37.35 / 37.75), with both stacks pinned by the database search path. This is database-bound parity.

### 3.7 Following-ID cache read

Workload: `cacheread-following`, direct Redis-backed following-ID lookup on interaction-service.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 26.83 | 36.72 | 50.71 | 0.00% | 1.20 | 122.50 |
| 1 | reactive | 2 | 30.29 | 32.44 | 45.54 | 0.00% | 0.93 | 84.09 |
| 5 | async | 2 | 337.74 | 11.61 | 33.14 | 0.00% | 2.32 | 122.45 |
| 5 | reactive | 2 | 371.08 | 10.19 | 28.62 | 0.00% | 1.86 | 81.51 |
| 10 | async | 2 | 842.97 | 7.99 | 30.73 | 0.00% | 3.21 | 123.26 |
| 10 | reactive | 2 | 909.35 | 7.07 | 26.48 | 0.00% | 2.55 | 83.11 |
| 15 | async | 2 | 1,398.22 | 6.60 | 29.52 | 0.00% | 4.66 | 123.57 |
| 15 | reactive | 2 | 1,493.08 | 5.88 | 25.39 | 0.00% | 3.35 | 86.80 |
| 20 | async | 2 | 1,964.62 | 5.91 | 29.23 | 0.00% | 6.05 | 124.65 |
| 20 | reactive | 2 | 2,078.07 | 5.33 | 25.21 | 0.00% | 4.21 | 88.26 |
| 25 | async | 2 | 2,553.19 | 5.43 | 28.93 | 0.00% | 7.71 | 124.48 |
| 25 | reactive | 2 | 2,691.47 | 4.90 | 24.87 | 0.00% | 5.17 | 87.37 |
| 50 | async | 2 | 5,484.88 | 4.55 | 28.97 | 0.00% | 15.90 | 124.93 |
| 50 | reactive | 2 | 5,754.84 | 4.11 | 24.66 | 0.00% | 9.17 | 214.86 |
| 75 | async | 2 | 8,320.76 | 4.34 | 12.45 | 0.00% | 27.31 | 185.34 |
| 75 | reactive | 2 | 8,886.95 | 3.76 | 11.76 | 0.00% | 12.69 | 242.61 |
| 100 | async | 2 | 10,574.60 | 4.77 | 13.72 | 0.00% | 41.31 | 192.65 |
| 100 | reactive | 2 | 12,041.01 | 3.56 | 11.71 | 0.00% | 16.23 | 236.78 |
| 200 | async | 2 | 14,639.41 | 13.48 | 32.30 | 0.00% | 59.98 | 230.13 |
| 200 | reactive | 2 | 24,395.43 | 3.41 | 6.65 | 0.00% | 29.81 | 308.38 |
| 400 | async | 2 | 17,962.52 | 21.88 | 44.62 | 0.00% | 61.96 | 355.52 |
| 400 | reactive | 2 | 45,394.11 | 5.79 | 11.87 | 0.00% | 45.46 | 574.50 |
| 600 | async | 2 | 18,727.91 | 31.24 | 60.24 | 0.00% | 61.80 | 436.87 |
| 600 | reactive | 2 | 52,761.41 | 10.82 | 18.56 | 0.00% | 48.28 | 729.15 |
| 800 | async | 2 | 18,841.85 | 41.31 | 75.74 | 0.00% | 61.96 | 640.24 |
| 800 | reactive | 2 | 52,388.38 | 14.13 | 24.66 | 0.00% | 47.47 | 732.03 |
| 1000 | async | 2 | 18,910.68 | 51.10 | 90.19 | 0.00% | 61.90 | 677.18 |
| 1000 | reactive | 2 | 51,864.20 | 17.14 | 29.70 | 0.00% | 46.93 | 766.31 |

Headline at conc=1000: reactive RPS is **2.74x** async (51,864.20 / 18,910.68), while reactive heap-used average is **1.13x** async (766.31 MB / 677.18 MB). The reactive heap increase at high concurrency should be read alongside the much higher completed request rate and lower CPU.

### 3.8 CPU image preview

Workload: `cpu-image-preview`, direct media-preview generation on user-service.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 26.45 | 37.75 | 38.75 | 0.00% | 6.4 | 96 |
| 1 | reactive | 2 | 26.40 | 37.83 | 38.80 | 0.00% | 6.3 | 83 |
| 5 | async | 2 | 124.52 | 40.09 | 41.06 | 0.00% | 31.2 | 228 |
| 5 | reactive | 2 | 105.37 | 47.38 | 79.69 | 0.00% | 26.4 | 220 |
| 10 | async | 2 | 221.62 | 45.07 | 46.88 | 0.00% | 62.1 | 232 |
| 10 | reactive | 2 | 209.90 | 47.59 | 54.98 | 0.00% | 58.9 | 216 |
| 15 | async | 2 | 276.64 | 54.13 | 61.52 | 0.00% | 91.6 | 231 |
| 15 | reactive | 2 | 271.06 | 55.23 | 69.36 | 0.00% | 87.5 | 206 |
| 20 | async | 2 | 283.74 | 70.38 | 87.10 | 0.00% | 95.1 | 250 |
| 20 | reactive | 2 | 281.10 | 71.03 | 121.30 | 0.00% | 93.8 | 230 |
| 25 | async | 2 | 284.00 | 87.90 | 105.61 | 0.00% | 94.5 | 264 |
| 25 | reactive | 2 | 282.13 | 88.47 | 183.52 | 0.00% | 93.6 | 284 |
| 50 | async | 2 | 284.47 | 175.55 | 192.11 | 0.00% | 95.1 | 326 |
| 50 | reactive | 2 | 283.61 | 175.91 | 521.91 | 0.00% | 95.0 | 278 |
| 75 | async | 2 | 284.15 | 263.56 | 281.43 | 0.00% | 95.1 | 336 |
| 75 | reactive | 2 | 283.53 | 263.43 | 784.79 | 0.00% | 94.6 | 332 |
| 100 | async | 2 | 284.03 | 351.45 | 369.02 | 0.00% | 94.9 | 356 |
| 100 | reactive | 2 | 283.49 | 351.22 | 929.92 | 0.00% | 95.2 | 343 |
| 200 | async | 2 | 282.53 | 705.65 | 722.75 | 0.00% | 94.8 | 389 |
| 200 | reactive | 2 | 283.19 | 702.11 | 1,530.00 | 0.00% | 94.6 | 350 |
| 400 | async | 2 | 280.17 | 1,410.00 | 1,430.00 | 0.00% | 95.0 | 443 |
| 400 | reactive | 2 | 283.00 | 1,400.00 | 2,315.00 | 0.00% | 95.1 | 359 |
| 600 | async | 2 | 278.75 | 2,130.00 | 2,135.00 | 0.00% | 94.4 | 510 |
| 600 | reactive | 2 | 282.60 | 2,095.00 | 2,965.00 | 0.00% | 95.1 | 333 |
| 800 | async | 2 | 276.97 | 2,850.00 | 2,840.00 | 0.00% | 95.2 | 514 |
| 800 | reactive | 2 | 283.28 | 2,780.00 | 3,550.00 | 0.00% | 95.1 | 402 |
| 1000 | async | 2 | 275.93 | 3,560.00 | 3,545.00 | 0.00% | 95.3 | 670 |
| 1000 | reactive | 2 | 284.07 | 3,460.00 | 4,215.00 | 0.00% | 94.9 | 535 |

Headline at conc=1000: reactive RPS is **1.03x** async (284.07 / 275.93). Treat this as CPU-bound RPS parity. Reactive tail latency remains higher at high concurrency, which is the expected event-loop caveat for synchronous CPU work.

### 3.9 Blocking file download

Workload: `blockio-file-download`, direct throttled 256 KiB media download on user-service.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 16.05 | 62.02 | 66.47 | 0.00% | 1.3 | 79 |
| 1 | reactive | 2 | 16.74 | 59.49 | 63.75 | 0.00% | 0.3 | 76 |
| 5 | async | 2 | 87.41 | 57.02 | 63.42 | 0.00% | 1.3 | 77 |
| 5 | reactive | 2 | 88.45 | 56.34 | 62.42 | 0.00% | 1.0 | 74 |
| 10 | async | 2 | 178.05 | 56.01 | 62.36 | 0.00% | 1.8 | 90 |
| 10 | reactive | 2 | 181.88 | 54.80 | 61.08 | 0.00% | 1.1 | 74 |
| 15 | async | 2 | 270.99 | 55.20 | 61.67 | 0.00% | 2.8 | 97 |
| 15 | reactive | 2 | 277.84 | 53.84 | 60.42 | 0.00% | 1.6 | 73 |
| 20 | async | 2 | 366.38 | 54.45 | 61.04 | 0.00% | 3.4 | 100 |
| 20 | reactive | 2 | 376.33 | 53.00 | 59.84 | 0.00% | 1.9 | 74 |
| 25 | async | 2 | 466.50 | 53.47 | 60.12 | 0.00% | 4.8 | 99 |
| 25 | reactive | 2 | 474.16 | 52.60 | 59.45 | 0.00% | 2.3 | 75 |
| 50 | async | 2 | 915.58 | 54.54 | 61.17 | 0.00% | 8.7 | 105 |
| 50 | reactive | 2 | 954.30 | 52.29 | 59.17 | 0.00% | 3.8 | 79 |
| 75 | async | 2 | 1,449.66 | 51.66 | 58.02 | 0.00% | 14.0 | 221 |
| 75 | reactive | 2 | 1,437.15 | 52.09 | 59.33 | 0.00% | 4.9 | 76 |
| 100 | async | 2 | 1,862.82 | 53.60 | 61.20 | 0.00% | 17.8 | 242 |
| 100 | reactive | 2 | 1,912.03 | 52.20 | 59.89 | 0.00% | 7.0 | 77 |
| 200 | async | 2 | 4,042.28 | 49.41 | 53.93 | 0.00% | 33.5 | 270 |
| 200 | reactive | 2 | 4,039.68 | 49.44 | 56.70 | 0.00% | 11.1 | 77 |
| 400 | async | 2 | 7,205.43 | 55.24 | 72.81 | 0.00% | 70.5 | 348 |
| 400 | reactive | 2 | 8,460.95 | 47.20 | 52.28 | 0.00% | 27.3 | 234 |
| 600 | async | 2 | 8,298.51 | 70.81 | 99.77 | 0.00% | 76.8 | 397 |
| 600 | reactive | 2 | 12,695.71 | 47.15 | 53.06 | 0.00% | 57.0 | 279 |
| 800 | async | 2 | 8,599.45 | 89.25 | 135.75 | 0.00% | 76.3 | 535 |
| 800 | reactive | 2 | 11,433.75 | 68.94 | 116.66 | 0.00% | 73.4 | 328 |
| 1000 | async | 2 | 8,735.35 | 107.59 | 176.75 | 0.00% | 77.0 | 657 |
| 1000 | reactive | 2 | 10,350.73 | 93.97 | 168.73 | 0.00% | 75.7 | 312 |

Headline at conc=1000: reactive RPS is **1.18x** async (10,350.73 / 8,735.35), and reactive heap-used average is **0.48x** async (312 MB / 657 MB). The memory reduction is the load-bearing result; heap-committed remains an audit metric only because G1 commitment policy is noisy for this workload.

### 3.10 Single-tweet HTTP fan-out

Workload: `http-fanout-get-tweet`, direct single-tweet read on tweet-service with downstream interaction fan-out.

| Conc | Stack | n | RPS | Avg ms | p95 ms | Errors | CPU avg % | Heap used avg MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | async | 2 | 18.65 | 53.38 | 60.81 | 0.00% | 1.09 | 138.37 |
| 1 | reactive | 2 | 24.94 | 39.92 | 46.20 | 0.00% | 0.88 | 84.10 |
| 5 | async | 2 | 146.91 | 33.95 | 44.02 | 0.00% | 2.43 | 133.56 |
| 5 | reactive | 2 | 192.11 | 25.94 | 34.20 | 0.00% | 3.01 | 82.42 |
| 10 | async | 2 | 341.65 | 29.18 | 41.41 | 0.00% | 4.22 | 135.79 |
| 10 | reactive | 2 | 439.34 | 22.69 | 32.66 | 0.00% | 4.70 | 86.00 |
| 15 | async | 2 | 545.82 | 27.40 | 41.00 | 0.00% | 6.39 | 134.82 |
| 15 | reactive | 2 | 702.24 | 21.29 | 32.14 | 0.00% | 6.90 | 86.85 |
| 20 | async | 2 | 748.30 | 26.64 | 41.17 | 0.00% | 8.72 | 139.79 |
| 20 | reactive | 2 | 964.45 | 20.66 | 32.09 | 0.00% | 9.41 | 86.33 |
| 25 | async | 2 | 944.42 | 26.39 | 41.58 | 0.00% | 11.44 | 166.95 |
| 25 | reactive | 2 | 1,229.47 | 20.27 | 32.07 | 0.00% | 10.93 | 129.20 |
| 50 | async | 2 | 1,638.34 | 30.44 | 48.73 | 0.00% | 21.72 | 266.43 |
| 50 | reactive | 2 | 2,471.35 | 20.16 | 32.59 | 0.00% | 21.02 | 147.40 |
| 75 | async | 2 | 1,867.55 | 40.08 | 61.69 | 0.00% | 25.77 | 284.11 |
| 75 | reactive | 2 | 3,337.31 | 22.40 | 33.27 | 0.00% | 26.70 | 164.96 |
| 100 | async | 2 | 1,970.78 | 50.64 | 77.15 | 0.00% | 27.48 | 301.20 |
| 100 | reactive | 2 | 3,725.81 | 26.77 | 38.36 | 0.00% | 28.36 | 209.44 |
| 200 | async | 2 | 2,267.62 | 88.06 | 117.19 | 0.00% | 26.94 | 336.07 |
| 200 | reactive | 2 | 3,855.72 | 51.78 | 63.47 | 0.00% | 26.53 | 256.20 |
| 400 | async | 2 | 2,249.36 | 177.59 | 210.25 | 0.00% | 27.36 | 408.06 |
| 400 | reactive | 2 | 3,904.61 | 102.30 | 116.65 | 0.00% | 26.74 | 298.29 |
| 600 | async | 2 | 2,249.99 | 266.19 | 306.86 | 0.00% | 27.22 | 416.35 |
| 600 | reactive | 2 | 3,867.53 | 154.88 | 178.12 | 0.00% | 27.03 | 377.43 |
| 800 | async | 2 | 2,207.98 | 361.56 | 417.42 | 0.00% | 27.39 | 460.14 |
| 800 | reactive | 2 | 3,843.58 | 207.75 | 243.94 | 0.00% | 27.41 | 446.05 |
| 1000 | async | 2 | 2,204.51 | 452.53 | 523.60 | 0.00% | 27.22 | 537.91 |
| 1000 | reactive | 2 | 3,801.10 | 262.38 | 314.45 | 0.00% | 28.67 | 458.99 |

Headline at conc=1000: reactive RPS is **1.72x** async (3,801.10 / 2,204.51), and reactive heap-used average is **0.85x** async (458.99 MB / 537.91 MB). Errors are 0.00% throughout the grid.

---

## 4. AI streaming results

Experiments ran natively on one Apple M3 Max, 64 GiB, macOS 27.2.1 (26B131), in interactive
Terminal.app. The measured toolchain was Temurin 21.0.13.1, Maven 3.10.2, k6 2.4.0,
Python 3.15.2, PostgreSQL 18.7, Redis 8.12.1–8.12.2 and Vault 2.2.2. For host controls see
[the performance guide](performance/README.md#load-tool-execution-modes). The main mock
protocol uses open-loop arrivals, a 20 s ramp, 60 s warmup, a 180 s main phase and up to
60 s of graceful stop. The [streaming benchmark runbook](performance/k6/workloads/ai-stream-summarize/campaign/README.md) defines the runnable grid. The reference MVC
configuration has 400 platform workers and a queue of 4,000. Handoff uses the explicit
handoff dispatch mode; worker occupancy while emitting is not zero.

### 4.1 Reference-model selection and frozen calibration

Qwen3.5-4B-MLX-4bit was selected in the original same-runtime candidate comparison: at
100 samples per model it had lower mean TTFT (149.2 vs 192.0 ms), ITL (12.36 vs 17.73 ms)
and RSS (2.6 vs 6.6 GB) than Gemma 4 E4B OptiQ-4bit. The December mock kept the checked-in
calibration rather than fitting anew: ordinary log-normal TTFT (mu 4.9568, sigma 0.0751)
and Gamma ITL (shape 248.66, scale 0.0497 ms, no burst component). Gamma was the fixed
ITL model, not the best ITL fit by AIC/BIC. The checked-in shifted log-normal fit scored
better on both criteria for TTFT and ITL. No load-level family-sensitivity experiment was
performed. Mock pacing, response lifetime and occupied executor worker time are different
quantities.

### 4.2 Evidence and inclusion

The results distinguish eligible benchmark measurements, transport diagnostics, and
live-model integration checks. Success latency uses validated responses only;
rejections, failed connections, interrupted streams and unlaunched arrivals are
reported separately. An unmeasured cell is not treated as a zero. The workload definitions, preflight and execution commands are in the
[streaming benchmark runbook](performance/k6/workloads/ai-stream-summarize/campaign/README.md).
To regenerate tables and plots without starting the benchmark, use the
[streaming benchmark result replay](performance/k6/workloads/ai-stream-summarize/replay/README.md).

### 4.3 Primary results: W0, W1 and W2

Each table entry is **p99 in seconds / main-phase non-success % / runs**. p99 is the mean
of per-run success-only p99s, not an all-start p99 or a pooled quantile. The error denominator
is started main-window requests; starts missed by the generator and server-side admission
rejects are separate observations. A dagger (†) marks a retained transport diagnostic,
whose p99 describes only its successful subset, not a comparable result at the nominal rate.
An empty dash means no ordinary cell in this series, not zero. W1 pinned late-block and
interleaved results are summarized separately in §4.4. The runbook gives the full planned matrix; the tables give the measured sample sizes.

#### W0

| Offered req/s | MVC pinned | MVC handoff | WebFlux |
| --- | --- | --- | --- |
| 10 | 2.174 / 0.00% / 1 | 2.114 / 0.00% / 1 | 2.110 / 0.00% / 1 |
| 25 | 1.947 / 0.00% / 1 | 2.040 / 0.00% / 1 | 2.013 / 0.00% / 1 |
| 50 | 2.113 / 0.00% / 1 | 1.998 / 0.00% / 1 | 1.944 / 0.00% / 1 |
| 75 | 2.059 / 0.00% / 1 | 2.016 / 0.00% / 1 | 1.981 / 0.00% / 1 |
| 100 | 1.980 / 0.00% / 1 | 1.893 / 0.00% / 1 | 1.758 / 0.00% / 1 |
| 125 | 2.009 / 0.00% / 1 | 1.861 / 0.00% / 1 | 1.838 / 0.00% / 1 |
| 150 | 1.987 / 0.00% / 1 | 1.972 / 0.00% / 1 | 1.874 / 0.00% / 1 |
| 175 | 1.915 / 0.00% / 1 | 1.821 / 0.00% / 1 | 1.785 / 0.00% / 1 |
| 190 | 1.978 / 0.00% / 1 | 1.852 / 0.00% / 1 | 1.783 / 0.00% / 1 |
| 200 | 1.972 / 0.00% / 1 | 1.828 / 0.00% / 1 | 1.788 / 0.00% / 1 |
| 205 | 1.964 / 0.00% / 5 | 1.884 / 0.00% / 5 | 1.789 / 0.00% / 5 |
| 210 | 2.171 / 0.00% / 5 | 1.866 / 0.00% / 5 | 1.788 / 0.00% / 5 |
| 215 | 5.374 / 0.00% / 5 | 1.904 / 0.00% / 5 | 1.786 / 0.00% / 5 |
| 220 | 10.244 / 0.00% / 5 | 1.912 / 0.00% / 5 | 1.799 / 0.00% / 5 |
| 225 | 15.501 / 0.00% / 5 | 1.868 / 0.00% / 5 | 1.788 / 0.00% / 5 |
| 230 | 19.565 / 0.00% / 5 | 1.942 / 0.00% / 5 | 1.789 / 0.00% / 5 |
| 250 | 21.704 / 4.87% / 1 | 1.924 / 0.00% / 1 | 1.777 / 0.00% / 1 |
| 260 | 21.036 / 9.30% / 5 | 2.066 / 0.00% / 5 | 1.778 / 0.00% / 5 |
| 275 | 22.164 / 17.30% / 5 | 2.252 / 0.00% / 5 | 1.771 / 0.00% / 5 |
| 285 | 21.634 / 18.52% / 5 | 2.315 / 0.00% / 5 | 1.774 / 0.00% / 5 |
| 300 | 21.440 / 21.48% / 1 | 2.343 / 0.00% / 1 | 1.754 / 0.00% / 1 |
| 350 | 21.502 / 30.16% / 1 | 2.564 / 0.00% / 1 | 1.740 / 0.00% / 1 |
| 400 | 21.565 / 39.62% / 1 | 2.893 / 0.00% / 1 | 1.731 / 0.00% / 1 |
| 500 | 21.389 / 51.11% / 1 | 5.937 / 0.00% / 1 | 1.720 / 0.00% / 1 |
| 650 | 21.463 / 61.73% / 1 | 42.539† / 15.01% / 1 | 1.705 / 0.00% / 1 |

#### W1

| Offered req/s | MVC pinned | MVC handoff | WebFlux |
| --- | --- | --- | --- |
| 10 | 2.327 / 0.00% / 1 | 2.302 / 0.00% / 1 | 2.325 / 0.00% / 1 |
| 25 | 2.213 / 0.00% / 1 | 2.206 / 0.00% / 1 | 2.180 / 0.00% / 1 |
| 50 | 2.143 / 0.00% / 1 | 2.099 / 0.00% / 1 | 2.092 / 0.00% / 1 |
| 75 | 2.023 / 0.00% / 1 | 2.024 / 0.00% / 1 | 2.015 / 0.00% / 1 |
| 100 | 2.008 / 0.00% / 1 | 2.012 / 0.00% / 1 | 1.998 / 0.00% / 1 |
| 125 | 2.001 / 0.00% / 1 | 2.018 / 0.00% / 1 | 1.988 / 0.00% / 1 |
| 150 | 2.007 / 0.00% / 1 | 2.056 / 0.00% / 1 | 1.981 / 0.00% / 1 |
| 175 | 2.046 / 0.00% / 1 | 2.142 / 0.00% / 1 | 1.976 / 0.00% / 1 |
| 190 | 2.133 / 0.00% / 5 | 2.203 / 0.00% / 5 | 1.976 / 0.00% / 5 |
| 195 | – | 2.325 / 0.00% / 5 | 1.974 / 0.00% / 5 |
| 200 | 9.464 / 0.00% / 5 | 2.271 / 0.00% / 5 | 1.975 / 0.00% / 5 |
| 205 | – | 2.502 / 0.00% / 5 | 1.974 / 0.00% / 5 |
| 210 | 18.779 / 0.01% / 5 | 2.569 / 0.00% / 5 | 1.974 / 0.00% / 5 |
| 215 | – | 2.672 / 0.00% / 5 | 1.973 / 0.00% / 5 |
| 220 | 22.940 / 2.92% / 5 | 2.770 / 0.00% / 5 | 1.972 / 0.00% / 5 |
| 225 | 23.294 / 5.74% / 1 | 3.201 / 0.00% / 1 | 1.974 / 0.00% / 1 |
| 250 | 23.370 / 15.44% / 1 | 4.887 / 0.00% / 1 | 1.972 / 0.00% / 1 |
| 300 | 23.353 / 29.53% / 1 | 7.186 / 0.00% / 1 | 1.971 / 0.00% / 1 |
| 350 | 23.505 / 39.68% / 1 | 8.905 / 0.00% / 1 | 1.969 / 0.00% / 1 |
| 400 | 23.466 / 47.21% / 1 | 9.911 / 0.00% / 1 | 1.966 / 0.00% / 1 |
| 500 | 23.527 / 57.83% / 1 | 56.738† / 32.43% / 1 | 1.964 / 0.00% / 1 |
| 650 | 23.664 / 67.77% / 1 | 58.258† / 68.78% / 1 | 1.987 / 0.00% / 1 |

#### W2

| Offered req/s | MVC pinned | MVC handoff | WebFlux |
| --- | --- | --- | --- |
| 10 | 2.344 / 0.00% / 1 | 2.343 / 0.00% / 1 | 2.328 / 0.00% / 1 |
| 25 | 2.272 / 0.00% / 1 | 2.255 / 0.00% / 1 | 2.187 / 0.00% / 1 |
| 50 | 2.144 / 0.00% / 1 | 2.153 / 0.00% / 1 | 2.076 / 0.00% / 1 |
| 75 | 2.037 / 0.00% / 1 | 2.062 / 0.00% / 1 | 2.015 / 0.00% / 1 |
| 100 | 2.043 / 0.00% / 1 | 2.128 / 0.00% / 1 | 1.997 / 0.00% / 1 |
| 120 | 2.142 / 0.00% / 5 | 2.355 / 0.00% / 5 | 1.989 / 0.00% / 5 |
| 125 | 2.258 / 0.00% / 5 | 2.510 / 0.00% / 5 | 1.987 / 0.00% / 5 |
| 130 | 2.438 / 0.00% / 5 | 2.679 / 0.00% / 5 | 1.986 / 0.00% / 5 |
| 135 | 2.813 / 0.00% / 5 | 2.878 / 0.00% / 5 | 1.985 / 0.00% / 5 |
| 140 | 6.047 / 0.00% / 5 | 3.178 / 0.00% / 5 | 1.984 / 0.00% / 5 |
| 145 | 12.097 / 0.00% / 5 | 3.606 / 0.00% / 5 | 1.982 / 0.00% / 5 |
| 150 | 18.460 / 0.00% / 5 | 3.929 / 0.00% / 5 | 1.981 / 0.00% / 5 |
| 155 | 24.592 / 0.00% / 5 | 4.376 / 0.00% / 5 | 1.980 / 0.00% / 5 |
| 175 | 32.084 / 8.38% / 1 | 7.259 / 0.00% / 1 | 1.978 / 0.00% / 1 |
| 190 | 32.206 / 15.84% / 1 | 9.468 / 0.00% / 1 | 1.975 / 0.00% / 1 |
| 200 | 32.394 / 20.02% / 1 | 10.445 / 0.00% / 1 | 1.974 / 0.00% / 1 |
| 210 | 32.290 / 23.82% / 1 | 10.790 / 0.00% / 1 | 1.974 / 0.00% / 1 |
| 225 | 32.195 / 28.60% / 1 | 11.941 / 0.02% / 1 | 1.973 / 0.00% / 1 |
| 250 | 32.175 / 35.87% / 1 | 15.994 / 0.00% / 1 | 1.971 / 0.00% / 1 |
| 300 | 32.601 / 46.72% / 1 | 18.529 / 0.00% / 1 | 1.971 / 0.00% / 1 |
| 350 | 32.424 / 54.25% / 1 | 49.598 / 10.06% / 1 | 1.970 / 0.00% / 1 |
| 400 | 32.820 / 60.41% / 1 | 47.150† / 16.26% / 1 | 1.972 / 0.00% / 1 |
| 500 | 32.907 / 68.29% / 1 | 53.391† / 22.75% / 1 | 1.966 / 0.00% / 1 |
| 650 | 33.011 / 75.66% / 1 | 59.793† / 71.54% / 1 | 1.987 / 0.00% / 1 |

### 4.4 Threshold, mechanism and W1 time blocks

At the sampled points the original MVC/WebFlux p99 ratio rises from 3.01 at 215 req/s
to 5.70 at 220 for W0, and from 3.05 at 140 to 6.10 at 145 for W2; these four
points had no observed main-phase client failures. For W1, 200 gives 4.79 and 210 gives
9.51, but pinned MVC had 26 reset/EOF observations at 210 despite zero observed admission
rejects. At W1/220, four of five eligible pinned MVC runs showed admission rejections
(5,646 on the server counters in the main window). These comparisons do not give an
exact continuous crossing. The classical
`T/E[S]` is a nominal worker-pool capacity, not a p99 threshold.

W2 pinned at 125 req/s, same validated client cohort: 112,503 successes; mean 2.142826 s,
pooled p99 2.261 s, max 2.566 s and zero above 30 or 45 s. Direct worker residency was
about 2.138 s per server completion (approximately 187 req/s nominal capacity at T=400).
The historical 2.67 s value is not the measured client mean. In the within-MVC comparison,
residency per server completion decreased from about 2,084 to 32 ms at W1/210
and from about 2,900 to 32 ms at W2/150. WebFlux has no identical residency metric.

The 15 original late-block observations at 195/205/215 were confirmed as W1 from plan flags
and workload-tagged counters. They completed about 137 requests/s with the queue full; the
cause of the timing shift is unresolved. The 12 interleaved controls are separate. Do not
join the two blocks into one curve or substitute one for the other. The source includes
fixed-order sampling, unpaired legacy test output and limited repetitions; do not treat a
legacy p-value or a single-run bootstrap interval as confirmatory evidence.

### 4.5 Worker-pool sweep and additional probes

Pool sweeps use pinned MVC with T=200/400/800 and queue 4,000; this keeps the absolute
queue fixed, not the queue-to-worker ratio. Cells at W0, T=800, 415 and 435 req/s had one
transport-limited repeat each; ordinary results at those rates use only their validated
repetitions.

#### Pool sweep

| Workload | Pool | Tokens | Arm | Offered req/s | Runs | Starts | Validated | Mean run p99 (s) | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W0 | 200 | 150 | async-pinned | 100 | 3 | 54002 | 54002 | 1.997 | measured |
| W0 | 200 | 150 | async-pinned | 105 | 3 | 56701 | 56701 | 5.197 | measured |
| W0 | 200 | 150 | async-pinned | 110 | 3 | 59402 | 59402 | 13.820 | measured |
| W0 | 200 | 150 | async-pinned | 115 | 3 | 62102 | 62102 | 23.148 | measured |
| W0 | 200 | 150 | async-pinned | 120 | 3 | 64800 | 64800 | 31.737 | measured |
| W0 | 400 | 150 | async-pinned | 195 | 3 | 105300 | 105300 | 1.967 | measured |
| W0 | 400 | 150 | async-pinned | 205 | 3 | 110703 | 110703 | 1.966 | measured |
| W0 | 400 | 150 | async-pinned | 215 | 3 | 116101 | 116101 | 5.369 | measured |
| W0 | 400 | 150 | async-pinned | 230 | 3 | 124202 | 124202 | 19.743 | measured |
| W0 | 400 | 150 | async-pinned | 240 | 3 | 129602 | 126082 | 21.642 | measured |
| W0 | 800 | 150 | async-pinned | 390 | 3 | 210602 | 210602 | 10.540 | measured |
| W0 | 800 | 150 | async-pinned | 415 | 2 | 149402 | 149402 | 10.110 | 2 of 3 valid; 1 transport-limited |
| W0 | 800 | 150 | async-pinned | 435 | 2 | 156601 | 155166 | 11.859 | 2 of 3 valid; 1 transport-limited |
| W0 | 800 | 150 | async-pinned | 455 | 3 | 245702 | 236162 | 11.676 | measured |
| W0 | 800 | 150 | async-pinned | 480 | 3 | 259202 | 242740 | 11.412 | measured |
| W1 | 200 | 150 | async-pinned | 90 | 3 | 48601 | 48601 | 2.006 | measured |
| W1 | 200 | 150 | async-pinned | 95 | 3 | 51302 | 51302 | 2.003 | measured |
| W1 | 200 | 150 | async-pinned | 100 | 3 | 54003 | 54003 | 2.004 | measured |
| W1 | 200 | 150 | async-pinned | 105 | 3 | 56701 | 56701 | 7.102 | measured |
| W1 | 200 | 150 | async-pinned | 110 | 3 | 59403 | 59403 | 15.866 | measured |
| W1 | 400 | 150 | async-pinned | 180 | 3 | 97202 | 87429 | 31.826 | measured |
| W1 | 400 | 150 | async-pinned | 190 | 3 | 102603 | 102603 | 2.134 | measured |
| W1 | 400 | 150 | async-pinned | 200 | 3 | 108003 | 108003 | 9.405 | measured |
| W1 | 400 | 150 | async-pinned | 210 | 3 | 113402 | 113382 | 18.263 | measured |
| W1 | 400 | 150 | async-pinned | 220 | 3 | 118802 | 87062 | 32.025 | measured |
| W1 | 800 | 150 | async-pinned | 150 | 3 | 81001 | 81001 | 4.050 | measured |
| W1 | 800 | 150 | async-pinned | 160 | 3 | 86401 | 86401 | 15.346 | measured |
| W1 | 800 | 150 | async-pinned | 170 | 3 | 91802 | 91802 | 26.545 | measured |
| W1 | 800 | 150 | async-pinned | 180 | 3 | 97203 | 93992 | 32.193 | measured |
| W1 | 800 | 150 | async-pinned | 190 | 3 | 102602 | 94046 | 32.461 | measured |
| W1 | 800 | 150 | async-pinned | 200 | 3 | 108003 | 94037 | 32.508 | measured |
| W1 | 800 | 150 | async-pinned | 250 | 3 | 135000 | 93809 | 32.837 | measured |
| W2 | 200 | 150 | async-pinned | 60 | 3 | 32402 | 32402 | 2.095 | measured |
| W2 | 200 | 150 | async-pinned | 65 | 3 | 35102 | 35102 | 2.075 | measured |
| W2 | 200 | 150 | async-pinned | 70 | 3 | 37802 | 37802 | 2.048 | measured |
| W2 | 200 | 150 | async-pinned | 75 | 3 | 40503 | 40503 | 2.032 | measured |
| W2 | 200 | 150 | async-pinned | 80 | 3 | 43202 | 43202 | 2.028 | measured |
| W2 | 400 | 150 | async-pinned | 125 | 3 | 67502 | 67502 | 2.263 | measured |
| W2 | 400 | 150 | async-pinned | 130 | 3 | 70201 | 70201 | 2.434 | measured |
| W2 | 400 | 150 | async-pinned | 140 | 3 | 75600 | 75600 | 6.036 | measured |
| W2 | 400 | 150 | async-pinned | 145 | 3 | 78301 | 78301 | 12.158 | measured |
| W2 | 400 | 150 | async-pinned | 150 | 3 | 81003 | 81003 | 18.114 | measured |
| W2 | 800 | 150 | async-pinned | 250 | 3 | 134999 | 71935 | 45.010 | measured |
| W2 | 800 | 150 | async-pinned | 260 | 3 | 140402 | 71870 | 45.046 | measured |
| W2 | 800 | 150 | async-pinned | 275 | 3 | 148503 | 71914 | 45.032 | measured |
| W2 | 800 | 150 | async-pinned | 290 | 3 | 156605 | 71662 | 45.296 | measured |
| W2 | 800 | 150 | async-pinned | 305 | 3 | 164703 | 71657 | 45.236 | measured |

#### Output-length probe

| Workload | Pool | Tokens | Arm | Offered req/s | Runs | Starts | Validated | Mean run p99 (s) | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W1 | 400 | 64 | async-pinned | 100 | 1 | 18000 | 18000 | 0.986 | measured |
| W1 | 400 | 64 | async-pinned | 200 | 1 | 36000 | 36000 | 0.948 | measured |
| W1 | 400 | 64 | async-pinned | 400 | 1 | 72001 | 72001 | 0.974 | measured |
| W1 | 400 | 64 | reactive | 100 | 1 | 18001 | 18001 | 0.985 | measured |
| W1 | 400 | 64 | reactive | 200 | 1 | 36001 | 36001 | 0.945 | measured |
| W1 | 400 | 64 | reactive | 400 | 1 | 72001 | 72001 | 0.934 | measured |
| W1 | 400 | 150 | async-pinned | 100 | 1 | 18000 | 18000 | 2.008 | measured |
| W1 | 400 | 150 | async-pinned | 200 | 1 | 36001 | 36001 | 9.300 | measured |
| W1 | 400 | 150 | async-pinned | 400 | 1 | 72000 | 38006 | 23.466 | measured |
| W1 | 400 | 150 | reactive | 100 | 1 | 18001 | 18001 | 1.998 | measured |
| W1 | 400 | 150 | reactive | 200 | 1 | 36001 | 36001 | 1.975 | measured |
| W1 | 400 | 150 | reactive | 400 | 1 | 72001 | 72001 | 1.966 | measured |
| W1 | 400 | 400 | async-pinned | 100 | 1 | 18000 | 18000 | 53.011 | measured |
| W1 | 400 | 400 | async-pinned | 200 | 1 | 36001 | 18000 | 57.413 | measured |
| W1 | 400 | 400 | async-pinned | 400 | 1 | 72000 | 17600 | 58.814 | measured |
| W1 | 400 | 400 | reactive | 100 | 1 | 18001 | 18001 | 4.999 | measured |
| W1 | 400 | 400 | reactive | 200 | 1 | 36001 | 36001 | 4.974 | measured |
| W1 | 400 | 400 | reactive | 400 | 0 | – | – | – | No eligible run; transport-limited |

The initial 400-token WebFlux attempt at 400 req/s recorded 70,936 main-phase
starts and 34,885 transport errors. Starts and p99 in the table are for eligible
runs only, so the dashes are not zero requests or zero latency.

#### Buffered probe

| Workload | Pool | Tokens | Arm | Offered req/s | Runs | Starts | Validated | Mean run p99 (s) | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W1 | 400 | 150 | async-pinned | 100 | 3 | 54002 | 54002 | 2.046 | measured |
| W1 | 400 | 150 | async-pinned | 200 | 3 | 108004 | 95408 | 28.755 | measured |
| W1 | 400 | 150 | async-pinned | 400 | 3 | 216003 | 95438 | 28.906 | measured |
| W1 | 400 | 150 | reactive | 100 | 3 | 54002 | 54002 | 2.010 | measured |
| W1 | 400 | 150 | reactive | 200 | 3 | 108001 | 108001 | 1.977 | measured |
| W1 | 400 | 150 | reactive | 400 | 3 | 216002 | 216002 | 1.969 | measured |


### 4.6 Transport diagnostics and real-model integration

Transport-limited cells can provide diagnostic times among validated successes, but not a
claim that offered load was sustained. See §4.3 for the six retained primary diagnostics.
For example, at 650 req/s handoff W0 returned 98,236 validated responses of 115,583 starts
(p99 42.54 s among successes); handoff W2 returned 32,834 of 115,357 (59.793 s).
Report HTTP failures separately from connect/timeouts and from reset/EOF. Never treat a
transport failure as a server rejection.

The 11 legacy-framing live probes and the six handoff integration probes used local
Qwen3.5-4B-MLX-4bit, digest `aa8bf060a9e5f9c1`, MLX-LM 0.32.2, MLX 0.32.5 and
Transformers 5.26.0. The handoff runs observed 724 starts: 720 well-framed but
completion-indeterminate, four incomplete HTTP 200 responses and zero transport errors.
The earlier live criterion is weaker than a verified provider finish signal. Do not claim a
matched three-arm live p99 or verified stream success from those probes.

### 4.7 Worker residency and token delivery diagnostics

These [separate diagnostics](performance/k6/workloads/ai-stream-summarize/diagnostics/README.md)
use the calibrated 150-token mock, pinned MVC, SSE and a fixed 4,000-task queue.
Each block holds the offered rate fixed and reverses the preceding block's pool order.
Rates count validated client finishes in the 180 s main window. Residency uses server
counter deltas between in-window scrapes. Each run has equal weight.

| Workload and offer | Paired blocks | Mean residency, 400 → 800 workers | Finishes/s, 400 → 800 | Change |
| --- | ---: | ---: | ---: | ---: |
| W1, 200/s | 2 | 2.020 → 4.780 s | 195.22 → 162.24 | −16.9% |
| W2, 250/s | 3 | 2.619 → 6.655 s | 150.98 → 116.88 | −22.6% |

Residency more than doubled in both cases. W1 has no lookup. In a separate fixed-order
W1 comparison at 800 workers, changing only the Spring AI delivery scheduler from
bounded-elastic to inline raised finishes from 161.61 to 197.78/s. Cumulative callback
lateness fell from 2.859 to 0.061 s per sampled stream with similar requested delays.
Timer threads contended while submitting earlier tokens, delaying later callbacks.
The intervention also changes queueing and thread switches, so the monitor's individual
contribution is unknown.

At 800 concurrent synthetic streams, the same scheduler change reduced mean duration
from 4.013 to 2.256 s with Spring AI 1.0.1 and its declared dependencies. Reactor alone
showed the effect on 3.6.8 and 3.7.6. This identifies a scheduling bottleneck under the
tested conditions. It does not establish a general framework defect or the cause in W2.
Both off-host generator controls at 400 workers failed transport validation, leaving
the effect of colocation unresolved.

For the primary W2 grid, carrying 2.138 s at 125/s to the 140–145/s bracket gives
187.1/s, 38.1% above the observed 135.5/s. Using 2.891 s from that bracket gives
138.4/s retrospectively. A separate 125 versus 150/s comparison at 400 workers
gave 2.036 versus 2.671 s, with 146.85 finishes/s at 150. Across complete streams
through drain, residency grew by 632.44 ms while successful lookup joins grew by
0.165 ms. The extrapolation error measures sensitivity to the residency assumption.
It cannot be attributed to the lookup.

## 5. Maintenance rules

Use the verification scope in [`README.md`](README.md#choose-verification-for-the-change):

1. When `@Test` methods are added or removed, recount the affected service pairs and update §1.1 and totals. Keep each pair within 5%.
2. For code/test changes, verify affected module coverage at or above 0.90 for both line and branch. Run all modules for shared-runtime changes or full FE sign-off.
3. When Cucumber scenarios change, recount source feature files and update §1.2. Run affected behavior on both stacks; shared harness, profiles, gateway/auth, or cross-service contract changes and full sign-off require the full suite and Cucumber coverage on both stacks.
4. If a benchmark is rerun, replace the affected table with the complete new grid and record its effective methodology in §2 or §4.
5. Never pool rows produced with different topologies, load-tool transports, calibrations, backends, token counts, or prompt variants.
6. Keep failed-request latency separate from successful latency, report dropped arrivals, and use per-run tail latency for confidence and significance analysis.
