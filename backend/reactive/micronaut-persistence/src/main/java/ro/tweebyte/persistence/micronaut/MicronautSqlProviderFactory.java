/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import java.util.Set;

import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlProviderFactory;
import ro.tweebyte.persistence.spi.SqlSettings;

/** ServiceLoader hook for the Micronaut Data provider profile. */
public final class MicronautSqlProviderFactory implements SqlProviderFactory {

	@Override
	public Set<String> profiles() {
		return Set.of("micronaut");
	}

	@Override
	public AsyncSqlProvider open(String profile, SqlSettings settings) {
		if (!profiles().contains(profile)) {
			throw new IllegalArgumentException("Unsupported Micronaut SQL profile: " + profile);
		}
		return MicronautDataSqlProvider.open(settings);
	}
}
