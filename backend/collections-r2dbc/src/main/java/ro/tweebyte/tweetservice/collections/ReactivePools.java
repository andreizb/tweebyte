package ro.tweebyte.tweetservice.collections;

import io.r2dbc.pool.ConnectionPool;
import io.r2dbc.pool.ConnectionPoolConfiguration;
import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.ConnectionFactoryMetadata;
import io.r2dbc.spi.ConnectionFactoryOptions;
import org.springframework.beans.factory.DisposableBean;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import reactor.core.publisher.Mono;

/** One connection factory for the transaction manager; the request context selects the underlying pool. */
@Component
class ReactivePools implements ConnectionFactory, DisposableBean {
    static final String ROUTE = ReactivePools.class.getName()+".route";
    record Endpoint(ConnectionPool pool, String driverName, String driverBuild) {}
    private final Endpoint writer;
    private final Endpoint reader;

    ReactivePools(Environment env) {
        writer = pool(env,false);
        reader = "standby".equals(env.getProperty("collections.read-route")) ? pool(env,true) : null;
    }

    private static Endpoint pool(Environment env, boolean reader) {
        String url = env.getRequiredProperty(reader ? "COLLECTION_READER_URL" : "spring.r2dbc.url");
        if (url.startsWith("r2dbc:pool:")) throw new IllegalArgumentException("The portable service owns both pools; use a driver URL");
        var options = ConnectionFactoryOptions.parse(url).mutate()
                .option(ConnectionFactoryOptions.USER,env.getRequiredProperty(reader ? "COLLECTION_READER_USER" : "spring.r2dbc.username"))
                .option(ConnectionFactoryOptions.PASSWORD,env.getRequiredProperty(reader ? "COLLECTION_READER_PASSWORD" : "spring.r2dbc.password"))
                .build();
        var factory = ConnectionFactories.get(options);
        Class<?> driver = factory.getClass();
        String build = driver.getPackage().getImplementationVersion();
        if (build == null) {
            String origin = driver.getProtectionDomain().getCodeSource().getLocation().toExternalForm();
            int end = origin.lastIndexOf(".jar");
            build = end < 0 ? "unavailable" : origin.substring(origin.lastIndexOf('/',end)+1,end+4);
        }
        var pool = ConnectionPoolConfiguration.builder(factory).initialSize(0)
                .maxSize(env.getRequiredProperty(reader ? "COLLECTION_READER_POOL" : "spring.r2dbc.pool.max-size",Integer.class));
        return new Endpoint(new ConnectionPool(pool.build()),driver.getName(),build);
    }

    Endpoint endpoint(String route) {
        if (!"standby".equals(route)) return writer;
        if (reader == null) throw new IllegalStateException("Missing reader pool");
        return reader;
    }

    @Override public Mono<Connection> create() {
        return Mono.deferContextual(ctx -> endpoint(ctx.getOrDefault(ROUTE,"primary")).pool().create());
    }

    @Override public ConnectionFactoryMetadata getMetadata() { return writer.pool().getMetadata(); }

    @Override public void destroy() {
        if (reader!=null) reader.pool().dispose();
        writer.pool().dispose();
    }
}
