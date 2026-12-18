/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.micronaut;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.CompletionStage;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.R2dbcException;
import io.r2dbc.spi.Result;
import io.r2dbc.spi.Row;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;
import ro.tweebyte.persistence.spi.SqlFailure;

/** One physical R2DBC connection; it is also the unit of transaction affinity. */
final class MicronautDataSession implements AsyncSqlProvider.Session {

	private final ConnectionFactory connectionFactory;
	private final MicronautDataRepositories repositories;
	private Connection connection;
	private boolean inTransaction;

	MicronautDataSession(ConnectionFactory connectionFactory, MicronautDataRepositories repositories) {
		this.connectionFactory = connectionFactory;
		this.repositories = repositories;
	}

	@Override
	public CompletionStage<Void> begin() {
		return connection().flatMap(connection -> Mono.from(connection.beginTransaction())
				.doOnSuccess(ignored -> this.inTransaction = true))
			.then().toFuture();
	}

	@Override
	public CompletionStage<Void> commit() {
		return connection().flatMap(connection -> Mono.from(connection.commitTransaction())
				.doOnSuccess(ignored -> this.inTransaction = false))
			.then().toFuture();
	}

	@Override
	public CompletionStage<Void> rollback() {
		return connection().flatMap(connection -> Mono.from(connection.rollbackTransaction())
				.doOnSuccess(ignored -> this.inTransaction = false))
			.then().toFuture();
	}

	@Override
	public CompletionStage<Void> close() {
		return Mono.defer(() -> {
			if (this.connection == null) {
				return Mono.empty();
			}
			Mono<Void> rollback = this.inTransaction ? Mono.from(this.connection.rollbackTransaction()) : Mono.empty();
			return rollback.then(Mono.from(this.connection.close()));
		}).toFuture();
	}

	@Override
	public CompletionStage<QueryResult> execute(String sql, List<Parameter> parameters) {
		return Mono.defer(() -> {
			Mono<Optional<QueryResult>> routed = this.inTransaction
					? Mono.empty()
					: this.repositories.executeKnownPrimaryKeyRead(sql, parameters);
			return routed.flatMap(Mono::justOrEmpty)
				.switchIfEmpty(Mono.defer(() -> executeOnSession(sql, parameters)));
		}).toFuture();
	}

	private Mono<QueryResult> executeOnSession(String sql, List<Parameter> parameters) {
		return connection().flatMap(connection -> {
			var statement = connection.createStatement(sql);
			for (int index = 0; index < parameters.size(); index++) {
				Parameter parameter = parameters.get(index);
				if (parameter.value() == null) {
					statement.bindNull(index, parameter.type());
				}
				else {
					statement.bind(index, parameter.value());
				}
			}
			List<String> columns = new ArrayList<>();
			List<List<Object>> rows = new ArrayList<>();
			long[] updated = { 0L };
			return Flux.from(statement.execute())
				.concatMap(result -> Flux.from(result.flatMap(segment -> Mono.just(segment))))
				.doOnNext(segment -> {
					if (segment instanceof Result.RowSegment rowSegment) {
						Row row = rowSegment.row();
						var metadata = row.getMetadata().getColumnMetadatas();
						if (columns.isEmpty()) {
							metadata.forEach(column -> columns.add(column.getName()));
						}
						List<Object> values = new ArrayList<>(metadata.size());
						for (int column = 0; column < metadata.size(); column++) {
							values.add(row.get(column));
						}
						rows.add(Collections.unmodifiableList(values));
					}
					else if (segment instanceof Result.UpdateCount updateCount) {
						updated[0] += updateCount.value();
					}
				})
				.then(Mono.fromSupplier(() -> new QueryResult(List.copyOf(columns), List.copyOf(rows), updated[0])))
				.onErrorMap(failure -> failure instanceof R2dbcException r2dbc
						? new SqlFailure(r2dbc.getSqlState(), r2dbc.getMessage(), r2dbc)
						: failure);
		});
	}

	private Mono<Connection> connection() {
		return Mono.defer(() -> this.connection == null
				? Mono.from(this.connectionFactory.create()).doOnNext(connection -> this.connection = connection)
				: Mono.just(this.connection));
	}
}
