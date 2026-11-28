/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.IntStream;

import io.r2dbc.pool.ConnectionPool;
import io.r2dbc.spi.Connection;
import io.r2dbc.spi.Parameters;
import io.r2dbc.spi.R2dbcType;
import io.r2dbc.spi.Result;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import org.reactivestreams.Subscription;
import org.springframework.boot.autoconfigure.AutoConfigurations;
import org.springframework.boot.r2dbc.autoconfigure.R2dbcAutoConfiguration;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.r2dbc.connection.R2dbcTransactionManager;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.BaseSubscriber;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class JooqPostgresTest {

	private static final String JDBC_URL = Objects.requireNonNull(System.getenv("ROUSE_PG_URL"), "ROUSE_PG_URL");

	private static final String USER = Objects.requireNonNull(System.getenv("ROUSE_PG_USER"), "ROUSE_PG_USER");

	private static final String PASSWORD = Objects.requireNonNull(System.getenv("ROUSE_PG_PASSWORD"), "ROUSE_PG_PASSWORD");

	private static final LocalDateTime NOW = LocalDateTime.of(2026, 1, 1, 12, 0);

	private static final Duration TIMEOUT = Duration.ofSeconds(20);

	@BeforeAll
	static void applyActualServiceMigrations() {
		for (String schema : List.of("fixture_users", "fixture_tweets", "fixture_interactions")) {
			Flyway flyway = Flyway.configure().dataSource(JDBC_URL, USER, PASSWORD).defaultSchema(schema)
				.locations("classpath:db/" + schema).load();
			flyway.migrate();
			flyway.validate();
		}
	}

	@Test
	void appProfileRunsDomainWritesQueriesAndRollbacksThroughJooq() {
		application().run(context -> {
				DatabaseClient client = context.getBean(DatabaseClient.class);
				assertThat(client.getConnectionFactory()).isInstanceOf(JooqConnectionFactory.class);
				var tx = TransactionalOperator.create(context.getBean(R2dbcTransactionManager.class));
				verifyUserWrites(client, tx);
				verifyTweetWrites(client, tx);
				verifyInteractionWrites(client, tx);
			});
	}

	@Test
	void statementBindingAndResultMetadataUseTheR2dbcContract() {
		application().run(context -> {
			var factory = context.getBean(DatabaseClient.class).getConnectionFactory();
			assertThat(factory.getMetadata().getName()).isNotBlank();
			Connection connection = Mono.from(factory.create()).block(TIMEOUT);
			assertThat(connection).isNotNull();
			try {
				assertThat(connection).isEqualTo(connection);
				assertThat(connection.hashCode()).isEqualTo(connection.hashCode());
				var statement = connection.createStatement("SELECT $1 + $1 AS doubled, CAST($2 AS text) AS optional")
					.bind("$1", Parameters.in(R2dbcType.INTEGER, 7)).bindNull("$2", String.class);
				var rows = Flux.from(statement.execute()).concatMap(result -> result.map((row, metadata) -> {
					assertThat(row.get(0, Integer.class)).isEqualTo(14);
					assertThat(row.get("doubled", Integer.class)).isEqualTo(14);
					assertThat(row.get("optional", String.class)).isNull();
					assertThat(metadata.getColumnMetadata(0).getName()).isEqualTo("doubled");
					assertThat(metadata.getColumnMetadata("doubled").getJavaType()).isEqualTo(Integer.class);
					assertThat(metadata.getColumnMetadata("doubled").getType().getJavaType()).isEqualTo(Integer.class);
					assertThat(metadata.getColumnMetadata("doubled").getType().getName()).isNotBlank();
					assertThat(metadata.getColumnMetadatas()).hasSize(2);
					assertThatThrownBy(() -> metadata.getColumnMetadata("missing"))
						.isInstanceOf(IllegalArgumentException.class);
					return row.get(0, Integer.class);
				})).collectList().block(TIMEOUT);
				assertThat(rows).containsExactly(14);
				assertThatThrownBy(() -> connection.createStatement("SELECT $1").bind("invalid", 1))
					.isInstanceOf(IllegalArgumentException.class);
				assertThatThrownBy(() -> Flux.from(connection.createStatement("SELECT $1").execute())
					.collectList().block(TIMEOUT)).isInstanceOf(IllegalStateException.class)
					.hasMessageContaining("Missing PostgreSQL binding");
			}
			finally {
				Mono.from(connection.close()).block(TIMEOUT);
			}
		});
	}

	@Test
	void batchesGeneratedValuesAndResultSegmentsUseTheSameConnection() {
		application().run(context -> {
			Connection connection = Mono.from(context.getBean(DatabaseClient.class).getConnectionFactory().create())
				.block(TIMEOUT);
			assertThat(connection).isNotNull();
			try {
				var ddl = connection.createStatement("CREATE TEMP TABLE jooq_spi_fixture "
						+ "(id integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, value text)");
				Flux.from(ddl.execute()).concatMap(Result::getRowsUpdated).collectList().block(TIMEOUT);
				var insert = connection.createStatement("INSERT INTO jooq_spi_fixture(value) VALUES ($1)")
					.bind(0, "first").add().bindNull(0, String.class);
				assertThat(Flux.from(insert.execute()).concatMap(Result::getRowsUpdated).collectList().block(TIMEOUT))
					.containsExactly(1L, 1L);
				var generated = connection.createStatement("INSERT INTO jooq_spi_fixture(value) VALUES ($1)")
					.bind(0, "third").returnGeneratedValues("id");
				assertThat(Flux.from(generated.execute()).concatMap(result -> result.map((row, metadata) ->
						row.get("id", Integer.class))).collectList().block(TIMEOUT)).containsExactly(3);
				var batch = connection.createBatch().add("UPDATE jooq_spi_fixture SET value = 'updated' WHERE id = 1")
					.add("DELETE FROM jooq_spi_fixture WHERE id = 2");
				assertThat(Flux.from(batch.execute()).concatMap(Result::getRowsUpdated).collectList().block(TIMEOUT))
					.containsExactly(1L, 1L);
				var update = connection.createStatement("UPDATE jooq_spi_fixture SET value = 'again' WHERE id = 3");
				assertThat(Flux.from(update.execute())
					.concatMap(result -> result.filter(segment -> segment instanceof Result.UpdateCount)
						.flatMap(segment -> Mono.just(((Result.UpdateCount) segment).value())))
					.collectList().block(TIMEOUT)).containsExactly(1L);
				var select = connection.createStatement("SELECT id FROM jooq_spi_fixture ORDER BY id");
				assertThat(Flux.from(select.execute())
					.concatMap(result -> result.filter(segment -> segment instanceof Result.RowSegment)
						.flatMap(segment -> Mono.just(((Result.RowSegment) segment).row().get("id", Integer.class))))
					.collectList().block(TIMEOUT)).containsExactly(1, 3);
			}
			finally {
				Mono.from(connection.close()).block(TIMEOUT);
			}
		});
	}

	@Test
	void slowDemandAndCancelReturnTheConnectionAndPerReadReleasesBetweenQueries() throws InterruptedException {
		application().run(context -> {
			var client = context.getBean(DatabaseClient.class);
			var pool = context.getBean(ConnectionPool.class);
			var metrics = pool.getMetrics().orElseThrow();
			var delivered = new AtomicInteger();
			var duringSlowRead = new AtomicInteger();
			var rows = client.sql("SELECT i FROM generate_series(1, 128) AS series(i)")
				.filter(statement -> statement.fetchSize(1)).mapValue(Integer.class).all()
				.doOnNext(ignored -> delivered.incrementAndGet());
			StepVerifier.create(rows, 0).thenRequest(1).expectNext(1)
				.expectNoEvent(Duration.ofMillis(150)).then(() -> {
					assertThat(delivered.get()).isEqualTo(1);
					duringSlowRead.set(metrics.acquiredSize());
				}).thenCancel().verify(TIMEOUT);
			awaitReleased(pool);
			for (int row = 1; row <= 3; row++) {
				assertThat(client.sql("SELECT CAST(:row AS integer)").bind("row", row).mapValue(Integer.class).one()
					.block(TIMEOUT)).isEqualTo(row);
				awaitReleased(pool);
			}
			System.out.printf("jOOQ slow-read probe: delivered=%d, acquiredAtPause=%d, acquiredAfterCancelAndPerRead=%d%n",
					delivered.get(), duringSlowRead.get(), metrics.acquiredSize());
		});
	}

	/** Controlled native jOOQ proof; not a production load benchmark or a Rouse comparison. */
	@Test
	@EnabledIfSystemProperty(named = "tweebyte.slowProbe", matches = "true")
	void controlledSlowReadAndPerReadMeasurement() {
		application().withPropertyValues("spring.r2dbc.pool.initial-size=0", "spring.r2dbc.pool.max-size=1")
			.run(context -> {
				var client = context.getBean(DatabaseClient.class);
				var pool = context.getBean(ConnectionPool.class);
				var expected = IntStream.rangeClosed(1, 32).boxed().toList();
				System.out.println("native-jooq setup: one warm-up per mode, 5 alternating pairs, 32 ordered bound rows, "
						+ "pool initial=0 max=1, 5ms between reads. Delivery intervals include pauses and first-row startup. "
						+ "Throughput ends at the last row. Quantiles use nearest rank.");
				try (var scheduler = Executors.newSingleThreadScheduledExecutor()) {
					assertThat(measureCursor(client, pool, scheduler).rows()).isEqualTo(expected);
					assertThat(measurePerRead(client, pool).rows()).isEqualTo(expected);
					var cursorThroughputs = new ArrayList<Double>();
					var perReadThroughputs = new ArrayList<Double>();
					for (int repetition = 1; repetition <= 5; repetition++) {
						SlowMeasurement cursor;
						SlowMeasurement perRead;
						if (repetition % 2 == 1) {
							cursor = measureCursor(client, pool, scheduler);
							perRead = measurePerRead(client, pool);
						}
						else {
							perRead = measurePerRead(client, pool);
							cursor = measureCursor(client, pool, scheduler);
						}
						assertThat(cursor.rows()).isEqualTo(expected);
						assertThat(perRead.rows()).isEqualTo(expected);
						assertThat(cursor.occupiedDuringPause()).isEqualTo(1);
						assertThat(perRead.occupiedDuringPause()).isZero();
						assertThat(cursor.occupiedAfter()).isZero();
						assertThat(perRead.occupiedAfter()).isZero();
						cursorThroughputs.add(cursor.rowsPerSecond());
						perReadThroughputs.add(perRead.rowsPerSecond());
						printMeasurement("cursor", repetition, cursor);
						printMeasurement("per-read", repetition, perRead);
					}
					System.out.printf("native-jooq throughput range rows/s cursor=%.2f..%.2f per-read=%.2f..%.2f (5 repetitions; range, not confidence interval)%n",
							cursorThroughputs.stream().mapToDouble(Double::doubleValue).min().orElseThrow(),
							cursorThroughputs.stream().mapToDouble(Double::doubleValue).max().orElseThrow(),
							perReadThroughputs.stream().mapToDouble(Double::doubleValue).min().orElseThrow(),
							perReadThroughputs.stream().mapToDouble(Double::doubleValue).max().orElseThrow());
				}
		});
	}

	private record SlowMeasurement(List<Integer> rows, List<Long> intervals, double rowsPerSecond,
			int occupiedDuringPause, int occupiedAfter) {
	}

	private static SlowMeasurement measureCursor(DatabaseClient client, ConnectionPool pool,
			ScheduledExecutorService scheduler) throws InterruptedException {
		var rows = new ArrayList<Integer>();
		var intervals = new ArrayList<Long>();
		var complete = new CountDownLatch(1);
		var failure = new AtomicReference<Throwable>();
		var occupied = new AtomicInteger(-1);
		long start = System.nanoTime();
		var last = new long[] { start };
		var subscriber = new BaseSubscriber<Integer>() {
			@Override
			protected void hookOnSubscribe(Subscription subscription) {
				request(1);
			}

			@Override
			protected void hookOnNext(Integer value) {
				long now = System.nanoTime();
				intervals.add(now - last[0]);
				last[0] = now;
				rows.add(value);
				scheduler.schedule(() -> {
					occupied.compareAndSet(-1, pool.getMetrics().orElseThrow().acquiredSize());
					request(1);
				}, 5, TimeUnit.MILLISECONDS);
			}

			@Override
			protected void hookOnComplete() {
				complete.countDown();
			}

			@Override
			protected void hookOnError(Throwable error) {
				failure.set(error);
				complete.countDown();
			}
		};
		client.sql("SELECT i FROM generate_series(1, CAST(:maximum AS integer)) AS series(i) ORDER BY i")
			.bind("maximum", 32).filter(statement -> statement.fetchSize(1)).mapValue(Integer.class).all()
			.subscribe(subscriber);
		if (!complete.await(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS)) {
			subscriber.cancel();
			throw new IllegalStateException("Cursor measurement timed out");
		}
		assertThat(failure.get()).as("cursor error").isNull();
		awaitReleased(pool);
		return new SlowMeasurement(List.copyOf(rows), List.copyOf(intervals), rows.size() * 1e9 / (last[0] - start),
				occupied.get(), pool.getMetrics().orElseThrow().acquiredSize());
	}

	private static SlowMeasurement measurePerRead(DatabaseClient client, ConnectionPool pool) throws InterruptedException {
		var rows = new ArrayList<Integer>();
		var intervals = new ArrayList<Long>();
		int occupied = -1;
		long start = System.nanoTime();
		long last = start;
		for (int index = 1; index <= 32; index++) {
			Integer value = client.sql("SELECT i FROM generate_series(1, CAST(:maximum AS integer)) AS series(i) "
					+ "WHERE i = :index ORDER BY i").bind("maximum", 32).bind("index", index)
				.mapValue(Integer.class).one().block(TIMEOUT);
			long now = System.nanoTime();
			intervals.add(now - last);
			last = now;
			rows.add(value);
			awaitReleased(pool);
			if (index < 32) {
				Thread.sleep(5);
				if (occupied < 0) {
					occupied = pool.getMetrics().orElseThrow().acquiredSize();
				}
			}
		}
		awaitReleased(pool);
		return new SlowMeasurement(List.copyOf(rows), List.copyOf(intervals), rows.size() * 1e9 / (last - start),
				occupied, pool.getMetrics().orElseThrow().acquiredSize());
	}

	private static void printMeasurement(String mode, int repetition, SlowMeasurement measurement) {
		var sorted = measurement.intervals().stream().sorted().toList();
		System.out.printf("native-jooq %s rep=%d rows=%d interval_p95_ms=%.3f interval_p99_ms=%.3f rows_per_s=%.2f occupied_pause=%d occupied_after=%d errors=0%n",
				mode, repetition, measurement.rows().size(), sorted.get((int) Math.ceil(sorted.size() * 0.95) - 1) / 1e6,
				sorted.get((int) Math.ceil(sorted.size() * 0.99) - 1) / 1e6, measurement.rowsPerSecond(),
				measurement.occupiedDuringPause(), measurement.occupiedAfter());
	}

	private static void awaitReleased(ConnectionPool pool) throws InterruptedException {
		var metrics = pool.getMetrics().orElseThrow();
		long deadline = System.nanoTime() + TIMEOUT.toNanos();
		while (metrics.acquiredSize() != 0 && System.nanoTime() < deadline) {
			Thread.sleep(20);
		}
		assertThat(metrics.acquiredSize()).isZero();
	}

	private static ApplicationContextRunner application() {
		return new ApplicationContextRunner()
			.withConfiguration(AutoConfigurations.of(R2dbcAutoConfiguration.class, JooqR2dbcConfiguration.class))
			.withInitializer(context -> context.getEnvironment().setActiveProfiles("jooq"))
			.withPropertyValues("spring.r2dbc.url=r2dbc:" + JDBC_URL.substring("jdbc:".length()),
					"spring.r2dbc.username=" + USER, "spring.r2dbc.password=" + PASSWORD);
	}

	private static void verifyUserWrites(DatabaseClient client, TransactionalOperator tx) {
		UUID id = UUID.randomUUID();
		UUID aborted = UUID.randomUUID();
		assertThat(userInsert(client, id, "fixture-user")
			.filter(statement -> statement.returnGeneratedValues("\"id\""))
			.mapValue(UUID.class).one().block(TIMEOUT)).isEqualTo(id);
		assertThatThrownBy(() -> tx.transactional(createUser(client, aborted, "aborted")
			.then(createUser(client, UUID.randomUUID(), "fixture-user"))).block(TIMEOUT))
			.isInstanceOf(DuplicateKeyException.class);
		assertThat(count(client, "fixture_users.users", aborted)).isZero();
		assertThat(client.sql("SELECT user_name FROM fixture_users.users WHERE id = :id").bind("id", id)
			.mapValue(String.class).one().block(TIMEOUT)).isEqualTo("fixture-user");
		assertThat(client.sql("UPDATE fixture_users.users SET biography = 'edited' WHERE id = :id").bind("id", id)
			.fetch().rowsUpdated().block(TIMEOUT)).isEqualTo(1L);
		delete(client, "fixture_users.users", id);
	}

	private static Mono<Long> createUser(DatabaseClient client, UUID id, String name) {
		return userInsert(client, id, name).fetch().rowsUpdated();
	}

	private static DatabaseClient.GenericExecuteSpec userInsert(DatabaseClient client, UUID id, String name) {
		return client.sql("""
				INSERT INTO fixture_users.users(id, user_name, email, biography, password, is_private, birth_date, created_at)
				VALUES (:id, :name, :email, '', 'fixture', false, :birth, :created)
				""").bind("id", id).bind("name", name).bind("email", name + "@example.invalid")
			.bind("birth", LocalDate.of(1990, 1, 1)).bind("created", NOW);
	}

	private static void verifyTweetWrites(DatabaseClient client, TransactionalOperator tx) {
		UUID id = UUID.randomUUID();
		UUID aborted = UUID.randomUUID();
		UUID media = UUID.randomUUID();
		UUID author = UUID.randomUUID();
		assertThat(createTweet(client, id, author, new UUID[] { media }).block(TIMEOUT)).isEqualTo(1L);
		assertThatThrownBy(() -> tx.transactional(createTweet(client, aborted, author, null)
			.then(createTweet(client, id, author, null))).block(TIMEOUT)).isInstanceOf(DuplicateKeyException.class);
		assertThat(count(client, "fixture_tweets.tweets", aborted)).isZero();
		assertThat(client.sql("SELECT media_ids FROM fixture_tweets.tweets WHERE id = :id").bind("id", id)
			.mapValue(UUID[].class).one().block(TIMEOUT)).containsExactly(media);
		assertThat(client.sql("UPDATE fixture_tweets.tweets SET content = 'edited' WHERE id = :id RETURNING content")
			.bind("id", id).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("edited");
		delete(client, "fixture_tweets.tweets", id);
	}

	private static Mono<Long> createTweet(DatabaseClient client, UUID id, UUID author, UUID[] media) {
		var write = client.sql("""
				INSERT INTO fixture_tweets.tweets(id, user_id, content, created_at, media_ids)
				VALUES (:id, :author, 'tweet', :created, :media)
				""").bind("id", id).bind("author", author).bind("created", NOW);
		return (media == null ? write.bindNull("media", UUID[].class) : write.bind("media", media)).fetch().rowsUpdated();
	}

	private static void verifyInteractionWrites(DatabaseClient client, TransactionalOperator tx) {
		UUID id = UUID.randomUUID();
		UUID aborted = UUID.randomUUID();
		UUID actor = UUID.randomUUID();
		UUID tweet = UUID.randomUUID();
		assertThat(createLike(client, id, actor, tweet).block(TIMEOUT)).isEqualTo(1L);
		assertThatThrownBy(() -> tx.transactional(createLike(client, aborted, actor, UUID.randomUUID())
			.then(createLike(client, UUID.randomUUID(), actor, tweet))).block(TIMEOUT)).isInstanceOf(DuplicateKeyException.class);
		assertThat(count(client, "fixture_interactions.likes", aborted)).isZero();
		assertThat(client.sql("SELECT count(*) AS total FROM fixture_interactions.likes WHERE likeable_id IN (:ids)")
			.bind("ids", List.of(tweet, UUID.randomUUID())).mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(1L);
		assertThat(client.sql("UPDATE fixture_interactions.likes SET likeable_type = 'REPLY' WHERE id = :id")
			.bind("id", id).fetch().rowsUpdated().block(TIMEOUT)).isEqualTo(1L);
		delete(client, "fixture_interactions.likes", id);
	}

	private static Mono<Long> createLike(DatabaseClient client, UUID id, UUID actor, UUID tweet) {
		return client.sql("""
				INSERT INTO fixture_interactions.likes(id, user_id, likeable_id, likeable_type, created_at)
				VALUES (:id, :actor, :tweet, 'TWEET', :created)
				""").bind("id", id).bind("actor", actor).bind("tweet", tweet).bind("created", NOW).fetch().rowsUpdated();
	}

	private static long count(DatabaseClient client, String fixtureTable, UUID id) {
		return Objects.requireNonNull(client.sql("SELECT count(*) FROM " + fixtureTable + " WHERE id = :id").bind("id", id)
			.mapValue(Long.class).one().block(TIMEOUT));
	}

	private static void delete(DatabaseClient client, String fixtureTable, UUID id) {
		assertThat(client.sql("DELETE FROM " + fixtureTable + " WHERE id = :id").bind("id", id).fetch().rowsUpdated()
			.block(TIMEOUT)).isEqualTo(1L);
		assertThat(count(client, fixtureTable, id)).isZero();
	}

}
