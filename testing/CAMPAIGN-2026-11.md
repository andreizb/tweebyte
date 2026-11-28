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

- The Angular 22.3 / NgRx 22 frontend passed clean install, lint, production build, `npm audit`, and 358 tests. Branch coverage was 91.68%. The Dockerfile test initially hit a Cloud CA trust issue. With session CA trust it reached ESLint and found that `.dockerignore` excluded a required TypeScript project. The context was corrected. A final container build after that correction remains unverified.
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

Local evidence was retained in the Cloud workspace under `testing-results/campaign/`. Historical benchmark results remain in `testing/RESULTS.md`.
