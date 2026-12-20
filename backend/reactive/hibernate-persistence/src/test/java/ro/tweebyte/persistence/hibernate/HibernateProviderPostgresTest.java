package ro.tweebyte.persistence.hibernate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Real PostgreSQL proof. Set HIBERNATE_PROVIDER_TEST=1 and the connection variables to run. */
class HibernateProviderPostgresTest {
	private static final Duration TIMEOUT = Duration.ofSeconds(30);

	@ParameterizedTest
	@ValueSource(strings = {HibernateProviderFactory.STAGE, HibernateProviderFactory.MUTINY})
	void verifiesTheLivePostgresCertificateAndServerName(String profile) throws Exception {
		Assumptions.assumeTrue("VERIFY_FULL".equals(System.getenv("HIBERNATE_PROVIDER_TEST_SSL_MODE")));
		URI trusted = URI.create(required("HIBERNATE_PROVIDER_TEST_URI"));
		String ca = required("HIBERNATE_PROVIDER_TEST_SSL_ROOT_CERT");
		assertEquals(List.of(List.of(true)), serverTls(profile, trusted, ca, "VERIFY_FULL").rows());

		Exception wrongCa = assertThrows(Exception.class,
				() -> serverTls(profile, trusted, required("HIBERNATE_PROVIDER_TEST_OTHER_CA"), "VERIFY_FULL"));
		assertTrue(isTlsHandshakeFailure(wrongCa), wrongCa::toString);
		URI alias = URI.create(required("HIBERNATE_PROVIDER_TEST_OTHER_HOST_URI"));
		assertEquals(List.of(List.of(true)), serverTls(profile, alias, ca, "VERIFY_CA").rows());
		Exception wrongName = assertThrows(Exception.class, () -> serverTls(profile, alias, ca, "VERIFY_FULL"));
		assertTrue(isTlsHandshakeFailure(wrongName), wrongName::toString);
	}

	private static AsyncSqlProvider.QueryResult serverTls(String profile, URI uri, String ca, String mode) throws Exception {
		SqlSettings settings = new SqlSettings(uri, required("HIBERNATE_PROVIDER_TEST_USER"),
				required("HIBERNATE_PROVIDER_TEST_PASSWORD"), 2, mode, ca);
		try (AsyncSqlProvider provider = new HibernateProviderFactory().open(profile, settings);
				SessionGuard guard = openSession(provider)) {
			return await(guard.session.execute("SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()", List.of()));
		}
	}

