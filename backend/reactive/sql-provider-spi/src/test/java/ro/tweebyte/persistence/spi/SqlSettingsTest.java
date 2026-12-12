package ro.tweebyte.persistence.spi;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import java.net.URI;

import org.junit.jupiter.api.Test;

class SqlSettingsTest {

	@Test
	void exposesDeploymentSettingsWithoutPrintingCredentialsOrEndpoints() {
		SqlSettings settings = new SqlSettings(URI.create("postgresql://db.example/private"), "db-user", "secret-value",
				32, "verify-full", "/run/secrets/ca.pem");

		assertEquals("postgresql://db.example/private", settings.uri().toString());
		assertEquals("db-user", settings.username());
		assertEquals("secret-value", settings.password());
		assertEquals(32, settings.maxPoolSize());
		assertEquals("verify-full", settings.sslMode());
		assertEquals("/run/secrets/ca.pem", settings.sslRootCertificate());
		assertFalse(settings.toString().contains("secret-value"));
		assertFalse(settings.toString().contains("db.example"));
	}

}
