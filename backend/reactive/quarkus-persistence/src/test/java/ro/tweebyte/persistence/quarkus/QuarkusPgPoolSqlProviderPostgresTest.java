/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.net.URI;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletionException;
import java.util.concurrent.atomic.AtomicBoolean;

import io.quarkus.test.junit.QuarkusTest;
import jakarta.inject.Inject;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.Assumptions;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Session;
import ro.tweebyte.persistence.spi.SqlFailure;
import ro.tweebyte.persistence.spi.SqlSettings;

/**
 * PostgreSQL-backed checks. Set TWEEBYTE_QUARKUS_IT_URL/USERNAME/PASSWORD to an
 * isolated test database to enable; otherwise these tests are skipped and make no
 * network connection. The URL is a Vert.x URI such as postgresql://host:5432/db.
 */
@QuarkusTest
class QuarkusPgPoolSqlProviderPostgresTest {
    private static final AtomicBoolean CONFIGURED = new AtomicBoolean();

    @Inject
    QuarkusPgPoolSqlProvider provider;

    private Session session;
    private String table;

    @BeforeEach
    void acquireTestSession() {
        String url = System.getenv("TWEEBYTE_QUARKUS_IT_URL");
        String username = System.getenv("TWEEBYTE_QUARKUS_IT_USERNAME");
        String password = System.getenv("TWEEBYTE_QUARKUS_IT_PASSWORD");
        Assumptions.assumeTrue(url != null && !url.isBlank()
                        && username != null && !username.isBlank()
                        && password != null && !password.isBlank(),
                "Set TWEEBYTE_QUARKUS_IT_URL/USERNAME/PASSWORD to enable PostgreSQL integration checks");
        if (CONFIGURED.compareAndSet(false, true)) {
            this.provider.configure(new SqlSettings(URI.create(url), username, password,
                    Integer.parseInt(System.getenv().getOrDefault("TWEEBYTE_QUARKUS_IT_POOL_SIZE", "4")),
                    System.getenv().getOrDefault("TWEEBYTE_QUARKUS_IT_SSL_MODE", "DISABLE"),
                    System.getenv("TWEEBYTE_QUARKUS_IT_SSL_ROOT_CERT")));
        }
        this.session = this.provider.acquire().toCompletableFuture().join();
        this.table = "twb_quarkus_it_" + UUID.randomUUID().toString().replace("-", "");
        execute("CREATE TEMP TABLE " + this.table + " (id UUID PRIMARY KEY, handle TEXT UNIQUE NOT NULL, note TEXT)");
    }

    @AfterEach
    void closeSession() {
        if (this.session != null) {
            this.session.close().toCompletableFuture().join();
        }
    }

    @Test
    void preparedCrudPreservesProjectionOrderAndSqlNulls() {
        UUID id = UUID.randomUUID();
        QueryResult inserted = execute("INSERT INTO " + this.table + " (id, handle, note) VALUES ($1, $2, $3)",
                List.of(new Parameter(id, UUID.class), new Parameter("quarkus-user", String.class),
                        new Parameter(null, String.class)));
        assertEquals(1, inserted.rowsUpdated());

        QueryResult selected = execute("SELECT id AS \"MixedId\", handle, note FROM " + this.table + " WHERE id = $1",
                List.of(new Parameter(id, UUID.class)));
        assertEquals(List.of("MixedId", "handle", "note"), selected.columns());
        assertEquals(id, selected.rows().getFirst().getFirst());
        assertEquals("quarkus-user", selected.rows().getFirst().get(1));
        assertEquals(null, selected.rows().getFirst().get(2));
    }

    @Test
    void transactionRollbackSurvivesConstraintFailure() {
        UUID id = UUID.randomUUID();
        execute("INSERT INTO " + this.table + " (id, handle) VALUES ($1, $2)",
                List.of(new Parameter(id, UUID.class), new Parameter("duplicate-handle", String.class)));
        this.session.begin().toCompletableFuture().join();
        execute("INSERT INTO " + this.table + " (id, handle) VALUES ($1, $2)",
                List.of(new Parameter(UUID.randomUUID(), UUID.class), new Parameter("transaction-row", String.class)));

        CompletionException duplicate = assertThrows(CompletionException.class,
                () -> execute("INSERT INTO " + this.table + " (id, handle) VALUES ($1, $2)",
                        List.of(new Parameter(UUID.randomUUID(), UUID.class),
                                new Parameter("duplicate-handle", String.class))));
        SqlFailure sqlFailure = findSqlFailure(duplicate);
        assertNotNull(sqlFailure);
        assertEquals("23505", sqlFailure.sqlState());

        this.session.rollback().toCompletableFuture().join();
        QueryResult rows = execute("SELECT count(*) FROM " + this.table);
        assertEquals(1L, ((Number) rows.rows().getFirst().getFirst()).longValue());
    }

    @Test
    void commitMakesRowsVisibleOnTheSamePooledSession() {
        this.session.begin().toCompletableFuture().join();
        execute("INSERT INTO " + this.table + " (id, handle) VALUES ($1, $2)",
                List.of(new Parameter(UUID.randomUUID(), UUID.class), new Parameter("committed-row", String.class)));
        this.session.commit().toCompletableFuture().join();
        QueryResult count = execute("SELECT count(*) FROM " + this.table);
        assertEquals(1L, ((Number) count.rows().getFirst().getFirst()).longValue());
        assertTrue(count.rowsUpdated() >= 0);
    }

