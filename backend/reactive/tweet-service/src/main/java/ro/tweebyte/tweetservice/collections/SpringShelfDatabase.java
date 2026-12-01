/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.function.Function;

import org.springframework.context.annotation.Profile;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Component
@Profile("!jooq")
class SpringShelfDatabase implements ShelfDatabase {

	private final DatabaseClient client;

	private final TransactionalOperator transactions;

	SpringShelfDatabase(DatabaseClient client, ReactiveTransactionManager manager) {
		this.client = client;
		this.transactions = TransactionalOperator.create(manager);
	}

	private DatabaseClient.GenericExecuteSpec statement(String sql, Object[] values) {
		StringBuilder nativeSql = new StringBuilder();
		int index = 0;
		for (int i = 0; i < sql.length(); i++) {
			char c = sql.charAt(i);
			if (c == '?') {
				nativeSql.append('$').append(++index);
			}
			else {
				nativeSql.append(c);
			}
		}
		DatabaseClient.GenericExecuteSpec query = this.client.sql(nativeSql.toString());
		for (int i = 0; i < values.length; i++) {
			query = query.bind(i, values[i]);
		}
		return query;
	}

	@Override
	public <T> Flux<T> rows(String sql, Function<Row, T> mapper, Object... values) {
		return statement(sql, values).map((row, metadata) -> mapper.apply(row::get)).all();
	}

	@Override
	public Mono<Long> update(String sql, Object... values) {
		return statement(sql, values).fetch().rowsUpdated();
	}

	@Override
	public <T> Mono<T> transaction(Function<ShelfDatabase, Mono<T>> work) {
		return this.transactions.execute(status -> work.apply(this)).single();
	}

}
