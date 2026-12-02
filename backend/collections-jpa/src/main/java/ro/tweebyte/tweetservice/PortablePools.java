package ro.tweebyte.tweetservice;

import java.util.Map;
import java.util.Objects;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import org.springframework.core.env.Environment;
import org.springframework.jdbc.datasource.lookup.AbstractRoutingDataSource;

/** Each request keeps one JDBC route for the lifetime of its executor task and transaction. */
final class PortablePools extends AbstractRoutingDataSource implements AutoCloseable {
    private final HikariDataSource writer;
    private final HikariDataSource reader;

    PortablePools(Environment env) {
        writer = pool(env, false);
        reader = Objects.equals(env.getProperty("collections.read-route"),"standby") ? pool(env,true) : null;
        setTargetDataSources(reader==null ? Map.of("primary",writer) : Map.of("primary",writer,"standby",reader));
        setDefaultTargetDataSource(writer);
        setLenientFallback(false);
    }

    private static HikariDataSource pool(Environment env, boolean reader) {
        HikariConfig config = new HikariConfig();
        config.setJdbcUrl(env.getRequiredProperty(reader ? "COLLECTION_READER_URL" : "spring.datasource.url"));
        config.setUsername(env.getRequiredProperty(reader ? "COLLECTION_READER_USER" : "spring.datasource.username"));
        config.setPassword(env.getRequiredProperty(reader ? "COLLECTION_READER_PASSWORD" : "spring.datasource.password"));
        config.setMaximumPoolSize(env.getRequiredProperty(reader ? "COLLECTION_READER_POOL" :
                "spring.datasource.hikari.maximum-pool-size",Integer.class));
        config.setMinimumIdle(0);
        config.setTransactionIsolation(env.getRequiredProperty("spring.datasource.hikari.transaction-isolation"));
        config.setReadOnly(reader);
        config.setPoolName(reader ? "collections-reader" : "collections-writer");
        return new HikariDataSource(config);
    }

    @Override protected Object determineCurrentLookupKey() { return ReadPreference.active(); }
    @Override public void close() {
        if (reader!=null) reader.close();
        writer.close();
    }
}
