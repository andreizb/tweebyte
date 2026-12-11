package ro.tweebyte.persistence.spring;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.ConnectionFactoryMetadata;
import io.r2dbc.spi.IsolationLevel;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;

final class ProviderConnectionFactory implements ConnectionFactory {
    private final AsyncSqlProvider provider;
    private final ProviderDatabase database;
    private final IsolationLevel poolIsolation;

    ProviderConnectionFactory(AsyncSqlProvider provider, ProviderDatabase database) {
        this.provider = provider;
        this.database = database;
        String configured = provider.configuredIsolation();
        this.poolIsolation = configured == null ? IsolationLevel.READ_COMMITTED : IsolationLevel.valueOf(configured);
    }

    @Override
    public Mono<Connection> create() {
        return Mono.fromFuture(() -> provider.acquire().toCompletableFuture(), true)
                .<Connection>map(session -> new ProviderConnection(session, database, poolIsolation))
                .doOnDiscard(AsyncSqlProvider.Session.class, AsyncSqlProvider.Session::close)
                .doOnDiscard(ProviderConnection.class, ProviderConnection::discard)
                .onErrorMap(ProviderConnection::driverError);
    }

    @Override
    public ConnectionFactoryMetadata getMetadata() {
        return () -> database.product;
    }
}
