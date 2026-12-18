package ro.tweebyte.persistence.hibernate;

import java.util.Set;

import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlProviderFactory;
import ro.tweebyte.persistence.spi.SqlSettings;

/** ServiceLoader entry point for the two independent Hibernate Reactive APIs. */
public final class HibernateProviderFactory implements SqlProviderFactory {
	public static final String STAGE = "hibernate-stage";
	public static final String MUTINY = "hibernate-mutiny";

	@Override
	public Set<String> profiles() {
		return Set.of(STAGE, MUTINY);
	}

	@Override
	public AsyncSqlProvider open(String profile, SqlSettings settings) {
		return switch (profile) {
			case STAGE -> HibernateProvider.open(settings, true);
			case MUTINY -> HibernateProvider.open(settings, false);
			default -> throw new IllegalArgumentException("Unsupported Hibernate Reactive profile: " + profile);
		};
	}
}