    @Test
    void validatesSqlAndParameterDescriptorsBeforeSendingAQuery() {
        assertThrows(CompletionException.class,
                () -> this.session.execute(null, List.of()).toCompletableFuture().join());
        assertThrows(CompletionException.class,
                () -> this.session.execute("   ", List.of()).toCompletableFuture().join());
        assertThrows(CompletionException.class,
                () -> this.session.execute("SELECT 1", Arrays.asList((Parameter) null))
                        .toCompletableFuture().join());
        assertThrows(IllegalStateException.class, () -> this.session.commit());
        assertThrows(IllegalStateException.class, () -> this.session.rollback());
    }

    @Test
    void mapsMultiRowQueriesAndUpdateCounts() {
        QueryResult generated = execute("SELECT value FROM generate_series(1, 3) AS value ORDER BY value");
        assertEquals(List.of("value"), generated.columns());
        assertEquals(List.of(List.of(1), List.of(2), List.of(3)), generated.rows());

        QueryResult inserted = execute("INSERT INTO " + this.table + " (id, handle) "
                + "SELECT gen_random_uuid(), 'batch-' || value FROM generate_series(1, 3) AS value");
        assertEquals(3, inserted.rowsUpdated());
        assertTrue(inserted.rows().isEmpty());
    }

    @Test
    void readsStoredPostgresBinaryValuesAsByteArrays() {
        byte[] stored = {0, 1, 127, (byte) 255};
        execute("ALTER TABLE " + this.table + " ADD COLUMN asset BYTEA");
        execute("INSERT INTO " + this.table + " (id, handle, asset) VALUES ($1, $2, $3)",
                List.of(new Parameter(UUID.randomUUID(), UUID.class), new Parameter("media", String.class),
                        new Parameter(stored, byte[].class)));

        QueryResult selected = execute("SELECT asset FROM " + this.table);
        byte[] bytes = assertInstanceOf(byte[].class, selected.rows().getFirst().getFirst());
        assertArrayEquals(stored, bytes);
    }

    @Test
    void closingAnActiveSessionRollsBackAndRejectsFurtherOperations() {
        String durableTable = "twb_quarkus_close_" + UUID.randomUUID().toString().replace("-", "");
        execute("CREATE TABLE " + durableTable + " (id INTEGER PRIMARY KEY)");
        Session closing = this.session;
        this.session = null;
        try {
            closing.begin().toCompletableFuture().join();
            closing.execute("INSERT INTO " + durableTable + " (id) VALUES (1)", List.of())
                    .toCompletableFuture().join();
            closing.close().toCompletableFuture().join();
            closing.close().toCompletableFuture().join();

            this.session = this.provider.acquire().toCompletableFuture().join();
            QueryResult count = execute("SELECT count(*) FROM " + durableTable);
            assertEquals(0L, ((Number) count.rows().getFirst().getFirst()).longValue());
        } finally {
            if (this.session != null) {
                execute("DROP TABLE IF EXISTS " + durableTable);
            }
            closing.close().toCompletableFuture().join();
        }
        assertThrows(IllegalStateException.class, () -> closing.begin());
        assertThrows(IllegalStateException.class, () -> closing.commit());
        assertThrows(IllegalStateException.class, () -> closing.rollback());
        assertThrows(IllegalStateException.class,
                () -> closing.execute("SELECT 1", List.of()));
    }

    @Test
    void beginRejectsNestedTransactionsAndConstraintErrorsDoNotExposeSqlDetails() {
        this.session.begin().toCompletableFuture().join();
        assertThrows(CompletionException.class, () -> this.session.begin().toCompletableFuture().join());
        this.session.rollback().toCompletableFuture().join();

        execute("INSERT INTO " + this.table + " (id, handle) VALUES ($1, $2)",
                List.of(new Parameter(UUID.randomUUID(), UUID.class), new Parameter("private-detail", String.class)));
        CompletionException duplicate = assertThrows(CompletionException.class,
                () -> execute("INSERT INTO " + this.table + " (id, handle) VALUES ($1, $2)",
                        List.of(new Parameter(UUID.randomUUID(), UUID.class),
                                new Parameter("private-detail", String.class))));
        SqlFailure sqlFailure = findSqlFailure(duplicate);
        assertNotNull(sqlFailure);
        assertEquals("23505", sqlFailure.sqlState());
        assertEquals("PostgreSQL operation failed", sqlFailure.getMessage());
        assertTrue(!sqlFailure.getMessage().contains("private-detail"));
    }

    private QueryResult execute(String sql) {
        return execute(sql, List.of());
    }

    private QueryResult execute(String sql, List<Parameter> parameters) {
        return this.session.execute(sql, parameters).toCompletableFuture().join();
    }

    private static SqlFailure findSqlFailure(Throwable failure) {
        Throwable cursor = failure;
        while (cursor != null) {
            if (cursor instanceof SqlFailure sqlFailure) {
                return sqlFailure;
            }
            cursor = cursor.getCause();
        }
        return null;
    }
}
