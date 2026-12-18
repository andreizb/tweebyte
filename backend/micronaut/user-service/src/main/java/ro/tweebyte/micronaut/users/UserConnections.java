/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.micronaut.users;

import io.micronaut.context.annotation.Bean;
import io.micronaut.context.annotation.Factory;
import io.micronaut.context.annotation.Primary;
import io.micronaut.context.annotation.Replaces;
import io.micronaut.context.annotation.Value;
import io.micronaut.r2dbc.BasicR2dbcProperties;
import io.micronaut.r2dbc.R2dbcConnectionFactoryBean;
import io.r2dbc.pool.ConnectionPool;
import io.r2dbc.pool.ConnectionPoolConfiguration;
import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.ConnectionFactoryOptions;
import io.r2dbc.spi.IsolationLevel;
import jakarta.inject.Named;
import jakarta.inject.Singleton;
import reactor.core.publisher.Mono;

@Factory
class UserConnections {
    @Bean(preDestroy = "dispose")
    @Singleton
    @Primary
    @Named("default")
    @Replaces(bean = ConnectionFactory.class, factory = R2dbcConnectionFactoryBean.class)
    ConnectionPool pool(BasicR2dbcProperties properties, @Value("${tweebyte.pool-size}") int size,
                        @Value("${tweebyte.connection-isolation}") String requested) {
        var options = properties.builder().build();
        if ("pool".equals(options.getRequiredValue(ConnectionFactoryOptions.DRIVER))) {
            throw new IllegalArgumentException("USER_R2DBC_URL must identify the physical database driver");
        }
        var level = switch (requested) {
            case "READ COMMITTED" -> IsolationLevel.READ_COMMITTED;
            case "READ UNCOMMITTED" -> IsolationLevel.READ_UNCOMMITTED;
            case "REPEATABLE READ" -> IsolationLevel.REPEATABLE_READ;
            case "SERIALIZABLE" -> IsolationLevel.SERIALIZABLE;
            case "SNAPSHOT" -> IsolationLevel.valueOf("SNAPSHOT");
            default -> throw new IllegalArgumentException("Unknown database isolation: " + requested);
        };
        var config = ConnectionPoolConfiguration.builder(ConnectionFactories.get(options))
                .initialSize(0)
                .maxSize(size)
                .postAllocate(connection -> level.equals(connection.getTransactionIsolationLevel())
                        ? Mono.empty() : connection.setTransactionIsolationLevel(level))
                .build();
        return new ConnectionPool(config);
    }
}
