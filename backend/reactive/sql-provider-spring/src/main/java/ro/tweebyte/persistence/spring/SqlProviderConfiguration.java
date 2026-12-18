package ro.tweebyte.persistence.spring;

import java.util.Arrays;
import java.util.List;
import java.util.ServiceLoader;

import io.r2dbc.spi.ConnectionFactory;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.boot.r2dbc.autoconfigure.R2dbcProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.Environment;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlProviderFactory;
import ro.tweebyte.persistence.spi.SqlSettings;

@Profile("quarkus | micronaut | hibernate-stage | hibernate-mutiny")
@AutoConfiguration(beforeName = "org.springframework.boot.r2dbc.autoconfigure.R2dbcAutoConfiguration")
@EnableConfigurationProperties(R2dbcProperties.class)
public class SqlProviderConfiguration {
    private static final List<String> PROVIDER_PROFILES = List.of(
            "quarkus", "micronaut", "hibernate-stage", "hibernate-mutiny");

    @Bean(destroyMethod = "close")
    AsyncSqlProvider asyncSqlProvider(R2dbcProperties properties, Environment environment) {
        var active = Arrays.stream(environment.getActiveProfiles()).filter(PROVIDER_PROFILES::contains).toList();
        if (active.size() != 1 || environment.matchesProfiles("jooq")) {
            throw new IllegalStateException("Select exactly one Tweebyte persistence provider");
        }
        String profile = active.getFirst();
        var factories = ServiceLoader.load(SqlProviderFactory.class).stream()
                .map(ServiceLoader.Provider::get)
                .filter(factory -> factory.profiles().contains(profile)).toList();
        if (factories.size() != 1) {
            throw new IllegalStateException("Expected one packaged SQL provider for profile " + profile);
        }
        var target = ProviderDatabase.endpoint(properties.getUrl());
        if (!profile.startsWith("hibernate-") && target.database() != ProviderDatabase.POSTGRESQL) {
            throw new IllegalStateException(profile + " requires PostgreSQL");
        }
        var driver = properties.getProperties();
        String sslMode = driver.getOrDefault("sslMode", "VERIFY_CA");
        var settings = new SqlSettings(target.uri(), properties.getUsername(), properties.getPassword(),
                properties.getPool().getMaxSize(), sslMode,
                "DISABLE".equalsIgnoreCase(sslMode) ? null : driver.get("sslRootCert"),
                environment.getProperty("tweebyte.database.isolation"), environment.getProperty("tweebyte.database.schema"));
        return factories.getFirst().open(profile, settings);
    }

    @Bean
    ConnectionFactory connectionFactory(AsyncSqlProvider provider, R2dbcProperties properties) {
        return new ProviderConnectionFactory(provider, ProviderDatabase.endpoint(properties.getUrl()).database());
    }
}
