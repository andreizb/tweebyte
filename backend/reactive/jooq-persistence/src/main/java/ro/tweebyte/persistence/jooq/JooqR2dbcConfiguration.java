/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import io.r2dbc.spi.ConnectionFactory;
import org.jooq.SQLDialect;
import org.jooq.tools.jdbc.JDBCUtils;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Profile;
import org.springframework.context.annotation.Primary;
import org.springframework.r2dbc.connection.R2dbcTransactionManager;
import org.springframework.r2dbc.core.DatabaseClient;

/**
 * Retains existing query declarations and entity mapping. All application SQL on
 * the jooq profile executes through jOOQ on the service's existing reactive pool.
 */
@Profile("jooq")
@AutoConfiguration(beforeName = "org.springframework.boot.r2dbc.autoconfigure.R2dbcAutoConfiguration")
public class JooqR2dbcConfiguration {

	public static SQLDialect dialect(ConnectionFactory pool) {
		SQLDialect dialect = JDBCUtils.dialect(pool).family();
		return switch (dialect) {
			case POSTGRES, MYSQL, MARIADB -> dialect;
			default -> throw new IllegalArgumentException("Unsupported jOOQ database: " + pool.getMetadata().getName());
		};
	}

	@Bean
	DatabaseClient r2dbcDatabaseClient(ConnectionFactory pool) {
		return DatabaseClient.create(new JooqConnectionFactory(pool));
	}

	@Bean
	@Primary
	R2dbcTransactionManager r2dbcTransactionManager(DatabaseClient client) {
		// Use the same factory identity for query execution and transaction binding.
		// The underlying pool bean remains available for metrics and lifecycle.
		return new R2dbcTransactionManager(client.getConnectionFactory());
	}

}
