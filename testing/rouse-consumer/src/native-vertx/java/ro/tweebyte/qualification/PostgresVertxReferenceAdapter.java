/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.qualification;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.NoSuchElementException;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.TimeUnit;
import java.util.function.Function;

import io.vertx.core.Future;
import io.vertx.core.Vertx;
import io.vertx.core.http.HttpServer;
import io.vertx.core.json.JsonObject;
import io.vertx.ext.web.Router;
import io.vertx.ext.web.RoutingContext;
import io.vertx.ext.web.handler.BodyHandler;
import io.vertx.pgclient.PgBuilder;
import io.vertx.pgclient.PgConnectOptions;
import io.vertx.pgclient.PgConnection;
import io.vertx.pgclient.PgException;
import io.vertx.sqlclient.Pool;
import io.vertx.sqlclient.PoolOptions;
import io.vertx.sqlclient.Row;
import io.vertx.sqlclient.RowSet;
import io.vertx.sqlclient.SqlClient;
import io.vertx.sqlclient.Tuple;

/** Standalone Vert.x transport and PostgreSQL fixture. */
public final class PostgresVertxReferenceAdapter implements FixtureAdapter {
    private static final String FIELDS = "id, author, body, idempotency_key, created_at";
    private static final String SELECT = "SELECT " + FIELDS + " FROM rouse_fixture_posts";
    private final Vertx vertx;
    private final Pool pool;

    public PostgresVertxReferenceAdapter() {
        String url = System.getenv("ROUSE_PG_URL");
        if (url == null || !url.startsWith("jdbc:postgresql://")) {
            throw new IllegalArgumentException("ROUSE_PG_URL must be a PostgreSQL JDBC URL");
        }
        PgConnectOptions connect = PgConnectOptions.fromUri(url.substring("jdbc:".length()))
                .setUser(System.getenv().getOrDefault("ROUSE_PG_USER", "postgres"))
                .setPassword(System.getenv().getOrDefault("ROUSE_PG_PASSWORD", "rouse-fixture"));
        vertx = Vertx.vertx();
        pool = PgBuilder.pool().using(vertx).connectingTo(connect).with(new PoolOptions().setMaxSize(8)).build();
    }

    @Override
    public String adapterId() {
        return "reference-vertx";
    }

    @Override
    public Set<String> capabilities() {
        return Set.of("postgresql", "crud", "filtered-query", "transactions", "rollback",
                "vertx-http-transport", "vertx-runtime", "vertx-pg-client");
    }

    @Override
    public CompletionStage<Void> bootstrap() {
        return pool.query("CREATE TABLE IF NOT EXISTS rouse_fixture_posts ("
                        + "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
                        + "author TEXT NOT NULL, body TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE, "
                        + "created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())").execute()
                .compose(ignored -> pool.query("CREATE INDEX IF NOT EXISTS rouse_fixture_posts_author_created_idx "
                        + "ON rouse_fixture_posts(author, created_at DESC, id DESC)").execute())
                .<Void>mapEmpty().toCompletionStage();
    }

    @Override
    public CompletionStage<Void> reset() {
        return pool.query("TRUNCATE TABLE rouse_fixture_posts RESTART IDENTITY").execute()
                .<Void>mapEmpty().toCompletionStage();
    }

    @Override
    public CompletionStage<Post> create(String author, String body, String key) {
        return insert(pool, author, body, key).toCompletionStage();
    }

    @Override
    public CompletionStage<Optional<Post>> findById(long id) {
        return find(pool, id).toCompletionStage();
    }

    @Override
    public CompletionStage<List<Post>> findByAuthor(String author, int limit) {
        if (limit < 1 || limit > 100) {
            return Future.<List<Post>>failedFuture("limit must be between 1 and 100").toCompletionStage();
        }
        return pool.preparedQuery(SELECT + " WHERE author = $1 ORDER BY created_at DESC, id DESC LIMIT $2")
                .execute(Tuple.of(author, limit)).map(PostgresVertxReferenceAdapter::posts).toCompletionStage();
    }

    @Override
    public CompletionStage<Post> updateBody(long id, String body) {
        return pool.preparedQuery("UPDATE rouse_fixture_posts SET body = $1 WHERE id = $2 RETURNING " + FIELDS)
                .execute(Tuple.of(body, id)).map(PostgresVertxReferenceAdapter::onlyPost).toCompletionStage();
    }

    @Override
    public CompletionStage<Boolean> delete(long id) {
        return pool.preparedQuery("DELETE FROM rouse_fixture_posts WHERE id = $1").execute(Tuple.of(id))
                .map(rows -> rows.rowCount() == 1).toCompletionStage();
    }

    @Override
    public <T> CompletionStage<T> inTransaction(Function<Transaction, CompletionStage<T>> work) {
        return pool.withTransaction(connection -> Future.fromCompletionStage(work.apply(new Transaction() {
            @Override
            public CompletionStage<Post> create(String author, String body, String key) {
                return insert(connection, author, body, key).toCompletionStage();
            }

            @Override
            public CompletionStage<Optional<Post>> findById(long id) {
                return find(connection, id).toCompletionStage();
            }
        }), Vertx.currentContext())).toCompletionStage();
    }

