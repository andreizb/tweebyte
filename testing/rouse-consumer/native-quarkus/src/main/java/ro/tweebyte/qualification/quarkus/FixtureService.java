package ro.tweebyte.qualification.quarkus;

import io.quarkus.runtime.StartupEvent;
import io.smallrye.mutiny.Uni;
import io.vertx.mutiny.pgclient.PgPool;
import io.vertx.mutiny.sqlclient.Row;
import io.vertx.mutiny.sqlclient.RowSet;
import io.vertx.mutiny.sqlclient.SqlConnection;
import io.vertx.mutiny.sqlclient.Tuple;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.enterprise.event.Observes;
import jakarta.inject.Inject;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;

@ApplicationScoped
public class FixtureService {
    private static final String COLUMNS = "id, author, body, idempotency_key, created_at";
    private static final String INSERT = "INSERT INTO rouse_fixture_posts(author, body, idempotency_key) "
            + "VALUES ($1, $2, $3) RETURNING " + COLUMNS;

    private final PgPool pool;

    @Inject
    public FixtureService(PgPool pool) {
        this.pool = pool;
    }

    void onStart(@Observes StartupEvent ignored) {
        bootstrap().await().atMost(Duration.ofSeconds(20));
    }

    public Uni<Void> bootstrap() {
        return pool.query("CREATE TABLE IF NOT EXISTS rouse_fixture_posts ("
                        + "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
                        + "author TEXT NOT NULL, body TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE, "
                        + "created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())").execute()
                .chain(() -> pool.query("CREATE INDEX IF NOT EXISTS rouse_fixture_posts_author_created_idx "
                        + "ON rouse_fixture_posts(author, created_at DESC, id DESC)").execute())
                .replaceWithVoid();
    }

    public Uni<Void> reset() {
        return pool.query("TRUNCATE TABLE rouse_fixture_posts RESTART IDENTITY").execute().replaceWithVoid();
    }

    public Uni<PostRecord> create(String author, String body, String idempotencyKey) {
        return insert(pool, author, body, idempotencyKey);
    }

    public Uni<Optional<PostRecord>> findById(long id) {
        return pool.preparedQuery("SELECT " + COLUMNS + " FROM rouse_fixture_posts WHERE id = $1")
                .execute(Tuple.of(id))
                .onItem().transform(FixtureService::firstOptional);
    }

    public Uni<List<PostRecord>> findByAuthor(String author, int limit) {
        if (author == null || author.isBlank()) {
            return Uni.createFrom().failure(new IllegalArgumentException("author is required"));
        }
        if (limit < 1 || limit > 100) {
            return Uni.createFrom().failure(new IllegalArgumentException("limit must be between 1 and 100"));
        }
        return pool.preparedQuery("SELECT " + COLUMNS + " FROM rouse_fixture_posts WHERE author = $1 "
                        + "ORDER BY created_at DESC, id DESC LIMIT $2")
                .execute(Tuple.of(author, limit))
                .onItem().transform(FixtureService::all);
    }

    public Uni<PostRecord> updateBodyOwned(long id, String author, String body) {
        return pool.preparedQuery("UPDATE rouse_fixture_posts SET body = $1 WHERE id = $2 AND author = $3 "
                        + "RETURNING " + COLUMNS)
                .execute(Tuple.of(body, id, author))
                .onItem().transformToUni(rows -> rows.size() == 1
                        ? Uni.createFrom().item(toPost(rows.iterator().next()))
                        : ownerFailure(id));
    }

    public Uni<Boolean> deleteOwned(long id, String author) {
        return pool.preparedQuery("DELETE FROM rouse_fixture_posts WHERE id = $1 AND author = $2")
                .execute(Tuple.of(id, author))
                .onItem().transformToUni(rows -> rows.rowCount() == 1
                        ? Uni.createFrom().item(true)
                        : ownerFailure(id).replaceWith(false));
    }

    /** Inserts one row, then deliberately violates the unique key in the same real transaction. */
    public Uni<Void> createThenViolateUniqueKey(String author, String body, String firstKey, String duplicateKey) {
        return pool.withTransaction(connection -> insert(connection, author, body, firstKey)
                .chain(ignored -> insert(connection, author, body + " duplicate", duplicateKey)))
                .replaceWithVoid();
    }

    private Uni<PostRecord> ownerFailure(long id) {
        return findById(id).onItem().transformToUni(existing -> {
            if (existing.isPresent()) {
                return Uni.createFrom().failure(new OwnerMismatchException());
            }
            return Uni.createFrom().failure(new PostNotFoundException());
        });
    }

    private static Uni<PostRecord> insert(PgPool pool, String author, String body, String key) {
        return pool.preparedQuery(INSERT).execute(Tuple.of(author, body, key))
                .onItem().transform(rows -> toPost(rows.iterator().next()));
    }

    private static Uni<PostRecord> insert(SqlConnection connection, String author, String body, String key) {
        return connection.preparedQuery(INSERT).execute(Tuple.of(author, body, key))
                .onItem().transform(rows -> toPost(rows.iterator().next()));
    }

    private static Optional<PostRecord> firstOptional(RowSet<Row> rows) {
        return rows.iterator().hasNext() ? Optional.of(toPost(rows.iterator().next())) : Optional.empty();
    }

    private static List<PostRecord> all(RowSet<Row> rows) {
        List<PostRecord> posts = new ArrayList<>(rows.size());
        rows.forEach(row -> posts.add(toPost(row)));
        return List.copyOf(posts);
    }

    private static PostRecord toPost(Row row) {
        OffsetDateTime createdAt = row.getOffsetDateTime("created_at");
        return new PostRecord(row.getLong("id"), row.getString("author"), row.getString("body"),
                row.getString("idempotency_key"), createdAt.toInstant());
    }
}
