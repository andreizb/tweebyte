/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;

import org.junit.jupiter.api.Test;

import ro.tweebyte.persistence.spi.SqlSettings;

class QuarkusSqlProviderFactoryTest {
    private final QuarkusSqlProviderFactory factory = new QuarkusSqlProviderFactory();

    @Test
    void advertisesOnlyTheRunScriptProfile() {
        assertEquals(java.util.Set.of("quarkus"), this.factory.profiles());
    }

    @Test
    void rejectsAnUnknownProfileBeforeResolvingCdi() {
        IllegalArgumentException failure = assertThrows(IllegalArgumentException.class,
                () -> this.factory.open("other", null));
        assertTrue(failure.getMessage().contains("Unsupported Quarkus SQL profile"));
    }

    @Test
    void settingsToStringNeverIncludesCredentialMaterial() {
        SqlSettings settings = new SqlSettings(URI.create("postgresql://localhost:5432/db"),
                "secret-user", "secret-password", 8, "VERIFY_CA", "/ca.pem");
        String rendered = settings.toString();
        assertTrue(!rendered.contains("secret-user"));
        assertTrue(!rendered.contains("secret-password"));
    }
}
