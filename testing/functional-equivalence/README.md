# Functional-equivalence test suite

Cucumber 7 suite that proves the async and reactive stacks are behaviourally equivalent — same routes, same status codes, same JSON shapes, same auth semantics, same end-to-end chains.

## What the suite proves

- **Same `.feature` files on both stacks.** No `@async-only` / `@reactive-only` tags; step definitions are shared. If a scenario passes on one stack and fails on the other, investigate service code, shared steps, fixtures, and topology. Fix the demonstrated cause while preserving the shared API contract; do not add stack-specific expectations to hide a defect.
- **Gateway-fronted.** All scenarios connect through gateway-service on port 8080, so JWT validation, gateway routing, and gateway-level filters are exercised end-to-end alongside per-service behaviour.
- **Same compose topology as `prod`, plus a JaCoCo overlay.** The `functional-equivalence` profile layers a JaCoCo agent into each service JVM via `deployment/docker-compose/functional-equivalence.yml`. Coverage `.exec` files drop into `testing-results/functional-equivalence/jacoco/` and can be aggregated by the coverage gate. **The `prod` and `benchmark` profiles never load the JaCoCo overlay** — instrumentation is fully isolated and does not affect those paths.

The shared `.feature` files live under `src/test/resources/features/`. Scenario counts and area distribution are tracked in [`../RESULTS.md`](../RESULTS.md) §1.2.

## Commands

Run the full suite on either stack:

```bash
mvn -f testing/functional-equivalence/pom.xml verify -Pasync
mvn -f testing/functional-equivalence/pom.xml verify -Preactive
```

The same Cucumber features are selectable against the new full-stack profiles:

```bash
./testing/functional-equivalence/mvnw -f testing/functional-equivalence/pom.xml verify -Pquarkus
./testing/functional-equivalence/mvnw -f testing/functional-equivalence/pom.xml verify -Pmicronaut
./testing/functional-equivalence/mvnw -f testing/functional-equivalence/pom.xml verify -Phibernate-stage
./testing/functional-equivalence/mvnw -f testing/functional-equivalence/pom.xml verify -Phibernate-mutiny
```

These profiles use the same Cucumber features, gateway probes, and per-scenario database
reset hooks as the existing stacks. Their compose/runtime selectors are the profile IDs
above; a missing or misspelled `fe.stack` fails immediately rather than silently running
the async stack. Functional-equivalence JaCoCo output is partitioned by the selected
profile name.

Use JDK 25. Run the same MVC/JPA scenarios with virtual threads by adding the
`loom` profile to the async deployment:

```bash
cd testing/functional-equivalence
ASYNC_ADDITIONAL_PROFILES=loom ./mvnw verify -Pasync
```

The Loom run uses the `async` coverage output paths. Retain or move the platform
thread run's outputs before running it if you need both sets of coverage data.

The `-f` form is mandatory — there is no parent reactor POM at the repo root, so `mvn -pl testing/functional-equivalence …` does not resolve. Either use `-f` from the repo root or `cd testing/functional-equivalence && mvn verify -P<stack>`.

Each `mvn verify` invocation brings the stack up via `./run.sh runtime up <stack> functional-equivalence` in a Cucumber `@BeforeAll`, waits for all four services to report healthy, runs the scenarios, then tears down.

Iteration helpers:

- `-DFE_REUSE_STACK=true` — skip the up/down cycle and run against an already-running stack.
- `-Dfe.repo.root=…` — point Cucumber at a different repo checkout.
- `StackProfile.current()` selects the stack from the Maven profile or `fe.stack`; adding a stack requires extending `StackProfile` and runtime/compose wiring, not adding stack-specific feature tags.

## Coverage gate

```bash
./testing/functional-equivalence/coverage-gate.sh unit
./testing/functional-equivalence/coverage-gate.sh cucumber async
./testing/functional-equivalence/coverage-gate.sh cucumber reactive
```

- **Unit-only gate (load-bearing).** Reads each service module's JaCoCo CSV produced by per-service `mvn verify`. Asserts line + branch ≥ 0.90 on every service module on both stacks. Override the threshold with `COVERAGE_THRESHOLD=0.85` etc.
- **Cucumber-only gate.** Aggregates the in-container `.exec` files dropped under `testing-results/functional-equivalence/jacoco/` during an FE run and applies the FE black-box boundary denominator. Every service module on both stacks must clear 0.90 line + branch coverage.

The proof surface is the unit gate, the same source Cucumber scenarios passing on both stacks, the Cucumber coverage gate, and per-service test-count parity. Current counts and per-module measurements live only in [`../RESULTS.md`](../RESULTS.md) §1.

The current per-module unit-coverage numbers live in [`../RESULTS.md`](../RESULTS.md) §1.1.

## Related docs

- [`../README.md`](../README.md) — testing surface entry point.
- [`../RESULTS.md`](../RESULTS.md) — FE counts, per-module coverage, scenario distribution, AI-streaming numbers.
- [`../../AGENTS.md`](../../AGENTS.md) — project-wide agent rules; verification scope and count maintenance are in [`../README.md`](../README.md#choose-verification-for-the-change).
- [`../../deployment/README.md`](../../deployment/README.md) — how the `functional-equivalence` profile fits next to `prod` and `benchmark`.
