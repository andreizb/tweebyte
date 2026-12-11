package ro.tweebyte.qualification;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;

import jakarta.persistence.EntityManagerFactory;
import jakarta.persistence.Persistence;
import org.flywaydb.core.Flyway;
import org.hibernate.reactive.mutiny.Mutiny;
import org.hibernate.reactive.stage.Stage;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

class HibernatePostgresTest {
    private static final String URL = Objects.requireNonNull(System.getenv("ROUSE_PG_URL"), "ROUSE_PG_URL");
    private static final String USER = Objects.requireNonNull(System.getenv("ROUSE_PG_USER"), "ROUSE_PG_USER");
    private static final String PASSWORD = Objects.requireNonNull(System.getenv("ROUSE_PG_PASSWORD"), "ROUSE_PG_PASSWORD");
    private static final Duration TIMEOUT = Duration.ofSeconds(30);
    private static final String BY_OWNER = "from FixtureTweet t where t.userId = :owner order by t.createdAt desc";
    private static final Map<String, String> DB = Map.of("jakarta.persistence.jdbc.url", URL,
            "jakarta.persistence.jdbc.user", USER, "jakarta.persistence.jdbc.password", PASSWORD,
            "hibernate.hbm2ddl.auto", "validate");

    @BeforeAll
    static void migrate() {
        Flyway flyway = Flyway.configure().dataSource(URL, USER, PASSWORD).load();
        flyway.migrate();
        flyway.validate();
        assertEquals(0, flyway.migrate().migrationsExecuted);
    }

    @Test
    void jakartaPersistenceCriteriaCommitAndRollback() {
        UUID owner = UUID.randomUUID();
        FixtureTweet one = new FixtureTweet(owner, "one", 1);
        FixtureTweet two = new FixtureTweet(owner, "two", 2);
        FixtureTweet rolledBack = new FixtureTweet(owner, "rolled back", 3);
        try (EntityManagerFactory factory = Persistence.createEntityManagerFactory("native-orm", DB)) {
            factory.runInTransaction(em -> {
                em.persist(one);
                em.persist(two);
                em.persist(new FixtureTweet(UUID.randomUUID(), "other user", 3));
            });
            assertThrows(RuntimeException.class, () -> factory.runInTransaction(em -> {
                em.persist(rolledBack);
                em.flush();
                em.persist(new FixtureTweet(owner, "x".repeat(256), 4));
                em.flush();
            }));
            factory.runInTransaction(em -> {
                var cb = em.getCriteriaBuilder();
                var query = cb.createQuery(FixtureTweet.class);
                var tweet = query.from(FixtureTweet.class);
                query.select(tweet).where(cb.equal(tweet.get("userId"), owner)).orderBy(cb.desc(tweet.get("createdAt")));
                assertEquals(List.of(two.id, one.id), em.createQuery(query).setMaxResults(2).getResultList().stream()
                        .map(item -> item.id).toList());
                assertNull(em.find(FixtureTweet.class, rolledBack.id));
                em.find(FixtureTweet.class, one.id).content = "edited";
                em.remove(em.find(FixtureTweet.class, two.id));
            });
            factory.runInTransaction(em -> {
                assertEquals("edited", em.find(FixtureTweet.class, one.id).content);
                assertNull(em.find(FixtureTweet.class, two.id));
            });
        }
    }

    @Test
    void hibernateReactiveStageCommitAndRollback() throws Exception {
        UUID owner = UUID.randomUUID();
        FixtureTweet one = new FixtureTweet(owner, "one", 1);
        FixtureTweet two = new FixtureTweet(owner, "two", 2);
        FixtureTweet rolledBack = new FixtureTweet(owner, "rolled back", 3);
        try (EntityManagerFactory emf = Persistence.createEntityManagerFactory("native-reactive", DB)) {
            Stage.SessionFactory factory = emf.unwrap(Stage.SessionFactory.class);
            await(factory.withTransaction((session, tx) -> session.persist(one).thenCompose(ignored -> session.persist(two))));
            assertThrows(ExecutionException.class, () -> await(factory.withTransaction((session, tx) ->
                    session.persist(rolledBack).thenCompose(ignored -> session.flush())
                            .thenCompose(ignored -> session.persist(new FixtureTweet(owner, "x".repeat(256), 4))))));
            var rows = await(factory.withSession(session -> session.createSelectionQuery(BY_OWNER, FixtureTweet.class)
                    .setParameter("owner", owner).setMaxResults(10).getResultList()));
            assertEquals(List.of(two.id, one.id), rows.stream().map(item -> item.id).toList());
            assertNull(await(factory.withSession(session -> session.find(FixtureTweet.class, rolledBack.id))));
            await(factory.withTransaction((session, tx) -> session.find(FixtureTweet.class, one.id).thenCompose(row -> {
                row.content = "edited";
                return session.find(FixtureTweet.class, two.id).thenCompose(session::remove);
            })));
            assertEquals("edited", await(factory.withSession(session -> session.find(FixtureTweet.class, one.id))).content);
            assertNull(await(factory.withSession(session -> session.find(FixtureTweet.class, two.id))));
        }
    }

    @Test
    void hibernateReactiveMutinyCommitAndRollback() {
        UUID owner = UUID.randomUUID();
        FixtureTweet one = new FixtureTweet(owner, "one", 1);
        FixtureTweet two = new FixtureTweet(owner, "two", 2);
        FixtureTweet rolledBack = new FixtureTweet(owner, "rolled back", 3);
        try (EntityManagerFactory emf = Persistence.createEntityManagerFactory("native-reactive", DB)) {
            Mutiny.SessionFactory factory = emf.unwrap(Mutiny.SessionFactory.class);
            assertNotNull(factory);
            factory.withTransaction((session, tx) -> session.persist(one).chain(() -> session.persist(two)))
                    .await().atMost(TIMEOUT);
            assertThrows(RuntimeException.class, () -> factory.withTransaction((session, tx) ->
                    session.persist(rolledBack).chain(session::flush)
                            .chain(() -> session.persist(new FixtureTweet(owner, "x".repeat(256), 4))))
                    .await().atMost(TIMEOUT));
            var rows = factory.withSession(session -> session.createSelectionQuery(BY_OWNER, FixtureTweet.class)
                    .setParameter("owner", owner).setMaxResults(10).getResultList()).await().atMost(TIMEOUT);
            assertEquals(List.of(two.id, one.id), rows.stream().map(item -> item.id).toList());
            assertNull(factory.withSession(session -> session.find(FixtureTweet.class, rolledBack.id)).await().atMost(TIMEOUT));
            factory.withTransaction((session, tx) -> session.find(FixtureTweet.class, one.id)
                    .invoke(row -> row.content = "edited").chain(() -> session.find(FixtureTweet.class, two.id))
                    .chain(session::remove)).await().atMost(TIMEOUT);
            assertEquals("edited", factory.withSession(session -> session.find(FixtureTweet.class, one.id))
                    .await().atMost(TIMEOUT).content);
            assertNull(factory.withSession(session -> session.find(FixtureTweet.class, two.id)).await().atMost(TIMEOUT));
        }
    }

    private static <T> T await(CompletionStage<T> stage) throws Exception {
        return stage.toCompletableFuture().get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
    }
}
