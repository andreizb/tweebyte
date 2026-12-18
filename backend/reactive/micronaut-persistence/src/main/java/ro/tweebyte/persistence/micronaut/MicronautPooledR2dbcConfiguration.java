/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import io.micronaut.context.annotation.Bean;
import io.micronaut.context.annotation.Factory;
import io.micronaut.context.annotation.Primary;
import io.micronaut.context.annotation.Replaces;
import io.micronaut.context.annotation.Requires;
import io.micronaut.context.annotation.Value;
import io.micronaut.r2dbc.BasicR2dbcProperties;
import io.micronaut.r2dbc.R2dbcConnectionFactoryBean;
import io.r2dbc.pool.ConnectionPool;
import io.r2dbc.pool.ConnectionPoolConfiguration;
import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactory;
import jakarta.inject.Named;
import jakarta.inject.Singleton;

/** Exposes one Micronaut-managed pool to both SPI sessions and generated repositories. */
@Factory
@Requires(property = "r2dbc.datasources.default.driver", value = "postgresql")
public class MicronautPooledR2dbcConfiguration {

	@Bean(preDestroy = "dispose")
	@Singleton
	@Primary
	@Named("default")
	@Replaces(bean = ConnectionFactory.class, factory = R2dbcConnectionFactoryBean.class)
	public ConnectionPool connectionFactory(BasicR2dbcProperties properties,
			@Value("${tweebyte.micronaut.pool.max-size:16}") int maxSize) {
		ConnectionFactory driverFactory = ConnectionFactories.get(properties.builder().build());
		ConnectionPoolConfiguration poolConfiguration = ConnectionPoolConfiguration.builder(driverFactory)
			.initialSize(0)
			.maxSize(maxSize)
			.build();
		return new ConnectionPool(poolConfiguration);
	}
}
