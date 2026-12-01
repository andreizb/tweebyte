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
    private final ConnectionPool writer;
    private final ConnectionPool reader;

    ReactivePools(Environment env) {
        writer = pool(env,false);
        reader = "standby".equals(env.getProperty("collections.read-route")) ? pool(env,true) : null;
    }

    private static ConnectionPool pool(Environment env, boolean reader) {
        String url = env.getRequiredProperty(reader ? "COLLECTION_READER_URL" : "spring.r2dbc.url");
        if (url.startsWith("r2dbc:pool:")) throw new IllegalArgumentException("The portable service owns both pools; use a driver URL");
        var options = ConnectionFactoryOptions.parse(url).mutate()
                .option(ConnectionFactoryOptions.USER,env.getRequiredProperty(reader ? "COLLECTION_READER_USER" : "spring.r2dbc.username"))
                .option(ConnectionFactoryOptions.PASSWORD,env.getRequiredProperty(reader ? "COLLECTION_READER_PASSWORD" : "spring.r2dbc.password"))
                .build();
        var pool = ConnectionPoolConfiguration.builder(ConnectionFactories.get(options)).initialSize(0)
                .maxSize(env.getRequiredProperty(reader ? "COLLECTION_READER_POOL" : "spring.r2dbc.pool.max-size",Integer.class));
        return new ConnectionPool(pool.build());
    }

    @Override public Mono<Connection> create() {
        return Mono.deferContextual(ctx -> {
            if ("standby".equals(ctx.getOrDefault(ROUTE,"primary"))) {
                return reader==null ? Mono.error(new IllegalStateException("Missing reader pool")) : reader.create();
            }
            return writer.create();
        });
    }

    @Override public ConnectionFactoryMetadata getMetadata() { return writer.getMetadata(); }

    @Override public void destroy() {
        if (reader!=null) reader.dispose();
        writer.dispose();
    }
}
