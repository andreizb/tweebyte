/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.function.Function;

import io.r2dbc.spi.ConnectionFactory;
import org.jooq.DSLContext;
import org.jooq.SQLDialect;
import org.jooq.impl.DSL;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/** Runs the shelf API through jOOQ directly on the PostgreSQL R2DBC pool. */
@Component
@Profile("jooq")
class DirectJooqShelfDatabase implements ShelfDatabase {

	private final DSLContext queries;

	@Autowired
	DirectJooqShelfDatabase(ConnectionFactory pool) {
		this(DSL.using(pool, SQLDialect.POSTGRES));
	}

	private DirectJooqShelfDatabase(DSLContext queries) {
		this.queries = queries;
	}

	@Override
	public <T> Flux<T> rows(String sql, Function<Row, T> mapper, Object... values) {
		return Flux.from(this.queries.resultQuery(sql, values)).map(record -> mapper.apply(record::get));
	}

	@Override
	public Mono<Long> update(String sql, Object... values) {
		return Flux.from(this.queries.query(sql, values)).single().map(Integer::longValue);
	}

	@Override
	public <T> Mono<T> transaction(Function<ShelfDatabase, Mono<T>> work) {
		return Flux.from(this.queries.transactionPublisher(config ->
				work.apply(new DirectJooqShelfDatabase(config.dsl())))).single();
	}

}
