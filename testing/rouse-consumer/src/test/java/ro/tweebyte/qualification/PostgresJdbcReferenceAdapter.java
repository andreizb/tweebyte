package ro.tweebyte.qualification;

import org.postgresql.ds.PGSimpleDataSource;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Function;

/** A real PostgreSQL/JDBC reference consumer used to exercise the public fixture itself. */
public final class PostgresJdbcReferenceAdapter implements FixtureAdapter {
    private final PGSimpleDataSource dataSource;
    private final ExecutorService executor = Executors.newFixedThreadPool(8);

    public PostgresJdbcReferenceAdapter() {
        String url = requiredEnv("ROUSE_PG_URL");
        dataSource = new PGSimpleDataSource();
        dataSource.setURL(url);
        dataSource.setUser(System.getenv().getOrDefault("ROUSE_PG_USER", "postgres"));
        dataSource.setPassword(System.getenv().getOrDefault("ROUSE_PG_PASSWORD", "rouse-fixture"));
    }

    @Override
    public String adapterId() {
        return "reference-jdbc";
    }

    @Override
    public Set<String> capabilities() {
        return Set.of("postgresql", "crud", "filtered-query", "transactions", "rollback");
    }

    @Override
    public CompletionStage<Void> bootstrap() {
        return async(() -> {
            try (Connection connection = dataSource.getConnection(); Statement statement = connection.createStatement()) {
                for (String sql : PostgresFixtureSchema.createStatements()) statement.execute(sql);
            }
            return null;
        });
    }

    @Override
    public CompletionStage<Void> reset() {
        return async(() -> {
            try (Connection connection = dataSource.getConnection(); Statement statement = connection.createStatement()) {
                statement.executeUpdate(PostgresFixtureSchema.resetStatement());
            }
            return null;
        });
    }

    @Override
    public CompletionStage<Post> create(String author, String body, String idempotencyKey) {
        return async(() -> {
            try (Connection connection = dataSource.getConnection()) {
                return insert(connection, author, body, idempotencyKey);
            }
        });
    }

    @Override
    public CompletionStage<Optional<Post>> findById(long id) {
        return async(() -> {
            try (Connection connection = dataSource.getConnection()) {
                return findById(connection, id);
            }
        });
    }

    @Override
    public CompletionStage<List<Post>> findByAuthor(String author, int limit) {
        return async(() -> {
            if (limit < 1 || limit > 100) {
                throw new IllegalArgumentException("limit must be between 1 and 100");
            }
            try (Connection connection = dataSource.getConnection();
                 PreparedStatement query = connection.prepareStatement(
                         "SELECT id, author, body, idempotency_key, created_at FROM rouse_fixture_posts "
                                 + "WHERE author = ? ORDER BY created_at DESC, id DESC LIMIT ?")) {
                query.setString(1, author);
                query.setInt(2, limit);
                try (ResultSet rows = query.executeQuery()) {
                    List<Post> posts = new ArrayList<>();
                    while (rows.next()) posts.add(readPost(rows));
                    return List.copyOf(posts);
                }
            }
        });
    }

    @Override
    public CompletionStage<Post> updateBody(long id, String body) {
        return async(() -> {
            try (Connection connection = dataSource.getConnection();
                 PreparedStatement update = connection.prepareStatement(
                         "UPDATE rouse_fixture_posts SET body = ? WHERE id = ? RETURNING "
                                 + "id, author, body, idempotency_key, created_at")) {
                update.setString(1, body);
                update.setLong(2, id);
                try (ResultSet row = update.executeQuery()) {
                    if (!row.next()) throw new IllegalArgumentException("post not found: " + id);
                    return readPost(row);
                }
            }
        });
    }

    @Override
    public CompletionStage<Boolean> delete(long id) {
        return async(() -> {
            try (Connection connection = dataSource.getConnection();
                 PreparedStatement delete = connection.prepareStatement("DELETE FROM rouse_fixture_posts WHERE id = ?")) {
                delete.setLong(1, id);
                return delete.executeUpdate() == 1;
            }
        });
    }

    @Override
    public <T> CompletionStage<T> inTransaction(Function<Transaction, CompletionStage<T>> work) {
        return async(() -> {
            try (Connection connection = dataSource.getConnection()) {
                connection.setAutoCommit(false);
                try {
                    Transaction transaction = new Transaction() {
                        @Override
                        public CompletionStage<Post> create(String author, String body, String key) {
                            return completed(() -> insert(connection, author, body, key));
                        }

                        @Override
                        public CompletionStage<Optional<Post>> findById(long id) {
                            return completed(() -> PostgresJdbcReferenceAdapter.this.findById(connection, id));
                        }
                    };
                    T result = work.apply(transaction).toCompletableFuture().join();
                    connection.commit();
                    return result;
                } catch (Throwable failure) {
                    connection.rollback();
                    throw unwrap(failure);
                }
            }
        });
    }

    @Override
    public void close() {
        executor.shutdownNow();
    }

    private Post insert(Connection connection, String author, String body, String key) throws SQLException {
        try (PreparedStatement insert = connection.prepareStatement(
                "INSERT INTO rouse_fixture_posts(author, body, idempotency_key) VALUES (?, ?, ?) "
                        + "RETURNING id, author, body, idempotency_key, created_at")) {
            insert.setString(1, author);
            insert.setString(2, body);
            insert.setString(3, key);
            try (ResultSet row = insert.executeQuery()) {
                row.next();
                return readPost(row);
            }
        }
    }

    private Optional<Post> findById(Connection connection, long id) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT id, author, body, idempotency_key, created_at FROM rouse_fixture_posts WHERE id = ?")) {
            query.setLong(1, id);
            try (ResultSet row = query.executeQuery()) {
                return row.next() ? Optional.of(readPost(row)) : Optional.empty();
            }
        }
    }

    private static Post readPost(ResultSet row) throws SQLException {
        Timestamp createdAt = row.getTimestamp("created_at");
        return new Post(row.getLong("id"), row.getString("author"), row.getString("body"),
                row.getString("idempotency_key"), createdAt.toInstant());
    }

    private <T> CompletionStage<T> async(SqlSupplier<T> operation) {
        return CompletableFuture.supplyAsync(() -> {
            try {
                return operation.get();
            } catch (Exception failure) {
                throw new CompletionException(failure);
            }
        }, executor);
    }

    private static <T> CompletionStage<T> completed(SqlSupplier<T> operation) {
        try {
            return CompletableFuture.completedFuture(operation.get());
        } catch (Exception failure) {
            return CompletableFuture.failedFuture(failure);
        }
    }

    private static RuntimeException unwrap(Throwable failure) {
        Throwable cause = failure;
        while ((cause instanceof CompletionException || cause instanceof java.util.concurrent.ExecutionException)
                && cause.getCause() != null) cause = cause.getCause();
        if (cause instanceof RuntimeException runtimeException) return runtimeException;
        if (cause instanceof Error error) throw error;
        return new RuntimeException(cause);
    }

    private static String requiredEnv(String key) {
        String value = System.getenv(key);
        if (value == null || value.isBlank()) throw new IllegalStateException(key + " is required");
        return value;
    }

    @FunctionalInterface
    private interface SqlSupplier<T> {
        T get() throws Exception;
    }
}
