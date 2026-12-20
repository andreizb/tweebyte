/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;
import java.util.concurrent.CompletionException;

import io.quarkus.test.junit.QuarkusTest;
import io.vertx.mutiny.core.Vertx;
import jakarta.inject.Inject;
import org.junit.jupiter.api.Test;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Tests validation and pool lifecycle without opening a database connection. */
@QuarkusTest
class QuarkusPgPoolSqlProviderConfigurationTest {

    @Inject
    Vertx vertx;

    @Test
    void configureRejectsMissingSettingsAndCredentials() {
        QuarkusPgPoolSqlProvider provider = new QuarkusPgPoolSqlProvider(this.vertx);
        try {
            assertThrows(IllegalArgumentException.class, () -> provider.configure(null));
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    new SqlSettings(URI.create("postgresql://localhost:5432/db"), " ", "pw", 2,
                            "DISABLE", null)));
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    new SqlSettings(URI.create("postgresql://localhost:5432/db"), "user", " ", 2,
                            "DISABLE", null)));
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    new SqlSettings(URI.create("postgresql://localhost:5432/db"), "user", "pw", 0,
                            "DISABLE", null)));
        } finally {
            provider.close();
        }
    }

    @Test
    void tlsRequiresSupportedModeAndExplicitRootCertificate() {
        QuarkusPgPoolSqlProvider provider = new QuarkusPgPoolSqlProvider(this.vertx);
        try {
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    settings("require", "/unused/ca.crt")));
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    settings("VERIFY_CA", null)));
            assertThrows(IllegalArgumentException.class, () -> provider.configure(
                    settings("VERIFY_FULL", " ")));
        } finally {
            provider.close();
        }
    }

    @Test
    void configuringAndClosingPoolIsIdempotentAndReturnsToUnconfiguredState() {
        QuarkusPgPoolSqlProvider provider = new QuarkusPgPoolSqlProvider(this.vertx);
        provider.configure(settings("disable", null));
        assertThrows(IllegalStateException.class, () -> provider.configure(settings("DISABLE", null)));
        provider.close();
        provider.close();
        CompletionException failure = assertThrows(CompletionException.class,
                () -> provider.acquire().toCompletableFuture().join());
        assertTrue(failure.getCause() instanceof IllegalStateException);
        assertTrue(failure.getCause().getMessage().contains("not been configured"));
    }

    @Test
    void unconfiguredAcquireFailsWithoutStartingAnExternalConnection() {
        QuarkusPgPoolSqlProvider provider = new QuarkusPgPoolSqlProvider(this.vertx);
        try {
            CompletionException failure = assertThrows(CompletionException.class,
                    () -> provider.acquire().toCompletableFuture().join());
            assertTrue(failure.getCause() instanceof IllegalStateException);
            assertFalse(failure.getCause().getMessage().isBlank());
        } finally {
            provider.close();
        }
    }

    private static SqlSettings settings(String sslMode, String ca) {
        return new SqlSettings(URI.create("postgresql://localhost:5432/provider_test"),
                "fixture-user", "fixture-password", 2, sslMode, ca);
    }
}
