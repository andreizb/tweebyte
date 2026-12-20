# Micronaut Data R2DBC provider

This module is the `micronaut` implementation of `AsyncSqlProvider`. It starts an
independent Micronaut context from the existing service connection settings and
owns a Micronaut-managed PostgreSQL R2DBC pool. Micronaut Data repositories and
the provider's SQL sessions resolve the same pool. Pool size and TLS options come
from `SqlSettings`; the provider accepts PostgreSQL `disable`, `allow`, `prefer`,
`require`, `verify-ca`, and `verify-full` modes (including underscore spellings).

Micronaut Data's compile-time repositories cover simple primary-key lookups in
the existing `users`, `tweets`, and `likes` tables. The SQL adapter dispatches only
the captured Spring Data form `SELECT "<table>".* FROM "<table>" WHERE
"<table>"."id" = $1 LIMIT 2`, and only outside a transaction. It maps repository
results back to the Flyway column order. Any other query falls through to the session's
R2DBC SQL executor. During a transaction, every statement stays on the same
physical session, so transactional update, interaction, and cleanup paths retain
their connection affinity.

This boundary does not claim that Spring transaction annotations bind Micronaut
transactions. Micronaut Data is the query implementation for the three verified
lookup shapes; the SPI session executor remains the persistence path for all other
queries and for transaction-scoped work. The repositories map the public Tweebyte
schema only.

The unit test exercises context and generated repository registration without a
database. `MicronautDataPostgresIntegrationTest` additionally verifies real TLS
PostgreSQL fallback SQL, repository dispatch, transaction affinity, and rollback
when the `MICRONAUT_PG_*` environment variables are configured.
