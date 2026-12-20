package ro.tweebyte.persistence.hibernate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;
import java.util.Set;

import org.junit.jupiter.api.Test;

import ro.tweebyte.persistence.spi.SqlSettings;

class HibernateProviderFactoryTest {
	private final HibernateProviderFactory factory = new HibernateProviderFactory();

	@Test
	void advertisesStageAndMutinyAsSeparateProfiles() {
		assertEquals(Set.of(HibernateProviderFactory.STAGE, HibernateProviderFactory.MUTINY), factory.profiles());
	}

	@Test
	void rejectsUnknownProfileBeforeProviderBootstrap() {
		IllegalArgumentException failure = assertThrows(IllegalArgumentException.class,
			() -> factory.open("hibernate-unknown", settings("postgresql://localhost/tweebyte", "disable", null)));
		assertTrue(failure.getMessage().contains("Unsupported Hibernate Reactive profile"));
	}

	@Test
	void rejectsUnsupportedSslModeBeforeOwningRuntimeResources() {
		assertThrows(IllegalArgumentException.class,
			() -> factory.open(HibernateProviderFactory.STAGE,
				settings("postgresql://localhost/tweebyte", "prefer", null)));
	}

	@Test
	void requiresRootCertificateForVerifyingTlsModes() {
		for (String mode : Set.of("verify-ca", "verify-full")) {
			assertThrows(IllegalArgumentException.class,
				() -> factory.open(HibernateProviderFactory.MUTINY,
					settings("postgresql://localhost/tweebyte", mode, null)), mode);
		}
	}

	@Test
	void rejectsConnectionUrisContainingEmbeddedCredentials() {
		assertThrows(IllegalArgumentException.class,
			() -> factory.open(HibernateProviderFactory.STAGE,
				settings("postgresql://fixture-user:fixture-password@localhost/tweebyte", "disable", null)));
	}

	@Test
	void rejectsIsolationOutsideTheSelectedDatabaseContractBeforeStartingThePool() {
		assertEquals("SET TRANSACTION ISOLATION LEVEL SNAPSHOT", SessionIsolationPool.statement("sqlserver", "SNAPSHOT"));
		assertEquals("ALTER SESSION SET ISOLATION_LEVEL = SERIALIZABLE", SessionIsolationPool.statement("oracle", "SERIALIZABLE"));
		assertThrows(IllegalArgumentException.class, () -> SessionIsolationPool.statement("oracle", "REPEATABLE READ"));
		assertThrows(IllegalArgumentException.class, () -> SessionIsolationPool.statement("mysql", "SNAPSHOT"));
		assertThrows(IllegalArgumentException.class, () -> SessionIsolationPool.statement("postgresql", "SERIALIZABLE; SELECT 1"));
	}

	private static SqlSettings settings(String uri, String sslMode, String rootCertificate) {
		return new SqlSettings(URI.create(uri), "fixture-user", "fixture-password", 4, sslMode, rootCertificate);
	}
}
