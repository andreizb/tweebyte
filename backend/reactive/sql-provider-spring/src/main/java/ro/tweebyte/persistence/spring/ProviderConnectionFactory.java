package ro.tweebyte.persistence.spring;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.ConnectionFactoryMetadata;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;

final class ProviderConnectionFactory implements ConnectionFactory {
    private final AsyncSqlProvider provider;

    ProviderConnectionFactory(AsyncSqlProvider provider) {
        this.provider = provider;
    }

    @Override
    public Mono<Connection> create() {
        return Mono.fromFuture(() -> provider.acquire().toCompletableFuture(), true)
                .<Connection>map(ProviderConnection::new)
                .doOnDiscard(AsyncSqlProvider.Session.class, AsyncSqlProvider.Session::close)
                .doOnDiscard(ProviderConnection.class, ProviderConnection::discard)
                .onErrorMap(ProviderConnection::driverError);
    }

    @Override
    public ConnectionFactoryMetadata getMetadata() {
        return () -> "PostgreSQL";
    }
}
