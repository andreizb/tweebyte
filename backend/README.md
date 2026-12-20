# Backend

The backend implements one microservice API twice:

- `async/` uses Spring Web, JPA/Hibernate, blocking clients, and bounded executors.
- `reactive/` uses Spring WebFlux, R2DBC, Reactor, and non-blocking clients.

Each stack contains `gateway-service`, `user-service`, `tweet-service`, and `interaction-service`. Ports, data ownership, inter-service flow, security, profiles, and cross-stack invariants belong in [`../ARCHITECTURE.md`](../ARCHITECTURE.md).

## Module layout

Service modules follow the same package structure under `ro.tweebyte.<service>`:

```text
controller -> service -> repository
```

Supporting packages contain entities, DTOs, MapStruct mappers, configuration, exceptions, inter-service clients, and utilities. Database schemas are owned by service-local Flyway migrations under `src/main/resources/db/migration/`; application code validates or consumes those schemas rather than creating an alternative schema path.

## Build and test

Run Maven from an individual module because the repository has no root reactor POM:

```bash
cd backend/async/user-service
./mvnw verify

cd ../../reactive/tweet-service
./mvnw test

# One test class or method.
./mvnw test -Dtest=TweetControllerTests
./mvnw test -Dtest=TweetControllerTests#testName
```

Use JDK 25. From the repository root, the unit coverage gate across all eight modules is:

```bash
./testing/functional-equivalence/coverage-gate.sh unit
```

## Configuration

Base `application.properties` is the production/default configuration. `application-benchmark.properties` is the benchmark overlay; there is intentionally no `application-prod.properties`. Topology, secrets, and per-run tuning may come from environment variables, while feature enablement is profile-owned.

Start services through the repository dispatcher so URLs, databases, caches, Vault, TLS, and profiles are wired consistently:

```bash
./run.sh runtime up async prod
./run.sh runtime up reactive benchmark
./run.sh local up async benchmark all
```

The MVC/JPA stack has an opt-in `loom` profile. It keeps the same routes,
schemas, executor sizes, queues, and stream rejection policies. Tomcat and the
blocking I/O and stream workers use virtual threads. The image processing CPU
pool continues to use platform threads. For example:

```bash
ASYNC_ADDITIONAL_PROFILES=loom ./run.sh runtime up async benchmark
```

Record `loom` in the run receipt for comparisons with the default MVC/JPA stack.

The `jooq` stack uses the reactive gateway, API, repository declarations and
entity mapping, and executes all three data services' SQL with jOOQ over the
existing PostgreSQL R2DBC pool. The jOOQ client and transaction manager share
one connection factory. The stock `reactive` stack still uses its Spring Data
R2DBC executor. Both use the same service Flyway migrations.

```bash
./run.sh runtime up jooq prod
./testing/functional-equivalence/mvnw -f testing/functional-equivalence/pom.xml verify -Pjooq
./backend/reactive/jooq-persistence/run-postgres-check.sh
```

The k6 workload wrappers accept `--stack jooq` with `TOPOLOGY=all-docker`.
They use the same workload seeders and record the selected stack in the run
metadata. The AI smoke profile can print the planned commands.

The `quarkus`, `micronaut`, `hibernate-stage`, and `hibernate-mutiny` stacks
run the reactive gateway and all three Tweebyte data services. They share the
WebFlux controllers, business logic, Flyway migrations, and transaction
boundaries. A profile selects the engine that runs application SQL.

| Stack | Persistence and application runtime |
| --- | --- |
| `quarkus` | Each data-service process starts a Quarkus CDI runtime. Its reactive PostgreSQL pool executes SQL for the in-process WebFlux service. |
| `micronaut` | The Micronaut application context owns the R2DBC pool. Generated Micronaut Data repositories handle the selected primary-key reads. Other queries and transaction-scoped reads use the session from that same pool. |
| `hibernate-stage` | Hibernate Reactive Stage executes native SQL and owns each transaction in its session. |
| `hibernate-mutiny` | The same Hibernate Reactive provider uses the Mutiny public API for execution and transactions. |

