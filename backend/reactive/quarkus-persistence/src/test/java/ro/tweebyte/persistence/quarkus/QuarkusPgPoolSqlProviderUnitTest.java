/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

import java.net.URI;
import java.util.List;
import java.util.concurrent.CompletionException;

import io.vertx.mutiny.core.Vertx;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Session;
import ro.tweebyte.persistence.spi.SqlFailure;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Exercises provider validation on an ordinary JUnit runtime, outside Arc enhancement. */
class QuarkusPgPoolSqlProviderUnitTest {

    @Test
    void providerValidatesConfigurationAndPoolLifecycle() {
        Vertx vertx = Vertx.vertx();
        QuarkusPgPoolSqlProvider provider = new QuarkusPgPoolSqlProvider(vertx);
        try {
            assertThrows(IllegalArgumentException.class, () -> provider.configure(null));
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    new SqlSettings(URI.create("postgresql://localhost:5432/db"), "user", "password", 0,
                            "DISABLE", null)));
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    new SqlSettings(URI.create("postgresql://localhost:5432/db"), "user", "password", 2,
                            "PREFER", null)));
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    new SqlSettings(URI.create("postgresql://localhost:5432/db"), "user", "password", 2,
                            "VERIFY_FULL", null)));

            provider.configure(new SqlSettings(URI.create("postgresql://localhost:5432/db"),
                    "fixture-user", "fixture-password", 2, "DISABLE", null));
            assertThrows(IllegalStateException.class, () -> provider.configure(
                    new SqlSettings(URI.create("postgresql://localhost:5432/db"),
                            "fixture-user", "fixture-password", 2, "DISABLE", null)));
            provider.close();
            provider.close();
            assertThrows(CompletionException.class, () -> provider.acquire().toCompletableFuture().join());
        } finally {
            provider.close();
            vertx.getDelegate().close().toCompletionStage().toCompletableFuture().join();
        }
    }

    @Test
    void standaloneProviderAcquiresExecutesAndMapsPostgresErrorsWhenFixtureIsConfigured() {
        String url = System.getenv("TWEEBYTE_QUARKUS_IT_URL");
        String username = System.getenv("TWEEBYTE_QUARKUS_IT_USERNAME");
        String password = System.getenv("TWEEBYTE_QUARKUS_IT_PASSWORD");
        Assumptions.assumeTrue(url != null && !url.isBlank()
                        && username != null && !username.isBlank()
                        && password != null && !password.isBlank(),
                "Set TWEEBYTE_QUARKUS_IT_URL/USERNAME/PASSWORD to enable PostgreSQL provider checks");

        Vertx vertx = Vertx.vertx();
        QuarkusPgPoolSqlProvider provider = new QuarkusPgPoolSqlProvider(vertx);
        Session session = null;
        try {
            provider.configure(new SqlSettings(URI.create(url), username, password,
                    Integer.parseInt(System.getenv().getOrDefault("TWEEBYTE_QUARKUS_IT_POOL_SIZE", "2")),
                    System.getenv().getOrDefault("TWEEBYTE_QUARKUS_IT_SSL_MODE", "DISABLE"),
                    System.getenv("TWEEBYTE_QUARKUS_IT_SSL_ROOT_CERT")));
            session = provider.acquire().toCompletableFuture().join();
            QueryResult selected = session.execute("SELECT $1::text AS value",
                    List.of(new Parameter("fixture-probe", String.class))).toCompletableFuture().join();
            assertEquals("fixture-probe", selected.rows().getFirst().getFirst());

            Session activeSession = session;
            CompletionException failedQuery = assertThrows(CompletionException.class,
                    () -> activeSession.execute("SELECT 1 / 0", List.of()).toCompletableFuture().join());
            SqlFailure failure = findSqlFailure(failedQuery);
            assertNotNull(failure);
            assertEquals("22012", failure.sqlState());
            assertEquals("PostgreSQL operation failed", failure.getMessage());
        } finally {
            if (session != null) {
                session.close().toCompletableFuture().join();
            }
            provider.close();
            vertx.getDelegate().close().toCompletionStage().toCompletableFuture().join();
        }
        assertThrows(CompletionException.class, () -> provider.acquire().toCompletableFuture().join());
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
