/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import java.util.Locale;
import java.util.function.BiFunction;
import java.util.function.Function;
import java.util.function.Predicate;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.R2dbcException;
import io.r2dbc.spi.Result;
import io.r2dbc.spi.Row;
import io.r2dbc.spi.RowMetadata;
import org.jooq.DSLContext;
import org.jooq.Field;
import org.jooq.Name;
import org.jooq.Param;
import org.jooq.QueryPart;
import org.jooq.Record;
import org.jooq.exception.DataAccessException;
import org.jooq.impl.DSL;
import org.jooq.impl.QOM;
import org.reactivestreams.Publisher;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

final class JooqResult implements Result {

	private final DSLContext dsl;

	private final String sql;

	private final QueryPart[] bindings;

	private final int fetchSize;

	private final Predicate<Segment> predicate;

	private final Readback readback;

	JooqResult(DSLContext dsl, String sql, QueryPart[] bindings, int fetchSize) {
		this(dsl, sql, bindings, fetchSize, segment -> true, null);
	}

	private JooqResult(DSLContext dsl, String sql, QueryPart[] bindings, int fetchSize, Predicate<Segment> predicate,
			Readback readback) {
		this.dsl = dsl;
		this.sql = sql;
		this.bindings = bindings;
		this.fetchSize = fetchSize;
		this.predicate = predicate;
		this.readback = readback;
	}

	/** MySQL exposes a connection-local generated number. Tweebyte also inserts assigned binary UUIDs. */
	static JooqResult mysqlInsert(DSLContext dsl, String sql, QueryPart[] bindings, Object[] values,
			String projection, Connection connection) {
		if (!(dsl.parser().parseQuery(sql, values) instanceof QOM.Insert<?> insert)
				|| insert.$values().size() != 1 || insert.$onDuplicateKeyIgnore() || insert.$onDuplicateKeyUpdate()) {
			throw new UnsupportedOperationException("MySQL generated values require a single-row INSERT");
		}
		Name key = DSL.name("id");
		Field<?> value = DSL.field("last_insert_id()", Long.class);
		for (int index = 0; index < insert.$columns().size(); index++) {
			Field<?> column = insert.$columns().get(index);
			if (column.getName().equalsIgnoreCase("id")) {
				Field<?> supplied = insert.$values().getFirst().field(index);
				if (!(supplied instanceof Param<?> parameter) || parameter.getValue() == null) {
					throw new IllegalArgumentException("Expected a bound, non-null assigned id");
				}
				key = column.getUnqualifiedName();
				value = supplied;
				break;
			}
		}
		var readback = new Readback(projection, insert.$into().getQualifiedName(), key, value, connection);
		return new JooqResult(dsl, sql, bindings, 0, segment -> true, readback);
	}

	private record Readback(String projection, Name table, Name key, Field<?> value, Connection connection) {

		Mono<Record> execute(DSLContext context, String insert, QueryPart[] bindings) {
			return Flux.from(context.query(insert, bindings)).single().flatMap(count -> {
				if (count != 1) {
					return Mono.error(new IllegalStateException("Expected one inserted row for generated values"));
				}
				return Flux.from(context.resultQuery("SELECT " + this.projection + " FROM {0} WHERE {1}={2}",
						this.table, this.key, this.value)).single();
			});
		}

		Mono<Record> onConnection(DSLContext context, String insert, QueryPart[] bindings) {
			return Mono.defer(() -> {
				if (!this.connection.isAutoCommit()) {
					return execute(context, insert, bindings);
				}
				// Return the row after COMMIT. A caller may take a single row and immediately cancel.
				return Mono.usingWhen(Mono.from(this.connection.beginTransaction()).thenReturn(this.connection),
						c -> execute(context, insert, bindings), Connection::commitTransaction,
						(c, failure) -> c.rollbackTransaction(), Connection::rollbackTransaction);
			});
		}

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
		return new JooqResult(this.dsl, this.sql, this.bindings, this.fetchSize, this.predicate.and(filter), this.readback);
	}

	@Override
	public <T> Publisher<T> flatMap(Function<Segment, ? extends Publisher<? extends T>> mapper) {
		String statement = this.sql.stripLeading().toUpperCase(Locale.ROOT);
		if (this.readback != null || statement.startsWith("SELECT") || statement.startsWith("WITH") || statement.contains(" RETURNING ")) {
			return rows().<Segment>map(row -> (RowSegment) () -> row).filter(this.predicate).concatMap(mapper);
		}
		return affectedRows().<Segment>map(count -> (UpdateCount) () -> count).filter(this.predicate).flatMapMany(mapper);
	}

	private Flux<Row> rows() {
		Flux<Record> records;
		if (this.readback == null) {
			records = Flux.from(this.dsl.resultQuery(this.sql, this.bindings).fetchSize(this.fetchSize));
		}
		else {
			records = this.readback.onConnection(this.dsl, this.sql, this.bindings).flux();
		}
		return records.<Row>map(JooqRow::new).onErrorMap(DataAccessException.class, JooqResult::unwrapDriverError);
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
