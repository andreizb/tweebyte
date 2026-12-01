# Tweebyte maintenance campaign · 2026-11-28

## Decision on the current line

**CURRENT_BLOCKED** for a fully supported repair of the public Spring Boot 3 services. The eight service POMs use Spring Boot 3.3.2, Spring Cloud 2023.0.3 and Java 21. The newest public patches in those exact lines are Boot 3.3.13 and Cloud 2023.0.6. Updating within Boot 3 reaches Boot 3.5.16 and the corresponding Cloud 2025.0 train, which are both outside open source support. Spring’s November advisories list fixes for Spring Framework 6.1 and 6.2 as Enterprise only, with supported open source fixes on Framework 7. Examples are [CVE-2026-59389](https://spring.io/security/cve-2026-59389/) and [CVE-2026-59429](https://spring.io/security/cve-2026-59429/). These examples establish patch availability, and their applicability depends on the application configuration. They are not identifications of the unpublished Trivy results. The project has no provisioned Enterprise artifacts for this campaign.

Release evidence: [Spring Boot 3.5.16 announcement and OSS end of support](https://spring.io/blog/2026/06/25/spring-boot-3-5-16-available-now/), [Spring Cloud support and version compatibility](https://spring.io/projects/spring-cloud/), [Cloud 2026.0.0 and its Boot 4.2.0 baseline](https://spring.io/blog/2026/11/20/spring-cloud-2026-0-0-has-been-released/). Cloud 2025.1.x proposals correspond to Boot 4.0/4.1, so they cannot be applied to Boot 3 as proposed. The separate migration branch targets Boot 4.2.0, Cloud 2026.0.0 and Java 25. External consumer fixture versions need separate compatibility evidence from those artifacts.

## Exact baseline

- `origin/main` resolved to `0a635c7e2d93b3747e4e7b35978185f9969bbbc1` via GitHub and `git ls-remote`. The Cloud work branch started at that commit. A dry run of a push of that branch succeeded.
- [Main CI run 45914732763](https://github.com/andreizb/tweebyte/actions/runs/45914732763) tested that exact commit. All eight Java builds and their lint and test checks passed. Frontend lint, coverage and build, functional equivalence lint (without the full integration suite), and the integrations configuration job passed.
- [Security job 140231779725](https://github.com/andreizb/tweebyte/actions/runs/45914732763/job/140231779725) failed the Trivy filesystem step after resolving its database and detecting twelve dependency manifests. The configured gate fails on fixable `HIGH` and `CRITICAL` findings. SARIF upload and SBOM generation succeeded. The Code Scanning API returned `403` to the connected identity. Individual findings and any false positives require the SARIF; we do not infer them from the exit code.
- OWASP Dependency-Check ran successfully on the same job and uploaded SARIF. Sonatype OSS Index credentials were unavailable and that analyzer was disabled. This is a coverage limitation. The established threshold is CVSS 7.
- [Sonar job 140231888932](https://github.com/andreizb/tweebyte/actions/runs/45914732763/job/140231888932) prepared coverage and completed the analysis. Sonar returned `QUALITY GATE STATUS: FAILED` and scanner exit 3. The individual measures were inaccessible. Sonar authentication worked in this run.
- The image build, signing and push matrix was skipped. [PR run 45911111849](https://github.com/andreizb/tweebyte/actions/runs/45911111849) showed the same Trivy and Sonar failure pattern with the normal build and lint checks passing.
- GitHub returned 64 open Dependabot PRs at inventory time. Five remote heads without open PRs are candidates for the detailed inventory, including a Spring Cloud proposal that must be reviewed together with the selected Boot release train. Counts, resolved versions, supersessions and validation commands are tracked separately as the port progresses.

This is a baseline checkpoint. No branch result or adapter qualification follows from the green checks on `main`.

## Migration evidence

- Migration branch `codex/tweebyte-java25-boot4-rouse` and [draft PR #67](https://github.com/andreizb/tweebyte/pull/67). The JVM build used Temurin 25.0.5.1+2. The eight services use Boot 4.2.0 and Cloud 2026.0.0. The Rouse profiles are separate and require an existing local provider.
- All eight service Maven `verify` runs passed locally, including the existing JaCoCo and static checks. Both stack references still use the same service schemas. The differences in test counts are below 5% for every pair.

| Service | MVC/JPA tests | MVC/JPA line / branch | WebFlux/R2DBC tests | WebFlux/R2DBC line / branch |
|---|---:|---:|---:|---:|
| Gateway | 60 | 98.07% / 95.35% | 60 | 96.08% / 93.55% |
| User | 302 | 94.34% / 95.88% | 304 | 94.01% / 90.68% |
| Tweet | 406 | 97.84% / 93.24% | 403 | 97.97% / 92.86% |
| Interaction | 452 | 98.54% / 96.28% | 450 | 97.63% / 92.46% |

- The Angular 22.3 / NgRx 22 frontend passed clean install, lint, production build, `npm audit`, and 358 tests. Branch coverage was 91.68%. The Dockerfile test initially hit a Cloud CA trust issue. With session CA trust it reached ESLint and found that `.dockerignore` excluded a required TypeScript project. With the corrected context and transient Cloud CA, the Docker build passed lint, tests and the production build.
- [The first draft run](https://github.com/andreizb/tweebyte/actions/runs/46173715832) passed the four reactive jobs, async gateway and interaction, frontend, equivalence lint, and the jOOQ PostgreSQL and service package job. Async user failed a Checkstyle rule and async tweet failed updated static checks. Their local regressions were corrected and both passed local `verify`. Downstream Security and Sonar skipped on that first draft run.
- Local Trivy 0.76.2 scanned source snapshots with the same fixable `HIGH`/`CRITICAL` settings and database. The baseline had 340 findings across 69 advisory IDs. A first migration snapshot had 9 findings across three IDs, from Guava, SCRAM and a fixture JDBC driver. A second snapshot identified SCRAM in the native Micronaut fixture. The dependency pins address those findings and require a final snapshot scan. These counts describe the local scanner runs, with some Maven version resolution warnings. They do not replace GitHub's SARIF evidence.
- Both jOOQ PostgreSQL integration tests passed on the actual user, tweet and interaction Flyway migrations. They verify CRUD, SQL binding and rollback, including duplicate key error translation. A slow demand probe delivered one requested row and observed one acquired connection during the pause and zero after cancellation and the separate per-read probes. This was a behavior check on one native configuration.
- Separate native probes passed for Quarkus JVM (4 tests), Micronaut Data R2DBC (3 tests before its SCRAM override), Jakarta Persistence/Criteria, Hibernate Reactive Stage, and Hibernate Reactive Mutiny. Quarkus native image, real Rouse adapter qualification, and the Rouse benchmark comparison require their own evidence. [Benchmark protocol](rouse-consumer/BENCHMARK-PROTOCOL.md).
- The standard async functional equivalence entry point reached Docker Compose and failed on Cloud storage during the build. A smaller Compose retry reached Maven wrapper bootstrap inside the build container and received a connection refusal. A further session-only experiment used locally packaged JARs and the same version of Vault, with the same PostgreSQL, Redis TLS and Keycloak services. The four async JVMs started after the fixture secrets were seeded. Full suite results are tracked separately from local startup.

### Follow-up runs

- [Run 46174125863](https://github.com/andreizb/tweebyte/actions/runs/46174125863) passed all eight service jobs, frontend, functional-equivalence lint and jOOQ packaging and PostgreSQL tests. The Trivy metadata restore rejected the additional jOOQ archive. The allowlist now includes it.
- [Run 46175112963](https://github.com/andreizb/tweebyte/actions/runs/46175112963) passed the same build jobs and restored all ten Maven metadata archives. Trivy then stopped before generating SARIF when Maven Central returned HTTP 429 for the Quarkus parent POM. OWASP completed and uploaded SARIF and Syft generated an SBOM. The newer workflow verifies the public PostgreSQL fixtures and transfers their POM metadata in the same run.
- A local Trivy source scan with the same database snapshot finished with zero fixable high or critical findings across the detected manifests. Trivy reported a Maven dependency version resolution warning. GitHub's independent result remains the CI gate.
- The full async API run surfaced Lettuce event-loop starvation when a completion callback executed blocking JDBC and Redis operations. Moving the blocking continuations to the service I/O executor passed the focused regression and the full interaction service verification with 453 tests. The jOOQ API run caught a generated-column identifier that was quoted twice for PostgreSQL. A regression now exercises the quoted identifier against the real user schema. The two PostgreSQL tests and all three jOOQ service packages passed with that fix.
- Quarkus passed four PostgreSQL JVM HTTP tests and Micronaut Data passed three PostgreSQL repository tests after the final runner and driver changes. These are public fixtures. The Rouse consumer bindings and reproducible execution evidence require local Mac work.
- The post-fix jOOQ stack passed all 400 functional-equivalence scenarios through the shared reactive gateway, three packaged jOOQ services, PostgreSQL, Redis TLS and Keycloak. This run used the Cloud host-JAR fallback and the harness's existing-stack mode. It verified real API behavior, including the deterministic mock AI routes.
- The repaired async stack passed the same 400 scenarios in the same Cloud topology. In [run 46176062155](https://github.com/andreizb/tweebyte/actions/runs/46176062155), the public JVM Quarkus fixture passed, and the Micronaut readiness check failed because the GitHub runner lacked `rg`. The Bash readiness check passed with Micronaut's three PostgreSQL tests after eliminating that executable dependency.
- The stock WebFlux/R2DBC stack and the MVC/JPA stack with Loom each passed all 400 scenarios in the same Cloud topology. The shared reference suites ran through the actual gateway and services.
- The [authenticated Sonar scan on 742c3ff](https://github.com/andreizb/tweebyte/actions/runs/46176062155/job/141075496702) imported coverage for 227 Java files and failed the quality gate. The reported conditions were new reliability rating 3 against a limit of 1, new security rating 3 against a limit of 1, and new coverage 8.8% against 80%. This is a gate result. The per-file diagnostic now requests rule locations and uncovered-line counts for that PR without printing the job token or issue messages.
- [The c924c26 Sonar log](https://github.com/andreizb/tweebyte/actions/runs/46177485939/job/141079966646) reported the same rating failures and new coverage of 8.7%. The scanner said source and test scope parameters had no effect. The issue list identified Java test assertions evaluated by a production rule, field injections in the native fixtures, and a path read from a command-line argument in the CI helper. The updated workflow requests manual scanner configuration for the whole repository and explicitly identifies the test paths. The field-injection changes passed the seven Quarkus and Micronaut tests, and the helper now reads a known scanner output path. [SonarScanner CLI configuration](https://docs.sonarsource.com/sonarqube-cloud/analyzing-source-code/scanners/sonarscanner-cli#automatic-configuration-scope-and-fine-tuning).
- The frontend image started in Cloud. Nginx served the index but rejected the runtime config inherited from a mode-0600 checkout. After setting the mode explicitly and reclaiming space from campaign containers, the full Docker build passed with the transient Cloud CA. Nginx passed `nginx -t` and served both URLs with HTTP 200, including the exact checked-in production config.
- [The c924c26 security job](https://github.com/andreizb/tweebyte/actions/runs/46177485939/job/141080085598) restored all eleven Maven archives, ran Trivy and uploaded SARIF and a findings summary. OWASP and Syft passed. Trivy reported CVE-2026-42583, CVE-2026-59901, CVE-2026-42579, CVE-2026-45674 and CVE-2026-47691 in the Micronaut fixture. Its effective Maven tree resolved Netty 4.2.18, beyond the published fixed versions for those advisories. The later fixture imports the Netty 4.2.21 BOM explicitly, resolves all Netty modules to that version and passed its three PostgreSQL tests. The findings summary now captures the Maven version detected by Trivy so the two graphs can be compared. [Netty 4.2.21 release](https://netty.io/news/2026/11/16/4-2-21-Final.html).
- Four real PostgreSQL tests for the jOOQ wrapper now cover the domain operations and SPI binding, metadata, batches and result segments. Fresh JaCoCo measured 115 of 119 lines and 28 of 37 branches in that module. The aggregate Sonar coverage must be measured independently.
- Trivy reported zero fixable high or critical findings on the exact Git archive of `1afd280`, using the same database update timestamp as the baseline. This run retained the scanner's Maven version resolution warning.
- The user, tweet and interaction jOOQ images built in Cloud and each started its Java 25 runtime under the image's `spring` user. The unmodified Maven bootstrap inside Docker received a connection refusal. The successful Cloud-only build mounted the already downloaded Maven 3.9.16 distribution and public dependencies, and ran the same wrapper and package profile offline. The full HTTP verification used the packaged host JVMs.
- The isolated slow-demand test observed one delivered row and one held connection during the pause. The pool returned to zero acquired connections after cancellation and between separate reads. Paranoid leak detection nevertheless reported PostgreSQL driver `DataRow` and Netty `ByteBuf` warnings. Separate 30-iteration probes reproduced the warnings through both direct R2DBC and jOOQ with an unbound query. Changing the fetch size or enabling compatibility mode did not eliminate them. A bound-query run emitted no warnings in those iterations. Native buffer release for the cancelled unbound query remains unverified. [R2DBC PostgreSQL 1.1.3 release](https://github.com/pgjdbc/r2dbc-postgresql/releases/tag/v1.1.3.RELEASE).

- [GitHub run 46178984322](https://github.com/andreizb/tweebyte/actions/runs/46178984322) passed the full security job on `7a7e8b1`. Trivy scanned 17 language-specific manifests and both SARIF uploads and Syft SBOM generation succeeded. OWASP's Sonatype OSS Index analyzer still lacked credentials.
- The [Sonar result on 7a7e8b1](https://github.com/andreizb/tweebyte/actions/runs/46178984322/job/141084604146) parsed 102 Java test files and passed the new security condition. The gate still failed on reliability 3 and new coverage 50.6%. The remaining reliability finding was a self-comparison in a jOOQ test. The two CI Python helpers accounted for 144 uncovered new lines. The follow-up removes the self-comparison and imports coverage from a real Python helper test suite. The source and test scope and gate thresholds remain in force.
- [CI on 24fddea](https://github.com/andreizb/tweebyte/actions/runs/46180510877) passed the eight service builds, frontend, functional-equivalence lint, public PostgreSQL fixtures, jOOQ persistence, Trivy, OWASP and SBOM. [Sonar](https://github.com/andreizb/tweebyte/actions/runs/46180510877/job/141089237881) imported the Cobertura report after running 38 Python cases with one platform-conditional skip. The scanner returned `QUALITY GATE STATUS: PASSED`. Image publication was skipped for the draft.

### jOOQ HTTP smoke and Prometheus

The Boot 4 migration left obsolete security and tracing autoconfiguration
class names in the three reactive benchmark profiles. The seeded jOOQ stack
started, and the benchmark readiness check exposed the regression when
`/actuator/prometheus` returned 401. The fixed profiles use the Boot 4.2.0
class names. The reactive base configuration uses the Boot 4.2 OTLP endpoint
property, keeping the same `OTLP_TRACES_ENDPOINT` deployment setting.

The repository k6 runner completed one `http-fanout-get-tweet` smoke with
[k6 1.7.1](https://github.com/grafana/k6/releases/tag/v1.7.1), all three jOOQ
services, 32 seeded tweets, and Prometheus collection. The Cloud smoke used
packaged host JVMs and three isolated service databases on one PostgreSQL
16.4 instance. It had one virtual user, three seconds of warmup, and five
measured seconds. The main window completed 247 requests at 49.40 req/s with
p95 29.89 ms, p99 44.84 ms, and zero errors. Across both windows all 272
requests succeeded. This smoke verifies execution and scrape readiness. The
single short cell provides no comparative performance evidence.

The production-profile jOOQ tweet service also ran against the fixture data.
Over mTLS, `/actuator/prometheus` returned 401 without Basic Auth and 200 with
it. The tweet route returned 200. A local OTLP receiver on a distinct port
received a nonempty protobuf request containing the service and route, using
the configured `OTLP_TRACES_ENDPOINT` value.

### Public Quarkus Native Image

The first Cloud Native Image started and reached PostgreSQL, then returned 500
on the first create response. The native Jackson mapper reported missing
reflection metadata for the response DTO. Explicitly registering the post and
error responses corrected serialization. The rebuilt public Quarkus 3.40.1.2
fixture passed HTTP bootstrap, ownership, CRUD, filtered query, and rollback
against PostgreSQL 16.4. The four JVM fixture tests also passed. The native
build used [GraalVM CE 25.6.5.1](https://github.com/graalvm/graalvm-ce-builds/releases/tag/graal-25.6.5.1).
The [fixture runner](rouse-consumer/native-quarkus/README.md) provides the
reproducible `--native` entry point.

### Native jOOQ slow read

`./backend/reactive/jooq-persistence/run-slow-read-check.sh` passed both
PostgreSQL tests. After one warm-up per mode, the five alternating pairs
delivered the same 32 ordered rows per run. Both paths used bound SQL, the same
one-connection pool and a five-millisecond delay. The cursor sends one query
and requests a row at a time. The per-read path sends a separate query for each
row and waits for the connection to return before the next request.

| Mode | Rows/s range | Delivery interval p95 / p99 ranges | Acquired during pause / after completion | Errors |
|---|---:|---:|---:|---:|
| Cursor, fetch size one | 195.22–199.73 | 5.147–5.802 / 5.150–6.776 ms | 1 / 0 | 0 |
| Separate reads | 75.17–138.43 | 8.232–27.600 / 9.566–144.335 ms | 0 / 0 | 0 |

Throughput ends at the last delivered row. The per-repetition interval
percentiles include the programmed pause and first-row startup. The reported
ranges describe five samples on the Cloud host. Cancellation returned the
pool to zero acquired connections in the separate test. The unbound-query
buffer warnings persisted with Netty 4.2.21 in a separate paranoid diagnostic.
These observations apply to the native probe and its two SQL shapes.

### Native materialized post workload

The public fixture ran at commit `f1090f0079ef653f218dba4b0a57e0575edfbe39` with Temurin 25.0.5.1+2 and PostgreSQL 16.4 on the same Cloud host. Each provider used the same seeded `post-v1` workload with a warm-up and five measured repetitions of 640 operations. Every repetition produced 512 inserts, 512 rows in the first query, 64 updates, 32 deletes, and 480 remaining rows. The raw logs include the exact command, seed and PostgreSQL image ID.

| Public provider | Mean ops/s (bootstrap 95% interval) | Pooled operation p95 / p99 | Errors |
|---|---:|---:|---:|
| Hibernate Reactive Stage | 1696.55 (1358.19–2034.91) | 27.084 / 47.260 ms | 0 |
| Hibernate Reactive Mutiny | 1677.02 (1262.51–2088.34) | 31.104 / 52.902 ms | 0 |
| jOOQ + PostgreSQL R2DBC | 2201.98 (1810.14–2593.81) | 13.746 / 19.373 ms | 0 |

This run confirms that each public arm completes the materialized workload. PostgreSQL is local to the Cloud host and latency is pooled across operation types. The arms were run sequentially, with each provider's own SQL and driver. These observations do not establish query-plan equivalence, stream or per-read performance, or a ranking that transfers to the Tweebyte HTTP workload. The Rouse measurement and any thesis comparison require the local provider and the [benchmark protocol](rouse-consumer/BENCHMARK-PROTOCOL.md).

Local evidence was retained in the Cloud workspace under `testing-results/campaign/`. Historical benchmark results remain in `testing/RESULTS.md`.