    /** Bind only to loopback. The supplied identities belong to an isolated fixture run. */
    Future<HttpServer> listen(Map<String, String> fixtureTokens) {
        Map<String, String> owners = Map.copyOf(fixtureTokens);
        Router router = Router.router(vertx);
        router.route().failureHandler(ctx -> fail(ctx, ctx.failure()));
        router.get("/actuator/health").handler(ctx -> pool.query("SELECT 1").execute().onSuccess(rows ->
                ctx.json(new JsonObject().put("status", "UP"))).onFailure(ctx::fail));
        router.get("/tweets/user/:userId").handler(ctx ->
                Future.fromCompletionStage(findByAuthor(ctx.pathParam("userId"), 100)).onSuccess(rows ->
                        ctx.json(rows.stream().map(PostgresVertxReferenceAdapter::json).toList())).onFailure(ctx::fail));
        router.get("/tweets/:tweetId").handler(ctx -> find(pool, id(ctx)).onSuccess(post ->
                post.ifPresentOrElse(row -> ctx.json(json(row)), () -> ctx.response().setStatusCode(404).end()))
                .onFailure(ctx::fail));
        router.post("/tweets/:userId").handler(bodyHandler()).handler(ctx -> authorize(ctx, owners)).handler(ctx -> {
            JsonObject body = ctx.body().asJsonObject();
            insert(pool, ctx.pathParam("userId"), required(body, "text"), required(body, "idempotencyKey"))
                    .onSuccess(post -> {
                        ctx.response().setStatusCode(201);
                        ctx.json(json(post));
                    }).onFailure(ctx::fail);
        });
        router.put("/tweets/:userId/:tweetId").handler(bodyHandler()).handler(ctx -> authorize(ctx, owners))
                .handler(ctx -> pool.preparedQuery("UPDATE rouse_fixture_posts SET body = $1 WHERE id = $2 "
                                + "AND author = $3 RETURNING " + FIELDS)
                        .execute(Tuple.of(required(ctx.body().asJsonObject(), "text"), id(ctx), ctx.pathParam("userId")))
                        .map(PostgresVertxReferenceAdapter::onlyPost).onSuccess(post -> ctx.json(json(post)))
                        .onFailure(ctx::fail));
        router.delete("/tweets/:userId/:tweetId").handler(ctx -> authorize(ctx, owners)).handler(ctx ->
                pool.preparedQuery("DELETE FROM rouse_fixture_posts WHERE id = $1 AND author = $2")
                        .execute(Tuple.of(id(ctx), ctx.pathParam("userId"))).onSuccess(rows ->
                                ctx.response().setStatusCode(rows.rowCount() == 1 ? 204 : 404).end())
                        .onFailure(ctx::fail));
        return vertx.createHttpServer().requestHandler(router).listen(0, "127.0.0.1");
    }

    Future<PgConnection> fixtureConnection() {
        return pool.getConnection().map(PgConnection::cast);
    }

    Future<Boolean> fixtureQueryIsRunning(int processId) {
        return pool.preparedQuery("SELECT state FROM pg_stat_activity WHERE pid = $1")
                .execute(Tuple.of(processId)).map(rows -> rows.iterator().hasNext()
                        && "active".equals(rows.iterator().next().getString("state")));
    }

    @Override
    public void close() {
        try {
            pool.close().toCompletionStage().toCompletableFuture().orTimeout(30, TimeUnit.SECONDS).join();
        }
        finally {
            vertx.close().toCompletionStage().toCompletableFuture().orTimeout(30, TimeUnit.SECONDS).join();
        }
    }

    private static BodyHandler bodyHandler() {
        return BodyHandler.create().setBodyLimit(65_536).setHandleFileUploads(false);
    }

    private static void authorize(RoutingContext ctx, Map<String, String> owners) {
        String authorization = ctx.request().getHeader("Authorization");
        String owner = authorization != null && authorization.startsWith("Bearer ")
                ? owners.get(authorization.substring(7)) : null;
        if (owner == null) {
            ctx.response().putHeader("WWW-Authenticate", "Bearer").setStatusCode(401).end();
        }
        else if (!owner.equals(ctx.pathParam("userId"))) {
            ctx.response().setStatusCode(403).end();
        }
        else {
            ctx.next();
        }
    }

    private static void fail(RoutingContext ctx, Throwable failure) {
        int status = switch (failure) {
            case NoSuchElementException ignored -> 404;
            case IllegalArgumentException ignored -> 400;
            case PgException error when "23505".equals(error.getSqlState()) -> 409;
            case null, default -> ctx.statusCode() > 0 ? ctx.statusCode() : 500;
        };
        ctx.response().setStatusCode(status).end();
    }

    private static long id(RoutingContext ctx) {
        return Long.parseLong(ctx.pathParam("tweetId"));
    }

    private static String required(JsonObject json, String field) {
        String value = json == null ? null : json.getString(field);
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException(field + " is required");
        }
        return value;
    }

    private static Future<Post> insert(SqlClient client, String author, String body, String key) {
        return client.preparedQuery("INSERT INTO rouse_fixture_posts(author, body, idempotency_key) "
                        + "VALUES ($1, $2, $3) RETURNING " + FIELDS)
                .execute(Tuple.of(author, body, key)).map(PostgresVertxReferenceAdapter::onlyPost);
    }

    private static Future<Optional<Post>> find(SqlClient client, long id) {
        return client.preparedQuery(SELECT + " WHERE id = $1").execute(Tuple.of(id))
                .map(rows -> rows.iterator().hasNext() ? Optional.of(onlyPost(rows)) : Optional.empty());
    }

    private static Post onlyPost(RowSet<Row> rows) {
        return post(rows.iterator().next());
    }

    private static List<Post> posts(RowSet<Row> rows) {
        List<Post> result = new ArrayList<>();
        rows.forEach(row -> result.add(post(row)));
        return List.copyOf(result);
    }

    private static Post post(Row row) {
        return new Post(row.getLong("id"), row.getString("author"), row.getString("body"),
                row.getString("idempotency_key"), row.getOffsetDateTime("created_at").toInstant());
    }

    private static JsonObject json(Post post) {
        return new JsonObject().put("id", post.id()).put("userId", post.author()).put("text", post.body())
                .put("createdAt", post.createdAt().toString());
    }
}
