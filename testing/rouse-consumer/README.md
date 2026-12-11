# Public PostgreSQL consumer contract

This directory is a framework-neutral PostgreSQL fixture and real contract suite. It contains no Rouse source, private documentation, coordinates, artifacts, or compatibility claims. Its default `reference-jdbc` provider is an executable JDBC client for validating this public fixture only; it is not evidence about Rouse.

## Run the public fixture

```bash
./testing/rouse-consumer/run-contract.sh
```

The runner starts an ephemeral PostgreSQL 16.4 container, creates an isolated table, runs the Java contract, and removes only its own container. Docker and network access for the Maven wrapper/dependencies and PostgreSQL image are needed. The suite covers repeatable bootstrap, create/read/update/delete, filtered and ordered query behavior, concurrent writes, transaction commit, and rollback after a real PostgreSQL unique-key violation.

The `native-jooq-r2dbc` profile is an independent jOOQ + R2DBC PostgreSQL reference baseline on the same fixture API and schema. Its profile pins the latest stable Java 21+ jOOQ release on the [official versions page](https://www.jooq.org/download/versions) (3.21.10; 3.22.0 was still a snapshot on 2026-11-28), R2DBC PostgreSQL 1.1.3.RELEASE, and SCRAM 3.4 overrides. Run the behavior contract with `./testing/rouse-consumer/run-contract.sh native-jooq-r2dbc`; this is not a Rouse backend.

`native-hr-stage` and `native-hr-mutiny` are independent public Hibernate Reactive references over the same `post-v1` fixture contract. They exercise Stage and Mutiny separately through the shared CRUD/query/transaction suite and seeded workload; they are not Rouse-backed. Fixture DDL uses the shared bootstrap helper before Hibernate Reactive initializes its session factory; measured CRUD/query/transaction operations use Hibernate Reactive. Their query method uses `getResultList`, which materializes the result rows. This path makes no per-read backpressure, slow-stream, or DB connection-occupancy claim. Those require a distinct stream workload with a supported cursor/stream API, controlled downstream demand and delay, active-connection instrumentation, cancellation, and lifecycle evidence. The current benchmark does not report those measurements.

## Local opt-in adapter execution

Each adapter profile is a separate local qualification request. The provider must implement the public `FixtureAdapter` API, register it through Java ServiceLoader, and return the exact selected adapter id. Build the public contract with the repository Maven wrapper and `-f testing/rouse-consumer/pom.xml -DskipTests package` if a public API JAR is needed for local provider development. Point `ROUSE_PROVIDER_CLASSPATH` to the existing provider and runtime dependencies using colon-separated absolute paths. Keep commas out of these paths because Maven uses commas to separate test classpath entries. The runner adds the existing files directly to the test JVM classpath, where framework bootstrap can discover them and their service resources.

```bash
ROUSE_PROVIDER_CLASSPATH=/existing/local/install/classes \
  ./testing/rouse-consumer/run-contract.sh spring-data-r2dbc
```

The shared fixture currently models one post table and its author/body/idempotency fields. It is a small reusable contract workload, not a replacement for Tweebyte service coverage. User, tweet, and interaction schemas, each service's migration/bootstrap path, cross-service behavior, all endpoint/API equivalence, auth, and the existing full async/reactive FE suites remain independent work. In particular, passing this post contract cannot sign off service migrations or full API equivalence.

Missing local provider paths, registrations, or required declared capabilities fail closed. Cloud has no Rouse provider available. Public reference backends can be run in Cloud; all Rouse-backed qualifications remain for the authorized Mac. Capability declarations are required metadata, not proof by themselves: retain local command output, runtime/build identity, and adapter-specific startup, transport/execution, and transaction evidence before claiming qualification.

## Distinct adapter entries

| Profile / adapter id | Required capability beyond common CRUD/query/transaction/rollback contract |
|---|---|
| `quarkus` | `quarkus-runtime` |
| `vertx-transport` | `vertx-http-transport` |
| `vertx-runtime` | `vertx-runtime` |
| `vertx-standalone` | `DEFERRED / INACTIVE by current user direction` |
| `loom` | `virtual-threads` |
| `jakarta-persistence` | `jakarta-persistence` |
| `jakarta-criteria` | `jakarta-persistence`, `criteria-query` |
| `hibernate-orm` | `hibernate-orm` |
| `hibernate-reactive-stage` | `hibernate-reactive`, `completion-stage` |
| `hibernate-reactive-mutiny` | `hibernate-reactive`, `mutiny` |
| `spring-boot-starter` | `spring-boot-autoconfiguration` |
| `spring-data-jpa` | `spring-data-jpa` |
| `spring-data-r2dbc` | `r2dbc-postgresql` |
| `micronaut-data` | `micronaut-data` |
| `r2dbc-postgresql` | `r2dbc-postgresql` |

The transport and runtime entries exercise Vert.x through the relevant host. Jakarta Persistence and Criteria have their own entries, as do Hibernate Reactive Stage and Mutiny, Spring Boot autoconfiguration, Spring Data JPA and Spring Data R2DBC. Run local qualification with JDK 25 and the local provider dependencies on the classpath. The public contract compiles to Java 21 bytecode.

Standalone Vert.x qualification is deferred. The optional reference code remains in the backlog, and the contract runner rejects both standalone modes. The Quarkus and Hibernate Reactive fixtures still exercise their own Vert.x runtime.

## Optional transversal surfaces

These checks cover features shared by multiple variants. Rouse-backed execution requires the corresponding local provider.

| Surface | Disposition |
|---|---|
| Lucene / Elasticsearch search | Tweebyte's existing search reads PostgreSQL. The public test supports SQL-backed behavior. A search-provider comparison requires separately verified indexing, query results and analyzer configuration. |
| Micrometer / OpenTelemetry / Prometheus | The public API harness exercises mock AI completion and cancellation, which trigger the service metrics. Export and scraping need a running collector and authenticated metrics endpoint. |
| Schema migration | The jOOQ service test applies and validates the actual user, tweet and interaction Flyway migrations. Local providers need their own startup and migration-ownership evidence. |
| R2DBC PostgreSQL | Stock WebFlux and jOOQ were exercised on PostgreSQL. Pool release and native buffer release are separate cancellation checks. |
| AI / Spring AI | The Cucumber harness exercises the deterministic mock AI routes on the public stacks. A local Rouse-backed AI path needs its own offline fixture. |

This contract describes public test support only and must not be presented as Rouse API or compatibility documentation.

## Optional seeded workload

The same deterministic `post-v1` create/query/update/delete workload can run for any available `FixtureAdapter` provider:

```bash
./testing/rouse-consumer/run-contract.sh native-jooq-r2dbc --benchmark
./testing/rouse-consumer/run-contract.sh native-hr-stage --benchmark
./testing/rouse-consumer/run-contract.sh native-hr-mutiny --benchmark
ROUSE_PROVIDER_CLASSPATH=/existing/local/install/classes \
  ./testing/rouse-consumer/run-contract.sh spring-data-r2dbc --benchmark
```

It uses one warm-up and five measured repetitions by default. Each repetition seeds 512 posts using a fixed seed and stable authors, payloads, and idempotency keys. Every provider executes the same filtered queries, updates, and serial deletes and checks final row counts. Timing covers the operations and excludes provider bootstrap and reset. The structured output includes throughput, pooled operation p50/p95/p99 latency, errors, and a deterministic bootstrap 95% interval across repetition throughput. Only runs marked `valid: true` that pass the test are eligible for comparison. The fixture records the JVM, OS architecture, and PostgreSQL image ID. Record the host resource limits and connection behavior separately. Use the raw `ROUSE_FIXTURE_BENCHMARK*` lines from the exact invocation and follow the [benchmark protocol](BENCHMARK-PROTOCOL.md) before interpreting differences.
