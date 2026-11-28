package ro.tweebyte.qualification;

import io.smallrye.mutiny.Uni;
import jakarta.persistence.EntityManagerFactory;
import jakarta.persistence.Persistence;
import org.hibernate.reactive.mutiny.Mutiny;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CompletionStage;
import java.util.function.Function;

/** Native Hibernate Reactive Mutiny reference provider on the public post fixture. */
public final class HibernateReactiveMutinyProvider implements FixtureAdapter {
    private final String url = requiredEnv("ROUSE_PG_URL");
    private final String user = System.getenv().getOrDefault("ROUSE_PG_USER", "postgres");
    private final String password = System.getenv().getOrDefault("ROUSE_PG_PASSWORD", "rouse-fixture");
    private EntityManagerFactory entityManagerFactory;
    private Mutiny.SessionFactory sessions;

    @Override
    public String adapterId() {
        return "reference-hr-mutiny";
    }

    @Override
    public Set<String> capabilities() {
        return Set.of("postgresql", "crud", "filtered-query", "transactions", "rollback",
                "hibernate-reactive", "mutiny");
    }

    @Override
    public CompletionStage<Void> bootstrap() {
        return Uni.createFrom().item(() -> {
            try (Connection connection = DriverManager.getConnection(url, user, password);
                 Statement statement = connection.createStatement()) {
                for (String sql : PostgresFixtureSchema.createStatements()) statement.execute(sql);
                return null;
            } catch (Exception failure) {
                throw new IllegalStateException("Could not bootstrap shared PostgreSQL fixture", failure);
            }
        }).subscribeAsCompletionStage().thenRun(this::initializeHibernate);
    }

    @Override
    public CompletionStage<Void> reset() {
        return sessions.withTransaction((session, transaction) ->
                session.createMutationQuery("delete from HibernateReactivePost").executeUpdate().replaceWithVoid())
                .subscribeAsCompletionStage();
    }

    @Override
    public CompletionStage<Post> create(String author, String body, String idempotencyKey) {
        return sessions.withTransaction((session, transaction) -> create(session, author, body, idempotencyKey))
                .subscribeAsCompletionStage();
    }

    @Override
    public CompletionStage<Optional<Post>> findById(long id) {
        return sessions.withSession(session -> session.find(HibernateReactivePost.class, id)
                .map(row -> Optional.ofNullable(row).map(HibernateReactivePost::toContractPost)))
                .subscribeAsCompletionStage();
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
                .map(rows -> rows.stream().map(HibernateReactivePost::toContractPost).toList()))
                .subscribeAsCompletionStage();
    }

    @Override
    public CompletionStage<Post> updateBody(long id, String body) {
        return sessions.withTransaction((session, transaction) -> session.find(HibernateReactivePost.class, id)
                .onItem().ifNull().failWith(() -> new IllegalArgumentException("post not found: " + id))
                .invoke(row -> row.body = body)
                .chain(row -> session.flush().replaceWith(row))
                .map(HibernateReactivePost::toContractPost))
                .subscribeAsCompletionStage();
    }

    @Override
    public CompletionStage<Boolean> delete(long id) {
        return sessions.withTransaction((session, transaction) -> session.find(HibernateReactivePost.class, id)
                .map(Optional::ofNullable)
                .chain(maybe -> maybe.map(row -> session.remove(row).chain(session::flush).replaceWith(true))
                        .orElseGet(() -> Uni.createFrom().item(false))))
                .subscribeAsCompletionStage();
    }

    @Override
    public <T> CompletionStage<T> inTransaction(Function<Transaction, CompletionStage<T>> work) {
        return sessions.withTransaction((session, transaction) -> Uni.createFrom().completionStage(work.apply(new Transaction() {
            @Override
            public CompletionStage<Post> create(String author, String body, String key) {
                return HibernateReactiveMutinyProvider.this.create(session, author, body, key).subscribeAsCompletionStage();
            }

            @Override
            public CompletionStage<Optional<Post>> findById(long id) {
                return session.find(HibernateReactivePost.class, id)
                        .map(row -> Optional.ofNullable(row).map(HibernateReactivePost::toContractPost))
                        .subscribeAsCompletionStage();
            }
        }))).subscribeAsCompletionStage();
    }

    @Override
    public void close() {
        if (entityManagerFactory != null) entityManagerFactory.close();
    }

    private void initializeHibernate() {
        if (entityManagerFactory == null) {
            entityManagerFactory = Persistence.createEntityManagerFactory("native-reactive-compare", settings());
            sessions = entityManagerFactory.unwrap(Mutiny.SessionFactory.class);
        }
    }

    private Uni<Post> create(Mutiny.Session session, String author, String body, String key) {
        HibernateReactivePost row = new HibernateReactivePost(author, body, key);
        return session.persist(row).chain(session::flush)
                .chain(() -> session.find(HibernateReactivePost.class, row.getId()))
                .map(HibernateReactivePost::toContractPost);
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
