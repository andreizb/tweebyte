/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.List;

import io.r2dbc.spi.Batch;
import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.ConnectionFactoryMetadata;
import io.r2dbc.spi.Result;
import org.jooq.DSLContext;
import org.jooq.SQLDialect;
import org.jooq.conf.Settings;
import org.jooq.impl.DSL;
import org.reactivestreams.Publisher;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

final class JooqConnectionFactory implements ConnectionFactory {

	private final ConnectionFactory delegate;

	private final SQLDialect dialect;

	JooqConnectionFactory(ConnectionFactory delegate) {
		this.delegate = delegate;
		this.dialect = JooqR2dbcConfiguration.dialect(delegate);
	}

	@Override
	public Publisher<? extends Connection> create() {
		return Mono.from(this.delegate.create()).map(this::wrap);
	}

	@Override
	public ConnectionFactoryMetadata getMetadata() {
		return this.delegate.getMetadata();
	}

	private Connection wrap(Connection connection) {
		DSLContext dsl = DSL.using(connection, this.dialect, new Settings().withExecuteLogging(false)
			.withParseDialect(this.dialect).withParseNameCase(org.jooq.conf.ParseNameCase.AS_IS));
		return (Connection) Proxy.newProxyInstance(Connection.class.getClassLoader(), new Class<?>[] { Connection.class },
				(proxy, method, args) -> {
					return switch (method.getName()) {
						case "createStatement" -> new JooqStatement(dsl, (String) args[0], connection);
						case "createBatch" -> new JooqBatch(dsl);
						case "equals" -> proxy == args[0];
						case "hashCode" -> System.identityHashCode(proxy);
						default -> {
							try {
								yield method.invoke(connection, args);
							}
							catch (InvocationTargetException failure) {
								throw failure.getCause();
							}
						}
					};
				});
	}

	private static final class JooqBatch implements Batch {

		private final DSLContext dsl;

		private final List<String> statements = new ArrayList<>();

		JooqBatch(DSLContext dsl) {
			this.dsl = dsl;
		}

		@Override
		public Batch add(String sql) {
			this.statements.add(sql);
			return this;
		}

		@Override
		public Publisher<? extends Result> execute() {
			return Flux.fromIterable(List.copyOf(this.statements))
				.map(sql -> new JooqResult(this.dsl, sql, new org.jooq.QueryPart[0], 0));
		}

	}

}
