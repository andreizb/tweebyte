/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import java.util.Set;

import io.quarkus.arc.Arc;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlProviderFactory;
import ro.tweebyte.persistence.spi.SqlSettings;

/** ServiceLoader bridge from the shared Spring persistence adapter into Quarkus CDI. */
public final class QuarkusSqlProviderFactory implements SqlProviderFactory {
    public static final String PROFILE = "quarkus";

    @Override
    public Set<String> profiles() {
        return Set.of(PROFILE);
    }

    @Override
    public AsyncSqlProvider open(String profile, SqlSettings settings) {
        if (!PROFILE.equals(profile)) {
            throw new IllegalArgumentException("Unsupported Quarkus SQL profile: " + profile);
        }
        QuarkusPgPoolSqlProvider provider = Arc.container()
                .instance(QuarkusPgPoolSqlProvider.class)
                .get();
        provider.configure(settings);
        return provider;
    }
}
