package ro.tweebyte.persistence.hibernate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Real PostgreSQL proof. Set HIBERNATE_PROVIDER_TEST=1 and the connection variables to run. */
class HibernateProviderPostgresTest {
	private static final Duration TIMEOUT = Duration.ofSeconds(30);

	@Test
	void bothApisExecuteOnPostgresAndPreserveTransactionSemantics() throws Exception {
		String uri = System.getenv("HIBERNATE_PROVIDER_TEST_URI");
		Assumptions.assumeTrue("1".equals(System.getenv("HIBERNATE_PROVIDER_TEST")) && uri != null,
			"Set HIBERNATE_PROVIDER_TEST=1 and HIBERNATE_PROVIDER_TEST_URI to run PostgreSQL qualification");
		SqlSettings settings = new SqlSettings(URI.create(uri), required("HIBERNATE_PROVIDER_TEST_USER"),
			required("HIBERNATE_PROVIDER_TEST_PASSWORD"), 4,
			System.getenv().getOrDefault("HIBERNATE_PROVIDER_TEST_SSL_MODE", "disable"),
			System.getenv("HIBERNATE_PROVIDER_TEST_SSL_ROOT_CERT"));
		for (boolean stage : List.of(true, false)) {
			qualify(settings, stage);
			qualifyFlywayUsers(settings, stage);
		}
	}

	private static void qualifyFlywayUsers(SqlSettings settings, boolean stage) throws Exception {
		try (HibernateProvider provider = (HibernateProvider) HibernateProvider.open(settings, stage);
			SessionGuard guard = openSession(provider)) {
			AsyncSqlProvider.Session session = guard.session;
			UUID id = UUID.randomUUID();
			await(session.begin());
			await(session.execute("INSERT INTO users (id, user_name, email, biography, password, is_private, birth_date, created_at)"
				+ " VALUES ($1, $2, $3, '', 'fixture', false, DATE '2000-01-01', CURRENT_TIMESTAMP)", List.of(
					new AsyncSqlProvider.Parameter(id, UUID.class),
					new AsyncSqlProvider.Parameter("hr-" + id, String.class),
					new AsyncSqlProvider.Parameter("hr-" + id + "@example.test", String.class))));
			AsyncSqlProvider.QueryResult fetched = await(session.execute(
				"SELECT \"users\".* FROM \"users\" WHERE \"users\".\"id\" = $1 LIMIT 2",
				List.of(new AsyncSqlProvider.Parameter(id, UUID.class))));
			assertEquals(List.of("id", "user_name", "email", "biography", "password", "is_private", "birth_date", "created_at", "profile_picture_id"),
				fetched.columns());
			assertEquals(1, fetched.rows().size());
			assertEquals(id, fetched.rows().getFirst().getFirst());
			await(session.rollback());
		}
	}

