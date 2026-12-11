package ro.tweebyte.persistence.spring;

import java.net.URI;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CompletionStage;

import org.junit.jupiter.api.Test;
import org.springframework.boot.r2dbc.autoconfigure.R2dbcProperties;
import org.springframework.mock.env.MockEnvironment;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlProviderFactory;
import ro.tweebyte.persistence.spi.SqlSettings;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

public class SqlProviderConfigurationTest {
    private final SqlProviderConfiguration configuration = new SqlProviderConfiguration();

    @Test
    void forwardsSelectedServiceConfigurationToRegisteredFactory() {
        var settings = sample("r2dbc:postgresql://runtime-db:5432/tweebyte");
        var provider = (FixtureProvider) configuration.asyncSqlProvider(settings, profiles("micronaut", "benchmark"));
        assertThat(provider).isNotNull();
        assertThat(provider.settings().uri()).isEqualTo(URI.create("postgresql://runtime-db:5432/tweebyte"));
        assertThat(provider.settings().sslMode()).isEqualTo("VERIFY_CA");
        assertThat(provider.settings().sslRootCertificate()).isEqualTo("/tmp/ca.pem");
        assertThat(provider.settings().maxPoolSize()).isEqualTo(7);
        assertThat(configuration.connectionFactory(provider, settings).getMetadata().getName()).isEqualTo("PostgreSQL");
    }

    @Test
    void omitsTheInheritedCaWhenTheBenchmarkDisablesPostgresTls() {
        var properties = sample("r2dbc:postgresql://runtime-db:5432/tweebyte");
        properties.getProperties().put("sslMode", "DISABLE");
        var provider = (FixtureProvider) configuration.asyncSqlProvider(properties, profiles("micronaut", "benchmark"));
        assertThat(provider.settings().sslMode()).isEqualTo("DISABLE");
        assertThat(provider.settings().sslRootCertificate()).isNull();
    }

    @Test
    void rejectsMissingOrConflictingEngineSelections() {
        var settings = sample("r2dbc:postgresql://runtime-db:5432/tweebyte");
        assertThatThrownBy(() -> configuration.asyncSqlProvider(settings, profiles("quarkus")))
                .hasMessage("Expected one packaged SQL provider for profile quarkus");
        assertThatThrownBy(() -> configuration.asyncSqlProvider(settings, profiles("micronaut", "quarkus")))
                .hasMessage("Select exactly one Tweebyte persistence provider");
        assertThatThrownBy(() -> configuration.asyncSqlProvider(settings, profiles("micronaut", "jooq")))
                .hasMessage("Select exactly one Tweebyte persistence provider");
    }

    @Test
    void rejectsSecretsAndMalformedSettingsInThePostgresqlUri() {
        var environment = profiles("micronaut");
        assertThatThrownBy(() -> configuration.asyncSqlProvider(sample("jdbc:postgresql://localhost/db"), environment))
                .hasMessage("Expected a service R2DBC URL");
        assertThatThrownBy(() -> configuration.asyncSqlProvider(
                sample("r2dbc:postgresql://fixture:fixture-only@bad host/db"), environment))
                .hasMessageStartingWith("Invalid service R2DBC URL at character ").hasMessageNotContaining("fixture-only");
        assertThatThrownBy(() -> configuration.asyncSqlProvider(
                sample("r2dbc:postgresql://fixture:fixture-only@localhost/db"), environment))
                .hasMessage("Set service credentials and driver options as separate properties");
    }

    private static R2dbcProperties sample(String url) {
        var properties = new R2dbcProperties();
        properties.setUrl(url);
        properties.getProperties().putAll(Map.of("sslMode", "VERIFY_CA", "sslRootCert", "/tmp/ca.pem"));
        properties.getPool().setMaxSize(7);
        return properties;
    }

    @Test
    void selectsTheActualDatabaseInSpringAndTheStandaloneProvider() {
        Map<String, String> products = Map.of("postgresql", "PostgreSQL", "mssql", "Microsoft SQL Server",
                "mysql", "MySQL", "mariadb", "MariaDB", "oracle", "Oracle");
        products.forEach((driver, product) -> {
            var settings = sample("r2dbc:" + driver + "://service-db:1111/tweets");
            var environment = profiles("hibernate-stage").withProperty("tweebyte.database.isolation", "serializable");
            var provider = (FixtureProvider) configuration.asyncSqlProvider(settings, environment);
            assertThat(provider.settings().isolation()).isEqualTo("SERIALIZABLE");
            String scheme = driver.equals("mssql") ? "sqlserver" : driver;
            assertThat(provider.settings().uri()).isEqualTo(URI.create(scheme + "://service-db:1111/tweets"));
            assertThat(configuration.connectionFactory(provider, settings).getMetadata().getName()).isEqualTo(product);
        });
        assertThatThrownBy(() -> configuration.asyncSqlProvider(sample("r2dbc:mysql://host/db"), profiles("micronaut")))
                .hasMessage("micronaut requires PostgreSQL");
    }

    private static MockEnvironment profiles(String... names) {
        var environment = new MockEnvironment();
        environment.setActiveProfiles(names);
        return environment;
    }

    public static final class FixtureFactory implements SqlProviderFactory {
        @Override
        public Set<String> profiles() {
            return Set.of("micronaut", "hibernate-stage");
        }

        @Override
        public AsyncSqlProvider open(String profile, SqlSettings settings) {
            return new FixtureProvider(settings);
        }
    }

    private record FixtureProvider(SqlSettings settings) implements AsyncSqlProvider {
        @Override
        public CompletionStage<Session> acquire() {
            throw new UnsupportedOperationException("Factory settings test does not open a session");
        }

        @Override
        public void close() {}
    }
}
