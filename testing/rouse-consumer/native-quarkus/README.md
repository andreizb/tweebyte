# Public native Quarkus PostgreSQL fixture

This standalone Maven module starts a real Quarkus JVM application, injects the
Quarkus reactive `PgPool`, and exercises CRUD, owner-checked mutations, filtered
queries, and rollback through HTTP against PostgreSQL. It is independent of
Rouse binaries and private compatibility documentation; passing these tests is
only evidence for this public fixture.

The table and test data contract match `testing/rouse-consumer`: table
`rouse_fixture_posts`, generated identity, unique idempotency key, timestamp,
and author/created ordering. The runner starts its own PostgreSQL 16.4 container.

```bash
./testing/rouse-consumer/native-quarkus/run.sh
```

Run with a JDK 25 and access to Maven repositories and the PostgreSQL container
image. The runner uses the repository Maven wrapper. For a custom environment,
set `MAVEN_SETTINGS`, `MAVEN_REPO_LOCAL`, or `JAVA_TRUSTSTORE` as needed. JUnit
`@QuarkusTest` launches the REST application in the JVM with the real PgPool.

With a GraalVM JDK 25 and the native C toolchain, run the same fixture as a
Native Image. This command builds and starts the native executable and checks
the HTTP responses and transaction rollback on a fresh PostgreSQL database.

```bash
./testing/rouse-consumer/native-quarkus/run.sh --native
```