	private static void qualify(SqlSettings settings, boolean stage) throws Exception {
		try (HibernateProvider provider = (HibernateProvider) HibernateProvider.open(settings, stage)) {
			try (SessionGuard setup = openSession(provider)) {
				await(setup.session.execute("CREATE TABLE IF NOT EXISTS hibernate_provider_check (id UUID PRIMARY KEY, value TEXT UNIQUE NOT NULL, nullable_value TEXT)", List.of()));
				await(setup.session.execute("ALTER TABLE hibernate_provider_check ADD COLUMN IF NOT EXISTS nullable_value TEXT", List.of()));
				await(setup.session.execute("DELETE FROM hibernate_provider_check", List.of()));
			}

			java.util.UUID committedId = java.util.UUID.randomUUID();
			try (SessionGuard guard = openSession(provider)) {
				AsyncSqlProvider.Session session = guard.session;
				await(session.begin());
				AsyncSqlProvider.QueryResult returned = await(session.execute(
					"INSERT INTO hibernate_provider_check(id,value) VALUES ($1,$2) RETURNING id,value",
					List.of(new AsyncSqlProvider.Parameter(committedId, java.util.UUID.class),
						new AsyncSqlProvider.Parameter("committed", String.class))));
				assertEquals(List.of("id", "value"), returned.columns());
				assertEquals(committedId, returned.rows().get(0).get(0));
				await(session.commit());
				AsyncSqlProvider.QueryResult updated = await(session.execute(
					"UPDATE hibernate_provider_check SET value=$1 WHERE id=$2",
					List.of(new AsyncSqlProvider.Parameter("updated", String.class),
						new AsyncSqlProvider.Parameter(committedId, java.util.UUID.class))));
				assertEquals(1L, updated.rowsUpdated());
				AsyncSqlProvider.QueryResult nulled = await(session.execute(
					"UPDATE hibernate_provider_check SET nullable_value=$1 WHERE id=$2",
					List.of(new AsyncSqlProvider.Parameter(null, String.class),
						new AsyncSqlProvider.Parameter(committedId, java.util.UUID.class))));
				assertEquals(1L, nulled.rowsUpdated());
				java.util.UUID cteId = java.util.UUID.randomUUID();
				AsyncSqlProvider.QueryResult cte = await(session.execute(
					"WITH removed AS (DELETE FROM hibernate_provider_check WHERE id=$1 RETURNING id) " +
						"INSERT INTO hibernate_provider_check(id,value) VALUES ($2,$3)",
					List.of(new AsyncSqlProvider.Parameter(committedId, java.util.UUID.class),
						new AsyncSqlProvider.Parameter(cteId, java.util.UUID.class),
						new AsyncSqlProvider.Parameter("cte-write", String.class))));
				assertEquals(1L, cte.rowsUpdated(), "CTE RETURNING is inner to an outer INSERT, so this is an update count");
				assertEquals(1L, count(provider, cteId));
			}

			java.util.UUID rolledBackId = java.util.UUID.randomUUID();
			try (SessionGuard guard = openSession(provider)) {
				AsyncSqlProvider.Session session = guard.session;
				await(session.begin());
				await(session.execute("INSERT INTO hibernate_provider_check(id,value) VALUES ($1,$2)",
					List.of(new AsyncSqlProvider.Parameter(rolledBackId, java.util.UUID.class),
						new AsyncSqlProvider.Parameter("rolled back", String.class))));
				await(session.rollback());
			}
			assertEquals(0L, count(provider, rolledBackId));

			java.util.UUID abortedId = java.util.UUID.randomUUID();
			try (SessionGuard guard = openSession(provider)) {
				AsyncSqlProvider.Session session = guard.session;
				await(session.begin());
				await(session.execute("INSERT INTO hibernate_provider_check(id,value) VALUES ($1,$2)",
					List.of(new AsyncSqlProvider.Parameter(abortedId, java.util.UUID.class),
						new AsyncSqlProvider.Parameter("aborted", String.class))));
				ExecutionException constraintFailure = assertThrows(ExecutionException.class, () -> await(session.execute(
					"INSERT INTO hibernate_provider_check(id,value) VALUES ($1,$2)",
					List.of(new AsyncSqlProvider.Parameter(java.util.UUID.randomUUID(), java.util.UUID.class),
						new AsyncSqlProvider.Parameter("cte-write", String.class)))));
				assertEquals("23505", ((ro.tweebyte.persistence.spi.SqlFailure) constraintFailure.getCause()).sqlState());
			}
			assertEquals(0L, count(provider, abortedId));
		}
	}

	private static long count(AsyncSqlProvider provider, java.util.UUID id) throws Exception {
		try (SessionGuard guard = openSession(provider)) {
			AsyncSqlProvider.QueryResult result = await(guard.session.execute(
				"SELECT count(*) AS total FROM hibernate_provider_check WHERE id=$1",
				List.of(new AsyncSqlProvider.Parameter(id, java.util.UUID.class))));
			return ((Number) result.rows().getFirst().getFirst()).longValue();
		}
	}

	private static String required(String name) {
		String value = System.getenv(name);
		if (value == null || value.isBlank()) throw new IllegalStateException("Missing " + name);
		return value;
	}

	private static SessionGuard openSession(AsyncSqlProvider provider) throws Exception {
		return new SessionGuard(await(provider.acquire()));
	}

	private static final class SessionGuard implements AutoCloseable {
		private final AsyncSqlProvider.Session session;
		private SessionGuard(AsyncSqlProvider.Session session) { this.session = session; }
		@Override public void close() throws Exception { await(this.session.close()); }
	}

	private static <T> T await(java.util.concurrent.CompletionStage<T> stage) throws Exception {
		return stage.toCompletableFuture().get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
	}
}
