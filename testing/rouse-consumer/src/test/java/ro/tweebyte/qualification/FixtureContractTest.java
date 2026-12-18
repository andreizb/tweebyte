package ro.tweebyte.qualification;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Disabled;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CompletionException;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class FixtureContractTest {
    private static final String ADAPTER = System.getProperty("rouse.adapter", "reference-jdbc");
    private static final Set<String> COMMON_CAPABILITIES = Set.of(
            "postgresql", "crud", "filtered-query", "transactions", "rollback");
    private static FixtureAdapter adapter;

    @BeforeAll
    static void bootstrapAdapter() throws Exception {
        adapter = AdapterProviderLoader.load(ADAPTER);
        Set<String> missing = new HashSet<>(COMMON_CAPABILITIES);
        missing.removeAll(adapter.capabilities());
        assertTrue(missing.isEmpty(), "Provider " + ADAPTER + " lacks required capabilities: " + missing);
        missing = new HashSet<>(requiredAdapterCapabilities(ADAPTER));
        missing.removeAll(adapter.capabilities());
        assertTrue(missing.isEmpty(), "Provider " + ADAPTER + " lacks adapter-specific capabilities: " + missing);
        await(adapter.bootstrap());
    }

    @AfterAll
    static void closeAdapter() {
        if (adapter != null) adapter.close();
    }

    @BeforeEach
    void cleanFixture() {
        await(adapter.reset());
    }

    @Test
    void bootstrapIsIdempotentAndCrudAndFilteredQueryAreConsistent() {
        assertDoesNotThrow(() -> await(adapter.bootstrap()));
        FixtureAdapter.Post oldest = await(adapter.create("andrei", "first body", "crud-1"));
        FixtureAdapter.Post newest = await(adapter.create("andrei", "second body", "crud-2"));
        await(adapter.create("another-user", "unrelated body", "crud-3"));

        assertTrue(oldest.id() > 0);
        assertEquals(Instant.class, oldest.createdAt().getClass());
        assertEquals(oldest, await(adapter.findById(oldest.id())).orElseThrow());
        List<FixtureAdapter.Post> matching = await(adapter.findByAuthor("andrei", 10));
        assertEquals(2, matching.size());
        assertEquals(List.of(newest.id(), oldest.id()), matching.stream().map(FixtureAdapter.Post::id).toList());

        FixtureAdapter.Post updated = await(adapter.updateBody(oldest.id(), "edited body"));
        assertEquals("edited body", updated.body());
        assertEquals("edited body", await(adapter.findById(oldest.id())).orElseThrow().body());
        assertTrue(await(adapter.delete(oldest.id())));
        assertFalse(await(adapter.delete(oldest.id())));
        assertTrue(await(adapter.findById(oldest.id())).isEmpty());
    }

    @Test
    void transactionCommitsAsOneUnit() {
        List<FixtureAdapter.Post> created = await(adapter.inTransaction(tx ->
                tx.create("commit-user", "one", "commit-1").thenCompose(first ->
                        tx.create("commit-user", "two", "commit-2").thenApply(second -> List.of(first, second)))));
        assertEquals(2, created.size());
        assertTrue(await(adapter.findById(created.getFirst().id())).isPresent());
        assertTrue(await(adapter.findById(created.getLast().id())).isPresent());
    }

    @Test
    void databaseConstraintFailureRollsBackEarlierWritesInTheTransaction() {
        FixtureAdapter.Post seed = await(adapter.create("rollback-user", "existing", "rollback-unique"));
        AtomicReference<Long> firstWriteId = new AtomicReference<>();
        CompletionException failure = assertThrows(CompletionException.class, () -> await(adapter.inTransaction(tx ->
                tx.create("rollback-user", "must roll back", "rollback-first").thenCompose(first -> {
                    firstWriteId.set(first.id());
                    return tx.create("rollback-user", "duplicate key", "rollback-unique");
                }))));

        assertNotNull(failure.getCause());
        assertTrue(await(adapter.findById(seed.id())).isPresent());
        assertTrue(await(adapter.findById(firstWriteId.get())).isEmpty());
        assertTrue(await(adapter.findByAuthor("rollback-user", 20)).stream()
                .noneMatch(post -> post.idempotencyKey().equals("rollback-first")));
    }

    @Test
    void concurrentCrudWorkloadPreservesUniqueRowsAndQueryCardinality() {
        List<CompletionStage<FixtureAdapter.Post>> writes = new ArrayList<>();
        for (int index = 0; index < 24; index++) {
            writes.add(adapter.create("load-user", "payload-" + index, "load-" + index));
        }
        java.util.concurrent.CompletableFuture.allOf(writes.stream()
                .map(CompletionStage::toCompletableFuture)
                .toArray(java.util.concurrent.CompletableFuture[]::new)).join();

        List<FixtureAdapter.Post> result = await(adapter.findByAuthor("load-user", 100));
        assertEquals(24, result.size());
        assertEquals(24, result.stream().map(FixtureAdapter.Post::id).distinct().count());
        assertEquals(24, result.stream().map(FixtureAdapter.Post::idempotencyKey).distinct().count());
    }

    @Test
    @Disabled("Standalone Vert.x qualification is deferred; retained for a future explicit profile")
    void standaloneVertxCancellationAndShutdownReleaseResources() {
        assertInstanceOf(VertxCancellationProbe.class, adapter,
                "standalone Vert.x provider must expose the executable cancellation/lifecycle probe");
        VertxCancellationProbe.Result result = await(
                ((VertxCancellationProbe) adapter).exerciseCancellationAndLifecycle());
        assertTrue(result.pendingOperationStarted(), "probe must start a real pending operation");
        assertTrue(result.eventLoopProgressedWhilePending(), "event loop must progress while work is pending");
        assertTrue(result.cancellationObserved(), "provider must observe cancellation of pending work");
        assertTrue(result.resourcesReleasedAfterStop(), "provider must verify resources were released on stop");
        assertTrue(result.cancellationLatencyMillis() >= 0, "cancellation latency must be measured");
    }

    private static Set<String> requiredAdapterCapabilities(String adapter) {
        return switch (adapter) {
            case "reference-jdbc" -> Set.of();
            case "reference-vertx" -> Set.of("vertx-http-transport", "vertx-runtime", "vertx-pg-client");
            case "reference-jooq-r2dbc" -> Set.of("jooq", "r2dbc-postgresql");
            case "reference-hr-stage" -> Set.of("hibernate-reactive", "completion-stage");
            case "reference-hr-mutiny" -> Set.of("hibernate-reactive", "mutiny");
            case "quarkus" -> Set.of("quarkus-runtime");
            case "vertx-transport" -> Set.of("vertx-http-transport");
            case "vertx-runtime" -> Set.of("vertx-runtime");
            case "loom" -> Set.of("virtual-threads");
            case "jakarta-persistence" -> Set.of("jakarta-persistence");
            case "jakarta-criteria" -> Set.of("jakarta-persistence", "criteria-query");
            case "hibernate-orm" -> Set.of("hibernate-orm");
            case "hibernate-reactive-stage" -> Set.of("hibernate-reactive", "completion-stage");
            case "hibernate-reactive-mutiny" -> Set.of("hibernate-reactive", "mutiny");
            case "spring-boot-starter" -> Set.of("spring-boot-autoconfiguration");
            case "spring-data-jpa" -> Set.of("spring-data-jpa");
            case "spring-data-r2dbc", "r2dbc-postgresql" -> Set.of("r2dbc-postgresql");
            case "micronaut-data" -> Set.of("micronaut-data");
            default -> throw new IllegalArgumentException("Unknown adapter id: " + adapter);
        };
    }

    private static <T> T await(CompletionStage<T> result) {
        return result.toCompletableFuture().join();
    }
}
