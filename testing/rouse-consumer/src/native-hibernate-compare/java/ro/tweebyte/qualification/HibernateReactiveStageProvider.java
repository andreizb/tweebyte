package ro.tweebyte.qualification;

import jakarta.persistence.EntityManagerFactory;
import jakarta.persistence.Persistence;
import org.hibernate.reactive.stage.Stage;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.function.Function;

/** Native Hibernate Reactive Stage reference provider on the public post fixture. */
public final class HibernateReactiveStageProvider implements FixtureAdapter {
    private final String url = requiredEnv("ROUSE_PG_URL");
    private final String user = System.getenv().getOrDefault("ROUSE_PG_USER", "postgres");
    private final String password = System.getenv().getOrDefault("ROUSE_PG_PASSWORD", "rouse-fixture");
    private EntityManagerFactory entityManagerFactory;
    private Stage.SessionFactory sessions;

    @Override
    public String adapterId() {
        return "reference-hr-stage";
    }

    @Override
    public Set<String> capabilities() {
        return Set.of("postgresql", "crud", "filtered-query", "transactions", "rollback",
                "hibernate-reactive", "completion-stage");
    }

    @Override
    public CompletionStage<Void> bootstrap() {
        return CompletableFuture.runAsync(() -> {
            try (Connection connection = DriverManager.getConnection(url, user, password);
                 Statement statement = connection.createStatement()) {
                for (String sql : PostgresFixtureSchema.createStatements()) statement.execute(sql);
            } catch (Exception failure) {
                throw new IllegalStateException("Could not bootstrap shared PostgreSQL fixture", failure);
            }
        }).thenRun(this::initializeHibernate);
    }

    @Override
    public CompletionStage<Void> reset() {
        return sessions.withTransaction((session, transaction) ->
                session.createMutationQuery("delete from HibernateReactivePost").executeUpdate()
                        .thenApply(ignored -> null));
    }

    @Override
    public CompletionStage<Post> create(String author, String body, String idempotencyKey) {
        return sessions.withTransaction((session, transaction) -> create(session, author, body, idempotencyKey));
    }

    @Override
    public CompletionStage<Optional<Post>> findById(long id) {
        return sessions.withSession(session -> session.find(HibernateReactivePost.class, id)
                .thenApply(row -> Optional.ofNullable(row).map(HibernateReactivePost::toContractPost)));
    }

    @Override
    public CompletionStage<List<Post>> findByAuthor(String author, int limit) {
        checkLimit(limit);
        return sessions.withSession(session -> session.createSelectionQuery(
                        "from HibernateReactivePost p where p.author = :author "
                                + "order by p.createdAt desc, p.id desc", HibernateReactivePost.class)
                .setParameter("author", author)
                .setMaxResults(limit)
                .getResultList()
                .thenApply(rows -> rows.stream().map(HibernateReactivePost::toContractPost).toList()));
    }

    @Override
    public CompletionStage<Post> updateBody(long id, String body) {
        return sessions.withTransaction((session, transaction) -> session.find(HibernateReactivePost.class, id)
                .thenCompose(row -> {
                    if (row == null) return CompletableFuture.failedFuture(new IllegalArgumentException("post not found: " + id));
                    row.body = body;
                    return session.flush().thenApply(ignored -> row.toContractPost());
                }));
    }

    @Override
    public CompletionStage<Boolean> delete(long id) {
        return sessions.withTransaction((session, transaction) -> session.find(HibernateReactivePost.class, id)
                .thenCompose(row -> row == null ? CompletableFuture.completedFuture(false)
                        : session.remove(row).thenCompose(ignored -> session.flush()).thenApply(ignored -> true)));
    }

    @Override
    public <T> CompletionStage<T> inTransaction(Function<Transaction, CompletionStage<T>> work) {
        return sessions.withTransaction((session, transaction) -> work.apply(new Transaction() {
            @Override
            public CompletionStage<Post> create(String author, String body, String key) {
                return HibernateReactiveStageProvider.this.create(session, author, body, key);
            }

            @Override
            public CompletionStage<Optional<Post>> findById(long id) {
                return session.find(HibernateReactivePost.class, id)
                        .thenApply(row -> Optional.ofNullable(row).map(HibernateReactivePost::toContractPost));
            }
        }));
    }

    @Override
    public void close() {
        if (entityManagerFactory != null) entityManagerFactory.close();
    }

    private void initializeHibernate() {
        if (entityManagerFactory == null) {
            entityManagerFactory = Persistence.createEntityManagerFactory("native-reactive-compare", settings());
            sessions = entityManagerFactory.unwrap(Stage.SessionFactory.class);
        }
    }

    private CompletionStage<Post> create(Stage.Session session, String author, String body, String key) {
        HibernateReactivePost row = new HibernateReactivePost(author, body, key);
        return session.persist(row).thenCompose(ignored -> session.flush())
                .thenCompose(ignored -> session.find(HibernateReactivePost.class, row.getId()))
                .thenApply(HibernateReactivePost::toContractPost);
    }

    private static Map<String, Object> settings() {
        return Map.of("jakarta.persistence.jdbc.url", requiredEnv("ROUSE_PG_URL"),
                "jakarta.persistence.jdbc.user", System.getenv().getOrDefault("ROUSE_PG_USER", "postgres"),
                "jakarta.persistence.jdbc.password", System.getenv().getOrDefault("ROUSE_PG_PASSWORD", "rouse-fixture"),
                "hibernate.hbm2ddl.auto", "none",
                "hibernate.connection.pool_size", "16");
    }

    private static void checkLimit(int limit) {
        if (limit < 1 || limit > 100) throw new IllegalArgumentException("limit must be between 1 and 100");
    }

    private static String requiredEnv(String key) {
        String value = System.getenv(key);
        if (value == null || value.isBlank()) throw new IllegalStateException(key + " is required");
        return value;
    }
}