The provider bridge delivers materialized results to the existing repositories.
Its cancellation checks cover transaction and pool lifecycle. Streaming database
backpressure requires a separate measurement with a supported stream API.

```bash
./run.sh runtime up hibernate-stage prod
./testing/functional-equivalence/mvnw -f testing/functional-equivalence/pom.xml verify -Phibernate-stage
./backend/reactive/verify-provider-modules.sh
TOPOLOGY=all-docker ./testing/performance/k6/workloads/http-fanout-get-tweet/run.sh smoke --stack hibernate-stage
```

The PostgreSQL qualification script creates and removes an isolated TLS
database fixture. The k6 smoke exercises the same seeded HTTP workload as the
existing fan-out benchmark with a shorter input and measurement window.

```bash
AI_DRY_RUN=1 TOPOLOGY=all-docker \
  ./testing/performance/k6/workloads/ai-stream-summarize/run.sh smoke --stack jooq
```

See [`../deployment/README.md`](../deployment/README.md) for runtime commands, [`../testing/README.md`](../testing/README.md) for test surfaces, [`../SECURITY.md`](../SECURITY.md) for the security boundary, and [`../AGENTS.md`](../AGENTS.md) for coding-agent guardrails.

## Configuration and feature gating

Features are gated by **Spring profile, never by env-var defaults.** There are two distinct uses of `${...}` placeholders, and only the first is allowed:

- **Topology / secrets / tuning (env-injected — keep):** *where* to connect and *what* the per-run values are — `DB_HOST`/`DB_PORT`, `*_SERVICE_URL`, `CACHE_HOST`/`CACHE_PORT`, `SERVER_PORT`, `VAULT_URI`/`VAULT_TOKEN`, `KEYCLOAK_BASE_URI`, `OTLP_TRACES_ENDPOINT`, and the `AI_MOCK_*` / `LIVE_LLM_*` / `GATEWAY_RATE_LIMIT_*` knobs. These are deployment wiring and per-experiment parameters, set by compose / `run.sh`.
- **Feature on/off (profile-gated — NOT env):** whether a prod-grade capability (TLS/mTLS, tracing, resilience filters, access logs, Swagger, security auto-config) is active.

The mechanism: the literal **ON** value lives in base `application.properties` (prod/default runtime; also the base beneath functional-equivalence). The benchmark overlay `application-benchmark.properties` flips it literally **OFF**. Unit tests shadow base via `src/test/resources` and default features off unless leaving one off would drop coverage. So never write `feature.enabled=${SOMETHING:true}` to gate a feature — write `feature.enabled=true` in base and `feature.enabled=false` in the benchmark overlay. Benchmark neutrality comes from the overlay, not from an operator remembering to flip an env var. Both stacks carry the identical knob name and value.

## Media model (user-service)

Media lives entirely in **user-service** as a content-addressed store (`media_assets`, owned by the user-service Flyway baseline migration). An asset's id is `UUID.nameUUIDFromBytes(bytes)` and its `checksum` (CRC32, `BIGINT`, `uq_media_assets_checksum` UNIQUE) is the dedup key, so re-storing identical bytes returns the existing row. `MediaController` is mounted at `/media` (reached through the gateway at `/user-service/media`, JWT-protected; k6 benchmarks hit the service directly on 9091, bypassing the gateway). Endpoints:

