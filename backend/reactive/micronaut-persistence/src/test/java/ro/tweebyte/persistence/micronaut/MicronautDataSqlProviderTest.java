/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;
import java.util.ServiceLoader;

import org.junit.jupiter.api.Test;
import ro.tweebyte.persistence.spi.SqlProviderFactory;
import ro.tweebyte.persistence.spi.SqlSettings;

class MicronautDataSqlProviderTest {

	@Test
	void registersMicronautProfileAndBuildsGeneratedRepositoryBeansWithoutConnecting() {
		SqlProviderFactory factory = ServiceLoader.load(SqlProviderFactory.class)
			.stream()
			.map(ServiceLoader.Provider::get)
			.filter(candidate -> candidate.profiles().contains("micronaut"))
			.findFirst()
			.orElseThrow();
		assertTrue(factory.profiles().contains("micronaut"));

		try (MicronautDataSqlProvider provider = (MicronautDataSqlProvider) factory.open("micronaut",
				new SqlSettings(URI.create("postgresql://127.0.0.1:1/tweebyte"), "unused", "unused", 7, null, null))) {
			assertNotNull(provider.repositories().users());
			assertNotNull(provider.repositories().tweets());
			assertNotNull(provider.repositories().likes());
		}
	}

	@Test
	void rejectsUnsupportedSchemesAndIncompleteTlsSettingsBeforeStartingContext() {
		assertThrows(IllegalArgumentException.class, () -> MicronautDataSqlProvider.open(
				new SqlSettings(URI.create("mysql://localhost/test"), "u", "p", 2, null, null)));
		assertThrows(IllegalArgumentException.class, () -> MicronautDataSqlProvider.open(
				new SqlSettings(URI.create("postgresql://localhost/test"), "u", "p", 2, null, "/tmp/root.crt")));
	}
}
