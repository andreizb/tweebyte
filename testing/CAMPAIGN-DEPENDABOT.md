# Dependabot campaign inventory

## Snapshot and method

Read-only snapshot taken 2026-11-28. Verified `origin/main` at `0a635c7e2d93b3747e4e7b35978185f9969bbbc1`. The GitHub REST open-pull-request listing returned 64 open PRs. There were 70 remote heads including `main`: 64 topic branches correspond to those PRs and five additional Dependabot topic branches have no open PR (the remaining ref is `main`). Each PR branch's actual changes were compared with its declared base SHA, `de35077e175d0dcd55fbf1875c531adb44c07bde`. PR heads are therefore stale relative to current `main`; a direct two-tree comparison with current `main` includes unrelated later changes. Rebase/regenerate and inspect the diff against current `main` before acting.

**Status:** this is a verified inventory and a set of proposed decisions/checks. No PR was modified; no tests were run for this audit. “Candidate” and “planned check” do not mean accepted, tested, or merged. Boot 4 migration candidates belong on the separate migration workstream and must be compared with its selected compatible pins; they are not Boot 3 maintenance updates.

## Open PR inventory

| PR / head branch | Actual scope and base → target | Intention | Planned validation (not run) |
|---|---|---|---|
| [#2](https://github.com/andreizb/tweebyte/pull/2) `dependabot/maven/backend/reactive/interaction-service/org.springframework.cloud-spring-cloud-dependencies-2025.1.2` | `backend/reactive/interaction-service/pom.xml`; Spring Cloud BOM `2023.0.3 → 2025.1.2` | Boot 4 migration candidate; compare against selected Boot/Cloud pair. | Service build and Cloud integration/bootstrap tests. |
| [#3](https://github.com/andreizb/tweebyte/pull/3) `dependabot/github_actions/actions/setup-java-5` | `.github/workflows/ci.yml`; `actions/setup-java` v4 → v5 | Candidate after rebase. | Run complete CI; verify JDK distribution/version and cache setup. |
| [#4](https://github.com/andreizb/tweebyte/pull/4) `dependabot/maven/backend/async/user-service/org.apache.maven.plugins-maven-checkstyle-plugin-3.6.0` | `backend/async/user-service/pom.xml`; Checkstyle Maven plugin `3.3.1 → 3.6.0` | Candidate after rebase. | Affected module verify; Checkstyle check and formatter diff. |
| [#5](https://github.com/andreizb/tweebyte/pull/5) `dependabot/github_actions/anchore/sbom-action-0.24.0` | `.github/workflows/ci.yml`; `anchore/sbom-action` `0.17.7 → 0.24.0` | Candidate after rebase. | Run SBOM workflow and validate emitted SBOM artifact/schema. |
| [#6](https://github.com/andreizb/tweebyte/pull/6) `dependabot/maven/backend/async/gateway-service/net.logstash.logback-logstash-logback-encoder-9.0` | `backend/async/gateway-service/pom.xml`; logstash-logback-encoder `8.0 → 9.0` | Candidate; confirm Boot 4/Logback compatibility if ported. | Gateway build; JSON logging serialization and appender tests; inspect resolved Logback graph. |
| [#7](https://github.com/andreizb/tweebyte/pull/7) `dependabot/maven/backend/reactive/user-service/io.r2dbc-r2dbc-pool-1.0.2.RELEASE` | `backend/reactive/user-service/pom.xml`; r2dbc-pool `1.0.1.RELEASE → 1.0.2.RELEASE` | Candidate after rebase. | PostgreSQL-backed reactive CRUD, pool acquire/release, transaction and rollback tests. |
| [#8](https://github.com/andreizb/tweebyte/pull/8) `dependabot/github_actions/actions/cache-6` | `.github/workflows/ci.yml`; `actions/cache` v4 → v6 | Candidate after rebase. | Full CI; validate cache key, restore, and save behavior. |
| [#9](https://github.com/andreizb/tweebyte/pull/9) `dependabot/maven/backend/async/interaction-service/com.github.spotbugs-spotbugs-maven-plugin-4.10.2.0` | `backend/async/interaction-service/pom.xml`; SpotBugs Maven plugin `4.8.6.4 → 4.10.2.0` | Candidate after rebase; retain findings and thresholds. | Affected module verify and SpotBugs report comparison. |
| [#10](https://github.com/andreizb/tweebyte/pull/10) `dependabot/maven/testing/functional-equivalence/com.fasterxml.jackson.core-jackson-databind-2.22.1` | `testing/functional-equivalence/pom.xml`; Jackson Databind `2.17.2 → 2.22.1` | Candidate; use one consistent version across test fixtures. | Functional-equivalence suite; JSON compatibility and serialization tests. |
| [#11](https://github.com/andreizb/tweebyte/pull/11) `dependabot/maven/backend/async/tweet-service/net.sourceforge.pmd-pmd-java-7.26.0` | `backend/async/tweet-service/pom.xml`; PMD Java `7.5.0 → 7.26.0` | Candidate; coordinate with PMD core/plugin pins. | Module verify and PMD analysis with findings retained. |
| [#12](https://github.com/andreizb/tweebyte/pull/12) `dependabot/github_actions/actions/checkout-7` | `.github/workflows/ci.yml`; `actions/checkout` v4 → v7 | Candidate after rebase. | Full CI; verify checkout depth, credentials, and submodule behavior. |
| [#13](https://github.com/andreizb/tweebyte/pull/13) `dependabot/github_actions/docker/metadata-action-6` | `.github/workflows/ci.yml`; `docker/metadata-action` v5 → v6 | Candidate after rebase. | Image metadata/build workflow; verify tags and labels. |
| [#14](https://github.com/andreizb/tweebyte/pull/14) `dependabot/maven/backend/reactive/interaction-service/net.logstash.logback-logstash-logback-encoder-9.0` | `backend/reactive/interaction-service/pom.xml`; encoder `8.0 → 9.0` | Candidate; confirm selected Boot/Logback compatibility. | Service build; JSON logging serialization and appender tests; resolved logging graph. |
| [#15](https://github.com/andreizb/tweebyte/pull/15) `dependabot/maven/backend/reactive/interaction-service/net.sourceforge.pmd-pmd-core-7.26.0` | `backend/reactive/interaction-service/pom.xml`; PMD core `7.5.0 → 7.26.0` | Prefer over same-module #60 (`7.22.0`). | Module verify and PMD analysis; retain findings. |
| [#16](https://github.com/andreizb/tweebyte/pull/16) `dependabot/maven/backend/reactive/tweet-service/io.r2dbc-r2dbc-pool-1.0.2.RELEASE` | `backend/reactive/tweet-service/pom.xml`; r2dbc-pool `1.0.1.RELEASE → 1.0.2.RELEASE` | Candidate after rebase. | PostgreSQL-backed reactive CRUD, pool lifecycle, transaction and rollback tests. |
| [#17](https://github.com/andreizb/tweebyte/pull/17) `dependabot/maven/backend/reactive/user-service/org.apache.maven.plugins-maven-pmd-plugin-3.28.0` | `backend/reactive/user-service/pom.xml`; Maven PMD plugin `3.26.0 → 3.28.0` | Candidate coordinated with PMD engine pins. | Module verify and PMD goal; compare findings. |
| [#18](https://github.com/andreizb/tweebyte/pull/18) `dependabot/maven/backend/reactive/gateway-service/org.apache.maven.plugins-maven-pmd-plugin-3.28.0` | `backend/reactive/gateway-service/pom.xml`; Maven PMD plugin `3.26.0 → 3.28.0` | Candidate coordinated with PMD engine pins. | Gateway verify and PMD goal; compare findings. |
| [#19](https://github.com/andreizb/tweebyte/pull/19) `dependabot/maven/backend/async/interaction-service/net.sourceforge.pmd-pmd-core-7.26.0` | `backend/async/interaction-service/pom.xml`; PMD core `7.5.0 → 7.26.0` | Prefer over same-module #62 (`7.22.0`). | Module verify and PMD analysis; retain findings. |
| [#20](https://github.com/andreizb/tweebyte/pull/20) `dependabot/maven/backend/async/gateway-service/org.apache.maven.plugins-maven-checkstyle-plugin-3.6.0` | `backend/async/gateway-service/pom.xml`; Checkstyle Maven plugin `3.3.1 → 3.6.0` | Candidate after rebase. | Module verify; Checkstyle check and formatter diff. |
| [#21](https://github.com/andreizb/tweebyte/pull/21) `dependabot/maven/backend/reactive/gateway-service/org.apache.maven.plugins-maven-checkstyle-plugin-3.6.0` | `backend/reactive/gateway-service/pom.xml`; Checkstyle Maven plugin `3.3.1 → 3.6.0` | Candidate after rebase. | Module verify; Checkstyle check and formatter diff. |
| [#22](https://github.com/andreizb/tweebyte/pull/22) `dependabot/maven/backend/reactive/interaction-service/org.ow2.asm-asm-9.10.1` | `backend/reactive/interaction-service/pom.xml`; ASM `9.9.1 → 9.10.1` | Candidate after rebase. | Module verify and bytecode-sensitive tests; inspect dependency convergence. |
| [#23](https://github.com/andreizb/tweebyte/pull/23) `dependabot/maven/backend/async/user-service/net.sourceforge.pmd-pmd-java-7.26.0` | `backend/async/user-service/pom.xml`; PMD Java `7.5.0 → 7.26.0` | Candidate coordinated with PMD core/plugin pins. | Module verify and PMD analysis; retain findings. |
| [#24](https://github.com/andreizb/tweebyte/pull/24) `dependabot/maven/backend/async/gateway-service/net.sourceforge.pmd-pmd-core-7.26.0` | `backend/async/gateway-service/pom.xml`; PMD core `7.5.0 → 7.26.0` | Prefer over same-module #63 (`7.22.0`). | Module verify and PMD analysis; retain findings. |
| [#25](https://github.com/andreizb/tweebyte/pull/25) `dependabot/maven/backend/reactive/tweet-service/org.springframework.boot-spring-boot-starter-parent-4.1.0` | `backend/reactive/tweet-service/pom.xml`; Boot parent `3.3.2 → 4.1.0` | Boot 4 migration candidate; compare with migration-selected Boot patch. | Full service build, startup, WebFlux/API, PostgreSQL, transaction and rollback tests. |
| [#26](https://github.com/andreizb/tweebyte/pull/26) `dependabot/maven/backend/async/interaction-service/org.apache.maven.plugins-maven-checkstyle-plugin-3.6.0` | `backend/async/interaction-service/pom.xml`; Checkstyle Maven plugin `3.3.1 → 3.6.0` | Candidate after rebase. | Module verify; Checkstyle check and formatter diff. |
| [#27](https://github.com/andreizb/tweebyte/pull/27) `dependabot/maven/backend/async/interaction-service/org.apache.maven.plugins-maven-compiler-plugin-3.15.0` | `backend/async/interaction-service/pom.xml`; Maven compiler plugin `3.12.1 → 3.15.0` | Candidate after rebase. | Module clean verify; validate configured Java release and annotation processors. |
| [#28](https://github.com/andreizb/tweebyte/pull/28) `dependabot/maven/backend/reactive/user-service/io.github.resilience4j-resilience4j-reactor-2.4.0` | `backend/reactive/user-service/pom.xml`; Resilience4j Reactor `2.2.0 → 2.4.0` | Candidate after rebase. | Reactive service tests for retry, circuit-breaker, and Reactor context behavior. |
| [#29](https://github.com/andreizb/tweebyte/pull/29) `dependabot/maven/testing/functional-equivalence/org.apache.maven.plugins-maven-dependency-plugin-3.11.0` | `testing/functional-equivalence/pom.xml`; Maven dependency plugin `3.6.1 → 3.11.0` | Candidate after rebase. | Functional-equivalence clean verify and dependency-analysis goal. |
| [#30](https://github.com/andreizb/tweebyte/pull/30) `dependabot/maven/backend/async/tweet-service/org.mapstruct-mapstruct-1.6.3` | `backend/async/tweet-service/pom.xml`; MapStruct `1.5.5.Final → 1.6.3` | Candidate after rebase. | Clean module verify; inspect generated mappers and mapping tests. |
| [#31](https://github.com/andreizb/tweebyte/pull/31) `dependabot/maven/backend/reactive/user-service/net.logstash.logback-logstash-logback-encoder-9.0` | `backend/reactive/user-service/pom.xml`; encoder `8.0 → 9.0` | Candidate; confirm selected Boot/Logback compatibility. | Service build; JSON logging serialization and resolved logging graph. |
| [#32](https://github.com/andreizb/tweebyte/pull/32) `dependabot/maven/backend/async/gateway-service/com.bucket4j-bucket4j-core-8.10.1` | `backend/async/gateway-service/pom.xml`; Bucket4j core `8.9.0 → 8.10.1` | Candidate after rebase. | Gateway build and rate-limit behavior tests. |
| [#33](https://github.com/andreizb/tweebyte/pull/33) `dependabot/maven/backend/async/user-service/io.spring.javaformat-spring-javaformat-checkstyle-0.0.47` | `backend/async/user-service/pom.xml`; Spring JavaFormat Checkstyle `0.0.42 → 0.0.47` | Candidate; align formatter config and run checks. | Module verify; formatter check and confirm no unintended source reformat. |
| [#34](https://github.com/andreizb/tweebyte/pull/34) `dependabot/maven/backend/reactive/gateway-service/org.springframework.cloud-spring-cloud-dependencies-2025.1.2` | `backend/reactive/gateway-service/pom.xml`; Cloud BOM `2023.0.3 → 2025.1.2` | Boot 4 migration candidate; compare against selected Boot/Cloud pair. | Gateway startup/build and Spring Cloud integration tests. |
| [#35](https://github.com/andreizb/tweebyte/pull/35) `dependabot/maven/backend/reactive/user-service/org.ow2.asm-asm-9.10.1` | `backend/reactive/user-service/pom.xml`; ASM `9.9.1 → 9.10.1` | Candidate after rebase. | Module verify and bytecode-sensitive tests; inspect dependency convergence. |
| [#36](https://github.com/andreizb/tweebyte/pull/36) `dependabot/maven/backend/reactive/gateway-service/com.puppycrawl.tools-checkstyle-13.8.0` | `backend/reactive/gateway-service/pom.xml`; Checkstyle engine `10.12.4 → 13.8.0` | Candidate only after assessing changed rules/API. | Gateway verify; run Checkstyle and review all new findings without suppression. |
| [#37](https://github.com/andreizb/tweebyte/pull/37) `dependabot/maven/backend/async/tweet-service/org.springframework.ai-spring-ai-bom-2.0.0` | `backend/async/tweet-service/pom.xml`; Spring AI BOM `1.0.1 → 2.0.0` | Boot 4 migration candidate; keep only if AI adapter is still used and compatible. | Async tweet service build plus AI provider/client integration tests. |
| [#38](https://github.com/andreizb/tweebyte/pull/38) `dependabot/maven/testing/functional-equivalence/org.postgresql-postgresql-42.7.13` | `testing/functional-equivalence/pom.xml`; PostgreSQL JDBC `42.7.3 → 42.7.13` | Candidate; consolidate with #55's `42.7.11` to one selected pin. | Functional-equivalence PostgreSQL CRUD, transaction and rollback suite. |
| [#39](https://github.com/andreizb/tweebyte/pull/39) `dependabot/maven/backend/reactive/interaction-service/io.github.resilience4j-resilience4j-spring-boot3-2.4.0` | `backend/reactive/interaction-service/pom.xml`; Resilience4j Spring Boot 3 starter `2.2.0 → 2.4.0` | Boot 3-named integration: assess replacement/compatibility during Boot 4 port; don't infer Boot 4 support. | Dependency resolution plus service startup and resilience integration tests on chosen Boot line. |
| [#40](https://github.com/andreizb/tweebyte/pull/40) `dependabot/maven/backend/async/user-service/org.springframework.cloud-spring-cloud-dependencies-2025.1.2` | `backend/async/user-service/pom.xml`; Cloud BOM `2023.0.3 → 2025.1.2` | Boot 4 migration candidate; compare against selected Boot/Cloud pair. | User service build/startup and Cloud integration tests. |
| [#41](https://github.com/andreizb/tweebyte/pull/41) `dependabot/maven/backend/async/user-service/org.springframework.boot-spring-boot-starter-parent-4.1.0` | `backend/async/user-service/pom.xml`; Boot parent `3.3.2 → 4.1.0` | Boot 4 migration candidate; compare with migration-selected Boot patch. | Full service build/startup, API, persistence, transaction and rollback tests. |
| [#42](https://github.com/andreizb/tweebyte/pull/42) `dependabot/maven/backend/async/interaction-service/net.sourceforge.pmd-pmd-java-7.26.0` | `backend/async/interaction-service/pom.xml`; PMD Java `7.5.0 → 7.26.0` | Candidate coordinated with #19 core update. | Module verify and PMD analysis; retain findings. |
| [#43](https://github.com/andreizb/tweebyte/pull/43) `dependabot/maven/backend/async/interaction-service/org.mapstruct-mapstruct-1.6.3` | `backend/async/interaction-service/pom.xml`; MapStruct `1.5.5.Final → 1.6.3` | Candidate after rebase. | Clean module verify; generated mappers and mapping tests. |
| [#44](https://github.com/andreizb/tweebyte/pull/44) `dependabot/maven/backend/async/tweet-service/org.ow2.asm-asm-9.10.1` | `backend/async/tweet-service/pom.xml`; ASM `9.9.1 → 9.10.1` | Candidate after rebase. | Module verify and bytecode-sensitive tests; inspect dependency convergence. |
| [#45](https://github.com/andreizb/tweebyte/pull/45) `dependabot/maven/testing/functional-equivalence/cucumber.version-7.34.4` | `testing/functional-equivalence/pom.xml`; Cucumber `7.18.1 → 7.34.4` | Candidate after rebase. | Functional-equivalence integration suite; validate glue discovery and reporting. |
| [#46](https://github.com/andreizb/tweebyte/pull/46) `dependabot/maven/backend/reactive/tweet-service/net.logstash.logback-logstash-logback-encoder-9.0` | `backend/reactive/tweet-service/pom.xml`; encoder `8.0 → 9.0` | Candidate; confirm selected Boot/Logback compatibility. | Service build; JSON logging serialization and resolved logging graph. |
| [#47](https://github.com/andreizb/tweebyte/pull/47) `dependabot/maven/testing/functional-equivalence/org.apache.maven.plugins-maven-failsafe-plugin-3.5.6` | `testing/functional-equivalence/pom.xml`; Failsafe `3.2.5 → 3.5.6` | Candidate after rebase. | Run integration-test and verify goals; confirm tests execute and reports are collected. |
| [#48](https://github.com/andreizb/tweebyte/pull/48) `dependabot/maven/testing/functional-equivalence/com.puppycrawl.tools-checkstyle-13.8.0` | `testing/functional-equivalence/pom.xml`; Checkstyle engine `10.12.4 → 13.8.0` | Candidate only after assessing changed rules/API. | Functional-equivalence verify; run Checkstyle and review new findings. |
| [#49](https://github.com/andreizb/tweebyte/pull/49) `dependabot/maven/backend/reactive/gateway-service/org.springframework.boot-spring-boot-starter-parent-4.1.0` | `backend/reactive/gateway-service/pom.xml`; Boot parent `3.3.2 → 4.1.0` | Boot 4 migration candidate; compare with migration-selected Boot patch. | Full gateway build/startup, routing/filter and downstream integration tests. |
| [#50](https://github.com/andreizb/tweebyte/pull/50) `dependabot/maven/backend/reactive/tweet-service/org.springdoc-springdoc-openapi-starter-webflux-ui-3.0.3` | `backend/reactive/tweet-service/pom.xml`; springdoc WebFlux UI `2.6.0 → 3.0.3` | Boot 4 migration candidate; resolve after Boot line selection. | Service build/startup; OpenAPI document generation and endpoint/UI smoke tests. |
| [#51](https://github.com/andreizb/tweebyte/pull/51) `dependabot/maven/backend/async/gateway-service/org.sonarsource.scanner.maven-sonar-maven-plugin-5.7.0.6970` | `backend/async/gateway-service/pom.xml`; Sonar Maven scanner `4.0.0.4121 → 5.7.0.6970` | Candidate; scanner update does not establish gate success. | Run scanner with authorized CI credentials; inspect scanner logs and actual quality-gate result. |
| [#52](https://github.com/andreizb/tweebyte/pull/52) `dependabot/maven/backend/async/tweet-service/com.diffplug.spotless-spotless-maven-plugin-3.8.0` | `backend/async/tweet-service/pom.xml`; Spotless Maven plugin `2.43.0 → 3.8.0` | Candidate only after formatter behavior review. | Module verify plus Spotless check/apply diff review; no automatic bulk reformat assumed. |
| [#53](https://github.com/andreizb/tweebyte/pull/53) `dependabot/maven/backend/reactive/tweet-service/org.jacoco-jacoco-maven-plugin-0.8.15` | `backend/reactive/tweet-service/pom.xml`; JaCoCo `0.8.12 → 0.8.15` | Candidate after rebase. | Clean verify; confirm instrumentation, report generation and coverage accounting. |
| [#54](https://github.com/andreizb/tweebyte/pull/54) `dependabot/maven/testing/functional-equivalence/maven-3ad3f1bd2b` | `testing/functional-equivalence/pom.xml`; Jackson Databind `2.17.2 → 2.18.9` | Superseded by newer #10 (`2.22.1`) for the same property/scope; select one after compatibility review. | Functional-equivalence suite and JSON compatibility tests at selected Jackson pin. |
| [#55](https://github.com/andreizb/tweebyte/pull/55) `dependabot/maven/testing/functional-equivalence/maven-1a853d4626` | `testing/functional-equivalence/pom.xml`; PostgreSQL JDBC `42.7.3 → 42.7.11` | Superseded by newer #38 (`42.7.13`) for same property/scope; select one. | PostgreSQL-backed functional-equivalence CRUD, transaction and rollback suite. |
| [#56](https://github.com/andreizb/tweebyte/pull/56) `dependabot/maven/testing/performance/k6/workloads/ai-stream-summarize/analysis/maven-3ad3f1bd2b` | `testing/performance/k6/workloads/ai-stream-summarize/analysis/pom.xml`; Jackson Databind `2.17.2 → 2.18.9` | Candidate for isolated analysis workload; retain historical benchmark result records unchanged. | Analysis module tests and workload smoke run; verify report schema without rewriting historical results. |
| [#57](https://github.com/andreizb/tweebyte/pull/57) `dependabot/npm_and_yarn/frontend/npm_and_yarn-5021bbf898` | `frontend/package.json` and `package-lock.json`; 16 manifest package changes plus a PostCSS lock-resolution change (17 updates total) | Do not take as-is: Angular core family, compiler and build-angular target inconsistent. Regenerate a coherent supported package set, then evaluate as one frontend migration. | `npm ci`, Angular build/test/lint, peer-dependency checks and lockfile reproducibility after version alignment. |
| [#58](https://github.com/andreizb/tweebyte/pull/58) `dependabot/maven/backend/async/tweet-service/maven-2b4448f416` | `backend/async/tweet-service/pom.xml`; PMD core `7.5.0 → 7.22.0` | Candidate; no newer core PR for this module in snapshot. | Module verify and PMD analysis; retain findings. |
| [#59](https://github.com/andreizb/tweebyte/pull/59) `dependabot/maven/backend/reactive/gateway-service/maven-2b4448f416` | `backend/reactive/gateway-service/pom.xml`; PMD core `7.5.0 → 7.22.0` | Candidate; no newer core PR for this module in snapshot. | Gateway verify and PMD analysis; retain findings. |
| [#60](https://github.com/andreizb/tweebyte/pull/60) `dependabot/maven/backend/reactive/interaction-service/maven-2b4448f416` | `backend/reactive/interaction-service/pom.xml`; PMD core `7.5.0 → 7.22.0` | Superseded by #15 (`7.26.0`) for same module. | Use selected core version; module verify and PMD analysis. |
| [#61](https://github.com/andreizb/tweebyte/pull/61) `dependabot/maven/backend/async/user-service/maven-2b4448f416` | `backend/async/user-service/pom.xml`; PMD core `7.5.0 → 7.22.0` | Candidate; no newer core PR for this module in snapshot. | Module verify and PMD analysis; retain findings. |
| [#62](https://github.com/andreizb/tweebyte/pull/62) `dependabot/maven/backend/async/interaction-service/maven-2b4448f416` | `backend/async/interaction-service/pom.xml`; PMD core `7.5.0 → 7.22.0` | Superseded by #19 (`7.26.0`) for same module. | Use selected core version; module verify and PMD analysis. |
| [#63](https://github.com/andreizb/tweebyte/pull/63) `dependabot/maven/backend/async/gateway-service/maven-2b4448f416` | `backend/async/gateway-service/pom.xml`; PMD core `7.5.0 → 7.22.0` | Superseded by #24 (`7.26.0`) for same module. | Use selected core version; module verify and PMD analysis. |
| [#64](https://github.com/andreizb/tweebyte/pull/64) `dependabot/maven/backend/reactive/tweet-service/maven-2b4448f416` | `backend/reactive/tweet-service/pom.xml`; PMD core `7.5.0 → 7.22.0` | Candidate; no newer core PR for this module in snapshot. | Module verify and PMD analysis; retain findings. |
| [#65](https://github.com/andreizb/tweebyte/pull/65) `dependabot/maven/backend/reactive/user-service/maven-2b4448f416` | `backend/reactive/user-service/pom.xml`; PMD core `7.5.0 → 7.22.0` | Candidate; no newer core PR for this module in snapshot. | Module verify and PMD analysis; retain findings. |

### PR #57 grouped frontend package details

Direct dependency values are from the PR's changed `package.json`; its `package-lock.json` also updates the resolved transitive graph. Version range strings are recorded as committed. The mixed major targets are evidence from the diff, not a compatibility verdict from a test run.

| Package | Base → PR target | Section |
|---|---:|---|
| `@angular/animations` | `^17.3.0 → ^22.0.7` | dependency |
| `@angular/cdk` | `^17.3.0 → ^22.0.5` | dependency |
| `@angular/common` | `^17.3.0 → ^22.0.7` | dependency |
| `@angular/compiler` | `^17.3.0 → ^20.3.25` | dependency |
| `@angular/core` | `^17.3.0 → ^22.0.7` | dependency |
| `@angular/forms` | `^17.3.0 → ^22.0.7` | dependency |
| `@angular/platform-browser` | `^17.3.0 → ^22.0.7` | dependency |
| `@angular/platform-browser-dynamic` | `^17.3.0 → ^22.0.7` | dependency |
| `@angular/router` | `^17.3.0 → ^22.0.7` | dependency |
| `@ngrx/signals` | `^17.2.0 → ^21.1.1` | dependency |
| `@angular-devkit/build-angular` | `^17.3.17 → ^21.2.19` | devDependency |
| `@angular-eslint/schematics` | `17.5.3 → 22.1.0` | devDependency |
| `@angular/cli` | `^17.3.17 → ^22.0.7` | devDependency |
| `@playwright/test` | `^1.49.1 → ^1.61.1` | devDependency |
| `@vitest/coverage-v8` | `^1.6.1 → ^4.1.10` | devDependency |
| `vitest` | `^1.6.0 → ^4.1.10` | devDependency |
| `postcss` | spec unchanged (`^8.4.38`); resolved lock version `8.5.15 → 8.5.20` | lockfile resolution |

## Dependabot branches without an open PR

These five remote branches were verified against the same base SHA and each changes only the listed POM pin. They have no open PR in the snapshot; test plans remain unrun.

| Branch | Actual scope and base → target | Intention | Planned validation (not run) |
|---|---|---|---|
| `dependabot/maven/backend/async/tweet-service/io.spring.javaformat-spring-javaformat-checkstyle-0.0.47` | `backend/async/tweet-service/pom.xml`; Spring JavaFormat Checkstyle `0.0.42 → 0.0.47` | Candidate after comparison with #33; distinct module, not duplicate. | Module verify; formatter check and diff review. |
| `dependabot/maven/backend/async/tweet-service/org.projectlombok-lombok-1.18.46` | `backend/async/tweet-service/pom.xml`; Lombok `1.18.30 → 1.18.46` at two pins (dependency and processor) | Candidate; keep both pins aligned. | Clean compile/verify; inspect generated accessors/builders and annotation processing. |
| `dependabot/maven/backend/reactive/tweet-service/org.postgresql-r2dbc-postgresql-1.1.2.RELEASE` | `backend/reactive/tweet-service/pom.xml`; R2DBC PostgreSQL driver `1.0.7.RELEASE → 1.1.2.RELEASE` | Candidate subject to chosen Spring Data R2DBC compatibility; do not treat as equivalent to the JDBC driver PR. | PostgreSQL-backed reactive CRUD, transaction, rollback, mapping and connection tests. |
| `dependabot/maven/backend/reactive/tweet-service/org.springframework.cloud-spring-cloud-dependencies-2025.1.2` | `backend/reactive/tweet-service/pom.xml`; Spring Cloud BOM `2023.0.3 → 2025.1.2` | Boot 4 migration candidate; compare with selected Cloud BOM and Boot patch. | Service build/startup and Cloud integration tests. |
| `dependabot/maven/testing/functional-equivalence/org.slf4j-slf4j-simple-2.0.18` | `testing/functional-equivalence/pom.xml`; SLF4J `2.0.13 → 2.0.18` | Candidate after alignment with chosen logging provider and other SLF4J artifacts. | Functional-equivalence verify; inspect dependency tree for one compatible provider/binding. |

## Explicit supersession and scope notes

- PMD core `7.22.0` PRs #60, #62, and #63 overlap same-module `7.26.0` PRs #15, #19, and #24 respectively. Prefer the newer target for those three modules; #58, #59, #61, #64 and #65 remain distinct module scopes with no newer core PR in this snapshot.
- Functional-equivalence Jackson #54 (`2.18.9`) is older than #10 (`2.22.1`) for the same property and module. PostgreSQL JDBC #55 (`42.7.11`) is older than #38 (`42.7.13`) for the same property and module. Select one target per property after testing; do not layer stale PR heads.
- The no-PR JavaFormat branch covers async tweet-service; #33 covers async user-service, so these are complementary. The no-PR Lombok and R2DBC-driver branches affect separate pins/scopes from open PRs. The no-PR Cloud branch is another Boot 4 migration candidate. The no-PR SLF4J branch needs convergence review; it is not automatically a duplicate of a logging-encoder update.
- PR #57's lockfile changes are grouped with its 17 direct package updates; the 17 manifest changes are listed above. Because its Angular package targets span majors 20, 21, and 22, no successful frontend build is inferred.
- No vulnerability assessment, CI check result, successful test, Sonar gate result, or merge is asserted by this inventory. All tests above are proposed follow-up evidence only.

## Disposition on the Java 25 migration branch

The table above records the exact scope and versions on each original proposal. The choices below apply to the migration branch. The [migration evidence](#migration-evidence) records the checks and their commits.

| PRs or orphan branches | Applied choice | Verification |
|---|---|---|
| #2, #25, #34, #40, #41, #49 and orphan Spring Cloud BOM | Boot 4.2.0 and Cloud 2026.0.0 across both service stacks. Those releases supersede the proposed 4.1.0/2025.1.2 pair on the migration line. | Eight service Maven verifications and the GitHub service matrix. |
| #3, #5, #8, #12, #13 | Setup Java v5, SBOM action v0.24.4, cache v6, checkout v7, and Docker metadata v6 pinned to commits. | Build/lint runners exercised JDK and checkout. Security and publication execution are recorded separately in the checkpoint. |
| #4, #20, #21, #26, #33, #36, #48 and orphan JavaFormat | Checkstyle Maven 3.6.0. Async pairs Checkstyle 14.4.0 with JavaFormat 0.0.48. The reactive gateway and functional suite use 13.8.0 with 0.0.47. The remaining reactive modules retain their verified 12.3.0 engine. | Checkstyle and Spotless run through the usual service and functional lint entry points. |
| #6, #14, #31, #46 | Encoder 9.0 in service modules for the Boot 4 Logback/Jackson stack. | Service suites and bootstrapped JSON service logs. |
| #7, #16 and orphan R2DBC driver | Use the Boot 4 managed R2DBC pool and PostgreSQL driver for the services. The PostgreSQL jOOQ contract also exercises the managed pool and driver. | Service verification and jOOQ against all three service schemas. |
| #9, #11, #15, #17, #18, #19, #22, #23, #24, #35, #42, #44, #52, #53, #58 through #65 | PMD Maven 3.28.0 and matching PMD Core/Java 7.26.0. Align service ASM at 9.11.1. SpotBugs 4.10.5.0 on async interaction, Spotless 3.8.0 on async tweet, JaCoCo 0.8.15 on reactive tweet. The older PMD Core proposals are superseded in their own scopes. | Service Maven verification runs static analysis and JaCoCo. |
| #10, #29, #38, #45, #47, #54, #55 and orphan SLF4J | Functional suite Jackson 2.23.0, PostgreSQL JDBC 42.7.13, Cucumber 7.34.4, Dependency plugin 3.11.0, Failsafe 3.5.6 and SLF4J 2.0.18. #54 and #55 are superseded by the newer matching pins. | Functional-equivalence lint and the campaign's separate API harness runs. |
| #27, #30, #43 and orphan Lombok | Compiler 3.15.0 for async interaction, MapStruct 1.6.3 for async tweet and interaction, Lombok 1.18.46 for the dependency and processor. | Java 25 compilation and async service suites. |
| #28, #39 | Resilience4j 2.4.0 Reactor and Boot 4 integration, replacing the proposed Boot 3 starter artifact. | Reactive user and interaction service suites. |
| #32, #37, #50, #51 | Bucket4j 8.10.1, Spring AI 2.1.0, springdoc WebFlux 3.2.1, and Sonar Maven scanner 5.9.0.7382. GitHub uses the separately pinned Sonar scan action. | Service build, rate-limit and AI client tests. The authenticated Sonar outcome is recorded independently. |
| #56 | Analysis module Jackson 2.23.0. Historical result records retain their original inputs. | Standalone analysis module Maven verification. |
| #57 | Angular and NgRx aligned on major 22 with compatible TypeScript, CLI, Angular ESLint and Vitest. Regenerate the package lock as one migration. | Clean npm install, lint, build, coverage and npm audit. |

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