	private static boolean isTlsHandshakeFailure(Throwable failure) {
		for (Throwable cause = failure; cause != null; cause = cause.getCause()) {
			// Vert.x 5.1.10 InitiateSslHandler reports a stackless VertxException on SSL upgrade failure.
			if (cause instanceof javax.net.ssl.SSLHandshakeException || cause instanceof java.security.cert.CertificateException
					|| (cause instanceof io.vertx.core.VertxException && "SSL handshake failed".equals(cause.getMessage()))) {
				return true;
			}
		}
		return false;
	}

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
			qualifyFlywayTweetMedia(settings, stage);
			qualifyFlywayInteractionCounts(settings, stage);
			qualifyCrossThreadConcurrentSessions(settings, stage);
			qualifySessionAndProviderClose(settings, stage);
		}
	}

	private static void qualifyFlywayTweetMedia(SqlSettings settings, boolean stage) throws Exception {
		try (HibernateProvider provider = (HibernateProvider) HibernateProvider.open(settings, stage);
			SessionGuard guard = openSession(provider)) {
			UUID id = UUID.randomUUID();
			UUID attachment = UUID.randomUUID();
			AsyncSqlProvider.Session session = guard.session;
			await(session.begin());
			await(session.execute("INSERT INTO tweets (id, user_id, version, content, created_at, media_ids)"
				+ " VALUES ($1, $2, 0, 'fixture', CURRENT_TIMESTAMP, $3)", List.of(
					new AsyncSqlProvider.Parameter(id, UUID.class),
					new AsyncSqlProvider.Parameter(UUID.randomUUID(), UUID.class),
					new AsyncSqlProvider.Parameter(new UUID[] { attachment }, UUID[].class))));
			AsyncSqlProvider.QueryResult fetched = await(session.execute(
				"SELECT \"tweets\".* FROM \"tweets\" WHERE \"tweets\".\"id\" = $1 LIMIT 2",
				List.of(new AsyncSqlProvider.Parameter(id, UUID.class))));
			assertEquals(List.of("id", "user_id", "version", "content", "created_at", "media_ids"), fetched.columns());
			org.junit.jupiter.api.Assertions.assertArrayEquals(new UUID[] { attachment },
				(UUID[]) fetched.rows().getFirst().getLast());
			await(session.rollback());
		}
	}

	private static void qualifySessionAndProviderClose(SqlSettings settings, boolean stage) throws Exception {
		String profile = stage ? HibernateProviderFactory.STAGE : HibernateProviderFactory.MUTINY;
		AsyncSqlProvider provider = new HibernateProviderFactory().open(profile, settings);
		try (provider) {
			UUID id = UUID.randomUUID();
			try (SessionGuard guard = openSession(provider)) {
				AsyncSqlProvider.Session session = guard.session;
				assertThrows(ExecutionException.class, () -> await(session.commit()));
				await(session.begin());
				assertThrows(ExecutionException.class, () -> await(session.begin()));
				await(session.execute("INSERT INTO hibernate_provider_check(id,value) VALUES ($1,$2)",
					List.of(new AsyncSqlProvider.Parameter(id, UUID.class),
						new AsyncSqlProvider.Parameter("closed transaction", String.class))));
				await(session.close());
			}
			assertEquals(0L, count(provider, id), "Closing a session must roll back an unfinished transaction");
		}
		provider.close();
		assertThrows(ExecutionException.class, () -> await(provider.acquire()));
	}

	private static void qualifyFlywayInteractionCounts(SqlSettings settings, boolean stage) throws Exception {
		try (HibernateProvider provider = (HibernateProvider) HibernateProvider.open(settings, stage);
			SessionGuard guard = openSession(provider)) {
			for (String table : List.of("follows", "likes", "retweets")) {
				AsyncSqlProvider.QueryResult result = await(guard.session.execute(
					"SELECT COUNT(\"" + table + "\".\"id\") FROM \"" + table + "\"", List.of()));
				assertEquals(List.of("count"), result.columns(), table);
				assertEquals(1, result.rows().size(), table);
				org.junit.jupiter.api.Assertions.assertTrue(result.rows().getFirst().getFirst() instanceof Number, table);
			}
			UUID follower = UUID.randomUUID();
			UUID followed = UUID.randomUUID();
			await(guard.session.begin());
			await(guard.session.execute("INSERT INTO follows (id, follower_id, followed_id, status, created_at)"
				+ " VALUES ($1, $2, $3, 'ACCEPTED', CURRENT_TIMESTAMP)",
				List.of(new AsyncSqlProvider.Parameter(UUID.randomUUID(), UUID.class),
					new AsyncSqlProvider.Parameter(follower, UUID.class),
					new AsyncSqlProvider.Parameter(followed, UUID.class))));
			AsyncSqlProvider.QueryResult distinct = await(guard.session.execute(
				"SELECT DISTINCT f.followed_id FROM follows f WHERE f.follower_id = $1",
				List.of(new AsyncSqlProvider.Parameter(follower, UUID.class))));
			assertEquals(List.of("followed_id"), distinct.columns());
			assertEquals(List.of(List.of(followed)), distinct.rows());
			assertEquals(List.of(List.of(1)), await(guard.session.execute("SELECT 1", List.of())).rows());
			await(guard.session.rollback());
		}
	}

	private static void qualifyCrossThreadConcurrentSessions(SqlSettings settings, boolean stage) throws Exception {
		try (HibernateProvider provider = (HibernateProvider) HibernateProvider.open(settings, stage)) {
			List<CompletableFuture<Void>> checks = new java.util.ArrayList<>();
			for (int i = 0; i < 12; i++) {
				checks.add(CompletableFuture.supplyAsync(() -> provider.acquire().toCompletableFuture().join())
					.thenCompose(session -> CompletableFuture.supplyAsync(() -> session.execute(
						"SELECT COUNT(*) AS total FROM hibernate_provider_check", List.of()))
						.thenCompose(query -> query)
						.thenCompose(result -> {
							org.junit.jupiter.api.Assertions.assertEquals(List.of("total"), result.columns());
							return session.close();
						})).toCompletableFuture());
			}

			List<UUID> ids = List.of(UUID.randomUUID(), UUID.randomUUID());
			try (SessionGuard guard = openSession(provider)) {
				AsyncSqlProvider.QueryResult unnested = await(guard.session.execute(
					"SELECT t.id AS tweet_id FROM unnest(CAST($1 AS uuid[])) AS t(id)",
					List.of(new AsyncSqlProvider.Parameter(ids, UUID[].class))));
				assertEquals(List.of("tweet_id"), unnested.columns());
				assertEquals(ids, unnested.rows().stream().map(row -> (UUID) row.getFirst()).toList());
			}
			CompletableFuture.allOf(checks.toArray(CompletableFuture[]::new)).get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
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
