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

The runner uses `JAVA_HOME=/tmp/tweebyte-tools/jdk25`, the repository Maven
wrapper, the configured Maven proxy/truststore, and the campaign Maven cache.
The JUnit `@QuarkusTest` launches the actual REST application in the JVM; no
mock PgPool or substitute adapter is used.
