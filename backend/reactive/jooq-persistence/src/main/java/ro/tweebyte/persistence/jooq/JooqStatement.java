/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.Parameter;
import io.r2dbc.spi.Result;
import io.r2dbc.spi.Statement;
import org.jooq.DSLContext;
import org.jooq.Param;
import org.jooq.QueryPart;
import org.jooq.SQLDialect;
import org.jooq.impl.DSL;
import org.reactivestreams.Publisher;
import reactor.core.publisher.Flux;

final class JooqStatement implements Statement {

	// PostgreSQL bind markers emitted by Spring's PostgreSQL BindMarkersFactory.
	// These are application SQL statements, never schema scripts or user-supplied SQL.
	private static final Pattern MARKER = Pattern.compile("\\$([1-9][0-9]*)");

	private final DSLContext dsl;

	private final String sql;

	private final Connection connection;

	private final List<Map<Integer, QueryPart>> batch = new ArrayList<>();

	private final Map<Integer, QueryPart> bindings = new HashMap<>();

	private String returning;

	private int fetchSize;

	JooqStatement(DSLContext dsl, String sql, Connection connection) {
		this.dsl = dsl;
		this.sql = sql;
		this.connection = connection;
	}

	@Override
	public Statement add() {
		this.batch.add(Map.copyOf(this.bindings));
		this.bindings.clear();
		return this;
	}

	@Override
	public Statement bind(int index, Object value) {
		Objects.checkIndex(index, Integer.MAX_VALUE);
		Objects.requireNonNull(value, "value");
		QueryPart parameter = value instanceof Parameter typed
				? DSL.val(typed.getValue(), typed.getType().getJavaType()) : DSL.val(value);
		this.bindings.put(index, parameter);
		return this;
	}

	@Override
	public Statement bind(String marker, Object value) {
		return bind(markerIndex(marker), value);
	}

	@Override
	public Statement bindNull(int index, Class<?> type) {
		Objects.checkIndex(index, Integer.MAX_VALUE);
		this.bindings.put(index, DSL.val(null, type));
		return this;
	}

	@Override
	public Statement bindNull(String marker, Class<?> type) {
		return bindNull(markerIndex(marker), type);
	}

	@Override
	public Statement returnGeneratedValues(String... columns) {
		this.returning = columns.length == 0 ? "*" : Arrays.stream(columns)
			.map(JooqStatement::unquoteIdentifier)
			.map(DSL::name)
			.map(this.dsl::render)
			.collect(Collectors.joining(", "));
		return this;
	}

	private static String unquoteIdentifier(String column) {
		if (column.length() >= 2) {
			String quote = column.substring(0, 1);
			if ((quote.equals("\"") || quote.equals("`")) && column.endsWith(quote)) {
				return column.substring(1, column.length() - 1).replace(quote + quote, quote);
			}
		}
		return column;
	}

	@Override
	public Statement fetchSize(int rows) {
		this.fetchSize = rows;
		return this;
	}

	@Override
	public Publisher<? extends Result> execute() {
		var executions = new ArrayList<>(this.batch);
		if (executions.isEmpty() || !this.bindings.isEmpty()) {
			executions.add(Map.copyOf(this.bindings));
		}
		return Flux.fromIterable(executions).map(this::query);
	}

	private Result query(Map<Integer, QueryPart> parameters) {
		if (this.dsl.dialect().family() != SQLDialect.POSTGRES) {
			QueryPart[] ordered = new QueryPart[parameters.size()];
			for (int index = 0; index < ordered.length; index++) {
				ordered[index] = Objects.requireNonNull(parameters.get(index), "Unbound positional jOOQ parameter");
			}
			if (this.returning != null && this.dsl.dialect().family() == SQLDialect.MYSQL) {
				Object[] values = Arrays.stream(ordered).map(parameter -> ((Param<?>) parameter).getValue()).toArray();
				return JooqResult.mysqlInsert(this.dsl, this.sql, ordered, values, this.returning, this.connection);
			}
			return result(this.sql, ordered);
		}
		var values = new ArrayList<QueryPart>();
		String query = MARKER.matcher(this.sql).replaceAll(match -> {
			var parameter = parameters.get(markerIndex(match.group()));
			if (parameter == null) {
				throw new IllegalStateException("Missing PostgreSQL binding for " + match.group());
			}
			values.add(parameter);
			return "{" + (values.size() - 1) + "}";
		});
		return result(query, values.toArray(QueryPart[]::new));
	}

	private Result result(String query, QueryPart[] values) {
		return new JooqResult(this.dsl, this.returning == null ? query : query + " RETURNING " + this.returning,
				values, this.fetchSize);
	}

	private static int markerIndex(String marker) {
		if (!MARKER.matcher(marker).matches()) {
			throw new IllegalArgumentException("Expected a PostgreSQL positional bind marker");
		}
		return Integer.parseInt(marker.substring(1)) - 1;
	}

}
