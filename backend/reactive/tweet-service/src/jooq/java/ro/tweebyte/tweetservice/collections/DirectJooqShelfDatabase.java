/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import java.util.function.Function;

import io.r2dbc.spi.ConnectionFactory;
import org.jooq.DSLContext;
import org.jooq.SQLDialect;
import org.jooq.impl.DSL;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.jooq.JooqR2dbcConfiguration;

/** Runs the shelf API through jOOQ on the service's physical R2DBC pool. */
@Component
@Profile("jooq")
class DirectJooqShelfDatabase implements ShelfDatabase {

	private final DSLContext queries;

	@Autowired
	DirectJooqShelfDatabase(@Qualifier("connectionFactory") ConnectionFactory pool) {
		this(DSL.using(pool, JooqR2dbcConfiguration.dialect(pool)));
	}

	private DirectJooqShelfDatabase(DSLContext queries) {
		this.queries = queries;
	}

	@Override
	public <T> Flux<T> rows(String sql, Function<Row, T> mapper, Object... values) {
		if (!binaryKeys()) {
			return Flux.from(this.queries.resultQuery(sql, values)).map(record -> mapper.apply(record::get));
		}
		return Flux.from(this.queries.resultQuery(sql, bindings(values))).map(record -> mapper.apply(new Row() {
			@Override
			public <R> R get(int index, Class<R> type) {
				return type == UUID.class ? type.cast(PortableDatabase.uuid(record.get(index, byte[].class)))
						: record.get(index, type);
			}
		}));
	}

	@Override
	public Mono<Long> update(String sql, Object... values) {
		return Flux.from(this.queries.query(sql, bindings(values))).single().map(Integer::longValue);
	}

	private boolean binaryKeys() {
		return this.queries.dialect().family() != SQLDialect.POSTGRES;
	}

	private Object[] bindings(Object[] values) {
		return binaryKeys() ? Arrays.stream(values).map(value -> value instanceof UUID id
				? PortableDatabase.bytes(id) : value).toArray() : values;
	}

	@Override
	public Mono<Long> insertCards(UUID shelf, int firstSlot, List<UUID> tweets) {
		return binaryKeys() ? insertJoinedCards(shelf, firstSlot, tweets, false)
				: ShelfDatabase.super.insertCards(shelf, firstSlot, tweets);
	}

	@Override
	public <T> Mono<T> transaction(Function<ShelfDatabase, Mono<T>> work) {
		return Flux.from(this.queries.transactionPublisher(config ->
				work.apply(new DirectJooqShelfDatabase(config.dsl())))).single();
	}

}
