/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

import java.net.URI;
import java.nio.file.Path;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Optional real PostgreSQL/TLS qualification. Set the MICRONAUT_PG_* variables to run. */
class MicronautDataPostgresIntegrationTest {

	private static final String USER_ID_SELECT = """
			SELECT "users".* FROM "users" WHERE "users"."id" = $1 LIMIT 2
			""";
	private static final String TWEET_ID_SELECT = """
			SELECT "tweets".* FROM "tweets" WHERE "tweets"."id" = $1 LIMIT 2
			""";
	private static final String LIKE_ID_SELECT = """
			SELECT "likes".* FROM "likes" WHERE "likes"."id" = $1 LIMIT 2
			""";

	@Test
	void usesGeneratedRepositoriesAndSpiOnOneTlsPoolWithRollback() throws Exception {
		String url = System.getenv("MICRONAUT_PG_URL");
		Assumptions.assumeTrue(url != null && !url.isBlank(), "MICRONAUT_PG_URL is not configured");
		SqlSettings settings = new SqlSettings(URI.create(url), required("MICRONAUT_PG_USERNAME"),
			required("MICRONAUT_PG_PASSWORD"), Integer.parseInt(System.getenv().getOrDefault("MICRONAUT_PG_POOL_SIZE", "7")),
			System.getenv().getOrDefault("MICRONAUT_PG_SSL_MODE", "verify-full"),
			Path.of(required("MICRONAUT_PG_SSL_ROOT_CERT")).toAbsolutePath().toString());

		UUID userId = UUID.randomUUID();
		UUID tweetId = UUID.randomUUID();
		UUID likeId = UUID.randomUUID();
		LocalDateTime now = LocalDateTime.now().withNano(0);
		try (MicronautDataSqlProvider provider = MicronautDataSqlProvider.open(settings)) {
			AsyncSqlProvider.Session session = await(provider.acquire());
			try {
				assertEquals("PostgreSQL", provider.connectionFactoryMetadataName());
				QueryResult fallback = await(session.execute("SELECT $1::integer AS answer",
						List.of(new Parameter(42, Integer.class))));
				assertEquals(1, fallback.rows().size());
				assertEquals(42, ((Number) fallback.rows().getFirst().getFirst()).intValue());
				await(session.execute("INSERT INTO users (id,user_name,email,biography,password,birth_date,created_at,"
						+ "is_private,profile_picture_id) VALUES ($1,$2,$3,'','fixture',DATE '2000-01-01',$4,FALSE,NULL)",
						List.of(new Parameter(userId, UUID.class), new Parameter("mn-" + userId, String.class),
							new Parameter("mn-" + userId + "@example.test", String.class), new Parameter(now, LocalDateTime.class))));
				await(session.execute("INSERT INTO tweets (id,user_id,version,content,created_at,media_ids) "
						+ "VALUES ($1,$2,NULL,'micronaut fixture',$3,NULL)",
						List.of(new Parameter(tweetId, UUID.class), new Parameter(userId, UUID.class),
							new Parameter(now, LocalDateTime.class))));
				await(session.execute("INSERT INTO likes (id,user_id,likeable_id,likeable_type,created_at) "
						+ "VALUES ($1,$2,$3,'TWEET',$4)",
						List.of(new Parameter(likeId, UUID.class), new Parameter(userId, UUID.class),
							new Parameter(tweetId, UUID.class), new Parameter(now, LocalDateTime.class))));

				await(session.begin());
				QueryResult transactionalLookup = await(session.execute(USER_ID_SELECT,
						List.of(new Parameter(userId, UUID.class))));
				assertEquals(userId, transactionalLookup.rows().getFirst().getFirst());
				UUID rollbackId = UUID.randomUUID();
				UUID rollbackTarget = UUID.randomUUID();
				await(session.execute("INSERT INTO likes (id,user_id,likeable_id,likeable_type,created_at) "
						+ "VALUES ($1,$2,$3,'TWEET',$4)",
						List.of(new Parameter(rollbackId, UUID.class), new Parameter(userId, UUID.class),
							new Parameter(rollbackTarget, UUID.class), new Parameter(now, LocalDateTime.class))));
				await(session.rollback());
				QueryResult rolledBack = await(session.execute("SELECT count(*) AS total FROM likes WHERE id=$1",
						List.of(new Parameter(rollbackId, UUID.class))));
				assertEquals(0L, ((Number) rolledBack.rows().getFirst().getFirst()).longValue());
				assertEquals(0, provider.repositories().dispatchedReads(),
						"primary-key reads inside the transaction must stay on its bound SQL session");
			}
			finally {
				await(session.close());
			}

			AsyncSqlProvider.Session reads = await(provider.acquire());
			try {
				QueryResult user = await(reads.execute(USER_ID_SELECT,
						List.of(new Parameter(userId, UUID.class))));
				QueryResult tweet = await(reads.execute(TWEET_ID_SELECT,
						List.of(new Parameter(tweetId, UUID.class))));
				QueryResult like = await(reads.execute(LIKE_ID_SELECT,
						List.of(new Parameter(likeId, UUID.class))));
				assertEquals(userId, user.rows().getFirst().getFirst());
				assertEquals(tweetId, tweet.rows().getFirst().getFirst());
				assertNull(tweet.rows().getFirst().get(2), "Flyway permits null tweet.version");
				assertNull(tweet.rows().getFirst().get(5), "Flyway permits null tweet.media_ids");
				assertEquals(likeId, like.rows().getFirst().getFirst());
				assertEquals(3, provider.repositories().dispatchedReads(),
						"the exact standard lookups must execute through generated Micronaut Data repositories");
			}
			finally {
				await(reads.close());
			}

			assertEquals(userId, Mono.from(provider.repositories().users().findById(userId))
				.block(Duration.ofSeconds(10)).id());

			AsyncSqlProvider.Session cleanup = await(provider.acquire());
			try {
				await(cleanup.execute("DELETE FROM likes WHERE id=$1", List.of(new Parameter(likeId, UUID.class))));
				await(cleanup.execute("DELETE FROM tweets WHERE id=$1", List.of(new Parameter(tweetId, UUID.class))));
				await(cleanup.execute("DELETE FROM users WHERE id=$1", List.of(new Parameter(userId, UUID.class))));
			}
			finally {
				await(cleanup.close());
			}
		}
	}

	private static String required(String name) {
		String value = System.getenv(name);
		if (value == null || value.isBlank()) {
			throw new IllegalStateException(name + " must be set when MICRONAUT_PG_URL is configured");
		}
		return value;
	}

	private static <T> T await(CompletionStage<T> stage) throws Exception {
		return stage.toCompletableFuture().get(20, TimeUnit.SECONDS);
	}
}
