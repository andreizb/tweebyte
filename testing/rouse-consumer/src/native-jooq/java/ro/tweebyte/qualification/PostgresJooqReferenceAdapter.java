package ro.tweebyte.qualification;

import io.r2dbc.pool.ConnectionPool;
import io.r2dbc.pool.ConnectionPoolConfiguration;
import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.ConnectionFactoryOptions;
import io.r2dbc.spi.Result;
import org.jooq.DSLContext;
import org.jooq.Field;
import org.jooq.Record;
import org.jooq.SQLDialect;
import org.jooq.Table;
import org.jooq.impl.DSL;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.function.Function;

/** Independent jOOQ + R2DBC PostgreSQL reference provider for the public fixture only. */
public final class PostgresJooqReferenceAdapter implements FixtureAdapter {
    private static final Table<?> POSTS = DSL.table(DSL.name("rouse_fixture_posts"));
    private static final Field<Long> ID = DSL.field(DSL.name("id"), Long.class);
    private static final Field<String> AUTHOR = DSL.field(DSL.name("author"), String.class);
    private static final Field<String> BODY = DSL.field(DSL.name("body"), String.class);
    private static final Field<String> IDEMPOTENCY_KEY = DSL.field(DSL.name("idempotency_key"), String.class);
    private static final Field<OffsetDateTime> CREATED_AT = DSL.field(DSL.name("created_at"), OffsetDateTime.class);

    private final ConnectionPool pool;
    private final DSLContext dsl;

    public PostgresJooqReferenceAdapter() {
        String jdbcUrl = requiredEnv("ROUSE_PG_URL");
        String r2dbcUrl = jdbcUrl.replaceFirst("^jdbc:postgresql:", "r2dbc:postgresql:");
        ConnectionFactoryOptions options = ConnectionFactoryOptions.parse(r2dbcUrl).mutate()
                .option(ConnectionFactoryOptions.USER, System.getenv().getOrDefault("ROUSE_PG_USER", "postgres"))
                .option(ConnectionFactoryOptions.PASSWORD,
                        System.getenv().getOrDefault("ROUSE_PG_PASSWORD", "rouse-fixture"))
                .build();
        ConnectionFactory factory = ConnectionFactories.get(options);
        this.pool = new ConnectionPool(ConnectionPoolConfiguration.builder(factory)
                .initialSize(2)
                .maxSize(16)
                .build());
        this.dsl = DSL.using(pool, SQLDialect.POSTGRES);
    }

    @Override
    public String adapterId() {
        return "reference-jooq-r2dbc";
    }

    @Override
    public Set<String> capabilities() {
        return Set.of("postgresql", "crud", "filtered-query", "transactions", "rollback",
                "jooq", "r2dbc-postgresql");
    }

    @Override
    public CompletionStage<Void> bootstrap() {
        return Flux.fromIterable(PostgresFixtureSchema.createStatements())
                .concatMap(this::executeSql)
                .then()
                .toFuture();
    }

    @Override
    public CompletionStage<Void> reset() {
        return executeSql(PostgresFixtureSchema.resetStatement()).toFuture();
    }

    @Override
    public CompletionStage<Post> create(String author, String body, String idempotencyKey) {
        return create(dsl, author, body, idempotencyKey).toFuture();
    }

    @Override
    public CompletionStage<Optional<Post>> findById(long id) {
        return findById(dsl, id).toFuture();
    }

    @Override
    public CompletionStage<List<Post>> findByAuthor(String author, int limit) {
        if (limit < 1 || limit > 100) return CompletableFuture.failedFuture(
                new IllegalArgumentException("limit must be between 1 and 100"));
        return Flux.from(dsl.select(ID, AUTHOR, BODY, IDEMPOTENCY_KEY, CREATED_AT)
                        .from(POSTS)
                        .where(AUTHOR.eq(author))
                        .orderBy(CREATED_AT.desc(), ID.desc())
                        .limit(limit))
                .map(PostgresJooqReferenceAdapter::toPost)
                .collectList()
                .toFuture();
    }

    @Override
    public CompletionStage<Post> updateBody(long id, String body) {
        return Flux.from(dsl.update(POSTS).set(BODY, body).where(ID.eq(id))
                        .returning(ID, AUTHOR, BODY, IDEMPOTENCY_KEY, CREATED_AT))
                .single()
                .map(PostgresJooqReferenceAdapter::toPost)
                .toFuture();
    }

    @Override
    public CompletionStage<Boolean> delete(long id) {
        return Flux.from(dsl.deleteFrom(POSTS).where(ID.eq(id)).returning(ID))
                .hasElements()
                .toFuture();
    }

    @Override
    public <T> CompletionStage<T> inTransaction(Function<Transaction, CompletionStage<T>> work) {
        return Mono.from(dsl.transactionPublisher(configuration -> {
            DSLContext transactionDsl = DSL.using(configuration);
            Transaction transaction = new Transaction() {
                @Override
                public CompletionStage<Post> create(String author, String body, String key) {
                    return PostgresJooqReferenceAdapter.create(transactionDsl, author, body, key).toFuture();
                }

                @Override
                public CompletionStage<Optional<Post>> findById(long id) {
                    return PostgresJooqReferenceAdapter.findById(transactionDsl, id).toFuture();
                }
            };
            return Mono.fromCompletionStage(work.apply(transaction));
        })).toFuture();
    }

    @Override
    public void close() {
        pool.dispose();
    }

    private static Mono<Post> create(DSLContext context, String author, String body, String key) {
        return Flux.from(context.insertInto(POSTS)
                        .columns(AUTHOR, BODY, IDEMPOTENCY_KEY)
                        .values(author, body, key)
                        .returning(ID, AUTHOR, BODY, IDEMPOTENCY_KEY, CREATED_AT))
                .single()
                .map(PostgresJooqReferenceAdapter::toPost);
    }

    private static Mono<Optional<Post>> findById(DSLContext context, long id) {
        return Flux.from(context.select(ID, AUTHOR, BODY, IDEMPOTENCY_KEY, CREATED_AT)
                        .from(POSTS).where(ID.eq(id)))
                .map(PostgresJooqReferenceAdapter::toPost)
                .map(Optional::of)
                .singleOrEmpty()
                .defaultIfEmpty(Optional.empty());
    }

    private Mono<Void> executeSql(String sql) {
        return Mono.usingWhen(Mono.from(pool.create()),
                connection -> Flux.from(connection.createStatement(sql).execute())
                        .flatMap(Result::getRowsUpdated).then(),
                connection -> Mono.from(connection.close()),
                (connection, failure) -> Mono.from(connection.close()),
                connection -> Mono.from(connection.close()));
    }

    private static Post toPost(Record row) {
        return new Post(row.get(ID), row.get(AUTHOR), row.get(BODY), row.get(IDEMPOTENCY_KEY),
                row.get(CREATED_AT).toInstant());
    }

    private static String requiredEnv(String key) {
        String value = System.getenv(key);
        if (value == null || value.isBlank()) throw new IllegalStateException(key + " is required");
        return value;
    }
}
