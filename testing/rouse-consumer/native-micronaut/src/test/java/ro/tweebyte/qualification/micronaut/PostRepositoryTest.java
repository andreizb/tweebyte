package ro.tweebyte.qualification.micronaut;

import io.micronaut.test.extensions.junit5.annotation.MicronautTest;
import jakarta.inject.Inject;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import reactor.core.publisher.Mono;

import java.sql.Connection;
import java.sql.DriverManager;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

@MicronautTest(startApplication = false)
class PostRepositoryTest {
    private PostRepository posts;
    private PostService service;

    @Inject
    void initializeFixture(PostRepository posts, PostService service) {
        this.posts = posts;
        this.service = service;
    }

    @BeforeEach
    void clearFixtureTable() throws Exception {
        try (Connection connection = jdbcConnection();
             var statement = connection.createStatement()) {
            statement.execute("TRUNCATE TABLE consumer_post RESTART IDENTITY");
        }
    }

    @Test
    void generatedRepositoryPerformsCrudAndOrderedQuery() {
        Post created = posts.save(new Post("ada", "first")).block();
        Post second = posts.save(new Post("ada", "second")).block();
        posts.save(new Post("grace", "other author")).block();

        assertNotNull(created);
        assertNotNull(created.getId());
        assertNotNull(created.getCreatedAt());
        Post loaded = posts.findById(created.getId()).block();
        assertNotNull(loaded);
        assertEquals("ada", loaded.getAuthor());

        loaded.setBody("updated");
        Post updated = posts.update(loaded).block();
        assertNotNull(updated);
        assertEquals("updated", posts.findById(created.getId()).block().getBody());

        List<String> bodies = posts.findByAuthorOrdered("ada")
                .map(Post::getBody).collectList().block();
        assertEquals(List.of("second", "updated"), bodies);

        posts.deleteById(second.getId()).block();
        assertTrue(posts.findById(second.getId()).blockOptional().isEmpty());
    }

    @Test
    void transactionalWriteCommits() {
        Post committed = service.create(new Post("commit", "kept")).block();
        assertNotNull(committed);
        assertEquals(1L, posts.count().block());
        assertEquals("kept", posts.findById(committed.getId()).block().getBody());
    }

    @Test
    void reactiveErrorRollsBackTransactionalWrite() {
        RuntimeException failure = assertThrows(RuntimeException.class,
                () -> service.createThenFail(new Post("rollback", "must disappear")).block());
        assertTrue(rootCause(failure) instanceof PostService.DeliberateRollback,
                () -> "unexpected failure: " + failure);
        assertEquals(0L, posts.count().block());
    }

    private static Throwable rootCause(Throwable failure) {
        Throwable current = failure;
        while (current.getCause() != null && current.getCause() != current) current = current.getCause();
        return current;
    }

    private static Connection jdbcConnection() throws Exception {
        String url = System.getenv().getOrDefault("ROUSE_JDBC_URL",
                "jdbc:postgresql://127.0.0.1:5432/rouse_fixture");
        String user = System.getenv().getOrDefault("ROUSE_PG_USER", "postgres");
        String password = System.getenv().getOrDefault("ROUSE_PG_PASSWORD", "rouse-fixture");
        return DriverManager.getConnection(url, user, password);
    }
}
