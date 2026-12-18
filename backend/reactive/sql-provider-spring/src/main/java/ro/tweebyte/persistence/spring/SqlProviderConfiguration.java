package ro.tweebyte.persistence.spring;

import java.net.URI;
import java.net.URISyntaxException;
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
        String url = properties.getUrl();
        if (url == null || !url.startsWith("r2dbc:postgresql://")) {
            throw new IllegalStateException("Expected the service's PostgreSQL R2DBC URL");
        }
        URI uri;
        try {
            uri = new URI(url.substring("r2dbc:".length()));
        } catch (URISyntaxException invalid) {
            throw new IllegalStateException("Invalid PostgreSQL R2DBC URL at character " + invalid.getIndex());
        }
        if (uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null) {
            throw new IllegalStateException("Set PostgreSQL credentials and options as separate properties");
        }
        var driver = properties.getProperties();
        String sslMode = driver.getOrDefault("sslMode", "VERIFY_CA");
        var settings = new SqlSettings(uri, properties.getUsername(), properties.getPassword(),
                properties.getPool().getMaxSize(), sslMode,
                "DISABLE".equalsIgnoreCase(sslMode) ? null : driver.get("sslRootCert"));
        return factories.getFirst().open(profile, settings);
    }

    @Bean
    ConnectionFactory connectionFactory(AsyncSqlProvider provider) {
        return new ProviderConnectionFactory(provider);
    }
}
