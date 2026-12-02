/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import java.util.Locale;
import java.util.function.BiFunction;
import java.util.function.Function;
import java.util.function.Predicate;

import io.r2dbc.spi.R2dbcException;
import io.r2dbc.spi.Result;
import io.r2dbc.spi.Row;
import io.r2dbc.spi.RowMetadata;
import org.jooq.DSLContext;
import org.jooq.QueryPart;
import org.jooq.exception.DataAccessException;
import org.reactivestreams.Publisher;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

final class JooqResult implements Result {

	private final DSLContext dsl;

	private final String sql;

	private final QueryPart[] bindings;

	private final int fetchSize;

	private final Predicate<Segment> predicate;

	JooqResult(DSLContext dsl, String sql, QueryPart[] bindings, int fetchSize) {
		this(dsl, sql, bindings, fetchSize, segment -> true);
	}

	private JooqResult(DSLContext dsl, String sql, QueryPart[] bindings, int fetchSize, Predicate<Segment> predicate) {
		this.dsl = dsl;
		this.sql = sql;
		this.bindings = bindings;
		this.fetchSize = fetchSize;
		this.predicate = predicate;
	}

	@Override
	public Publisher<Long> getRowsUpdated() {
		return affectedRows().filter(count -> this.predicate.test((UpdateCount) () -> count));
	}

	@Override
	public <T> Publisher<T> map(BiFunction<Row, RowMetadata, ? extends T> mapper) {
		return rows().filter(row -> this.predicate.test((RowSegment) () -> row))
			.map(row -> mapper.apply(row, row.getMetadata()));
	}

	@Override
	public Result filter(Predicate<Segment> filter) {
		return new JooqResult(this.dsl, this.sql, this.bindings, this.fetchSize, this.predicate.and(filter));
	}

	@Override
	public <T> Publisher<T> flatMap(Function<Segment, ? extends Publisher<? extends T>> mapper) {
		String statement = this.sql.stripLeading().toUpperCase(Locale.ROOT);
		if (statement.startsWith("SELECT") || statement.startsWith("WITH") || statement.contains(" RETURNING ")) {
			return rows().<Segment>map(row -> (RowSegment) () -> row).filter(this.predicate).concatMap(mapper);
		}
		return affectedRows().<Segment>map(count -> (UpdateCount) () -> count).filter(this.predicate).flatMapMany(mapper);
	}

	private Flux<Row> rows() {
		return Flux.from(this.dsl.resultQuery(this.sql, this.bindings).fetchSize(this.fetchSize))
			.<Row>map(JooqRow::new)
			.onErrorMap(DataAccessException.class, JooqResult::unwrapDriverError);
	}

	private Mono<Long> affectedRows() {
		return Mono.from(this.dsl.query(this.sql, this.bindings))
			.map(Integer::longValue)
			.onErrorMap(DataAccessException.class, JooqResult::unwrapDriverError);
	}

	private static Throwable unwrapDriverError(DataAccessException failure) {
		Throwable cause = failure.getCause();
		while (cause != null) {
			if (cause instanceof R2dbcException) {
				return cause;
			}
			cause = cause.getCause();
		}
		return failure;
	}

}