- `POST /media` — **pure upload**. Multipart `file`; stores the bytes as-is (`source_media_id` NULL, `access_hash` NULL, content-type from the part; accepts anything). Returns `{id}`. Not a benchmark hot path — this is how product flows and seeders create the originals previews derive from.
- `POST /media/{id}/preview` — **CPU image-preview workload**. Takes only `{id}` + the gate password (no content type from the client). Loads original `{id}`'s bytes and dispatches on the **stored original's** content type (the `derivePreview` switch; `resolveAsset` supplies the asset cache → DB), then runs the unchanged CPU pipeline (toRGB → 3× gaussian blur → sobel → resize 256×256 → JPEG 0.8), content-addresses the result, and stores it as a derived asset with `source_media_id={id}` plus a **bcrypt** `access_hash` of the required password. Returns `{id}` (the preview). bcrypt runs ONLY on the genuine content-addressed INSERT (the store factory fires on a cache+DB miss), so re-previewing the same seeded source is a pure-CPU cache hit after warmup — no bcrypt, no DB write. **Per-content-type dispatch:** only `image/*` has a registered pipeline today; any other stored content type hits the default branch → `UnsupportedMediaTypeException` → **415** (add a `case` + handler method to extend to a new media type). 404 if the source is missing; **500** only when an `image/*` source carries undecodable bytes (`ImageIO.read` → null).
- `POST /media/{id}/reveal` — bcrypt-verifies the password against the preview's `access_hash`, then streams the **stored original** (via `source_media_id`) — the pipeline is one-way, so reveal returns the original, not a reversal. 403 on mismatch, 404 if `{id}` is not a gated preview. Not a benchmark path.
- `GET /media/{id}` — **blocking file-download workload**. Streams the resident bytes through a 64 KiB-chunk / 6.25 MB/s `LockSupport.parkNanos` throttle (the one sanctioned artificial-latency knob). 206 with a `Content-Range`, 404 if absent.
- `GET /media/{id}/exists` → `{exists}`; `DELETE /media/cache` flushes the in-JVM cache (204).

Media is reachable from four reference sources — `users.profile_picture_id` (in-DB FK, `ON DELETE SET NULL`), `tweets.media_ids` (tweet-service), `replies`/`retweets.media_ids` (interaction-service), and the transitive `media_assets.source_media_id` edge (a surviving preview pins its original). `StaleMediaCleanupService` unions all four (plus the permanent all-zeros default-avatar sentinel) before deleting; it fails closed and is disabled under `app.cleanup.enabled=false` in the benchmark profile.

## Libraries and client patterns

- **Java 25**, **Spring Boot 4.2.0** and **Spring Cloud 2026.0.0** (all services and both gateways)
- **JWT**: tokens are issued by a dev-mode **Keycloak** realm. The gateways validate them against the realm JWKS via Auth0 java-jwt (v4.3.0) + jwks-rsa (v0.22.1, cached `JwkProvider` keyed by `kid`) and ownership-gate at the edge in `JwtTokenValidationFilter`. Services trust tokens on the direct east-west path — there is no server-side JWT filter; where a service needs the caller identity it decodes the `user_id` claim from the bearer (unsigned decode, signing-agnostic).
- **Servlet interaction CSRF**. Deploy the async gateway, user and tweet clients together with interaction-service. Outside the isolated benchmark profile, Spring checks each unsafe method. The gateway strips incoming cookies and the external X-XSRF-TOKEN header and sends a fresh matching XSRF-TOKEN cookie and X-XSRF-TOKEN header for interaction writes. The two internal JSON lookup clients supply the same pair. Only registered stateless calls can use it. Browser sessions retain Spring's session token checks. The pair is a CSRF control only. Keep data services private and expose the gateway for JWT and ownership validation. No frontend or extra network round trip is required.
- **MapStruct** (v1.6.3) for entity↔DTO mapping
- **Lombok** for boilerplate reduction (`@Data`, `@Builder`)
- **Redis** for service caches (followed-id feed fallback in tweet-service; following/followed, recommendations, popular-users, popular-hashtags, user-summary in interaction-service). Containers use `redis:6379`; the host-published port is `localhost:63790`. Under `all-docker`, benchmark interaction-service traffic connects direct to `redis:6379`; host applications under `native-local` or `local-app` use `localhost:63790`; the toxiproxy Redis proxy on `26379` stays defined-but-idle for future fault-injection (opt in by exporting `INTERACTION_CACHE_HOST=toxiproxy INTERACTION_CACHE_PORT=26379`).
- Inter-service communication via per-service client classes (`UserClient`, `InteractionClient`, `TweetClient`). Async uses Spring `RestClient`; reactive uses `WebClient`.
