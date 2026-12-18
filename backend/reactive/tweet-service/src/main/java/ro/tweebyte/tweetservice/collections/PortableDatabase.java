/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.nio.ByteBuffer;
import java.util.List;
import java.util.UUID;
import java.util.function.Function;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.data.r2dbc.core.R2dbcEntityTemplate;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Component
@Profile("!jooq")
class PortableDatabase implements ShelfDatabase {
	private final String engine;
	private final DatabaseClient client;
	private final TransactionalOperator transactions;

	PortableDatabase(@Value("${tweebyte.database.engine:${collections.engine:postgresql}}") String engine,
			R2dbcEntityTemplate template, ReactiveTransactionManager tx) {
		this.engine = engine;
		this.client = template.getDatabaseClient();
		this.transactions = TransactionalOperator.create(tx);
	}

	String engine() {
		return this.engine;
	}

	boolean binaryKeys() {
		return this.engine.equals("mysql") || this.engine.equals("mariadb") || this.engine.equals("oracle");
	}

	static byte[] bytes(UUID id) {
		return ByteBuffer.allocate(16).putLong(id.getMostSignificantBits()).putLong(id.getLeastSignificantBits()).array();
	}

	static UUID uuid(byte[] bytes) {
		if (bytes == null) {
			return null;
		}
		ByteBuffer value = ByteBuffer.wrap(bytes);
		return new UUID(value.getLong(), value.getLong());
	}

	private boolean fetchSyntax() {
		return this.engine.equals("sqlserver") || this.engine.equals("oracle");
	}

	@Override
	public String pageClause() {
		return fetchSyntax() ? " OFFSET ? ROWS FETCH NEXT ? ROWS ONLY" : ShelfDatabase.super.pageClause();
	}

	@Override
	public Object[] pageArgs(UUID owner, int offset, int limit) {
		return fetchSyntax() ? new Object[] { owner, offset, limit } : ShelfDatabase.super.pageArgs(owner, offset, limit);
	}

	@Override
	public String limitClause() {
		return fetchSyntax() ? " OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY" : ShelfDatabase.super.limitClause();
	}

	@Override
	public String lockedShelf(String columns) {
		return this.engine.equals("sqlserver")
				? "SELECT " + columns + " FROM reading_shelf WITH (UPDLOCK, ROWLOCK) WHERE id=? AND owner_id=?"
				: ShelfDatabase.super.lockedShelf(columns);
	}

	private DatabaseClient.GenericExecuteSpec statement(String sql, Object[] values) {
		// Service SQL uses positional markers. Spring expands the names into driver-specific markers.
		StringBuilder named = new StringBuilder();
		int bind = 0;
		for (char c : sql.toCharArray()) {
			if (c == '?') {
				named.append(":val").append(bind++);
			}
			else {
				named.append(c);
			}
		}
		if (values.length != bind) {
			throw new IllegalStateException("Mismatched Collections SQL bindings");
		}
		DatabaseClient.GenericExecuteSpec result = this.client.sql(named.toString());
		for (int i = 0; i < values.length; i++) {
			Object value = values[i];
			result = result.bind("val" + i, (value instanceof UUID id && binaryKeys()) ? bytes(id) : value);
		}
		return result;
	}

	@Override
	public <T> Flux<T> rows(String sql, Function<ShelfDatabase.Row, T> mapper, Object... values) {
		return statement(sql, values).map((row, metadata) -> mapper.apply(new ShelfDatabase.Row() {
			@Override
			public <R> R get(int index, Class<R> type) {
				if (type == UUID.class && binaryKeys()) {
					return type.cast(uuid(row.get(index, byte[].class)));
				}
				return row.get(index, type);
			}
		})).all();
	}

	@Override
	public Mono<Long> update(String sql, Object... values) {
		return statement(sql, values).fetch().rowsUpdated();
	}

	@Override
	public <T> Mono<T> transaction(Function<ShelfDatabase, Mono<T>> work) {
		return this.transactions.execute(status -> work.apply(this)).single();
	}

	@Override
	public Mono<Long> insertCards(UUID shelf, int firstSlot, List<UUID> tweets) {
		if (this.engine.equals("postgresql")) {
			return ShelfDatabase.super.insertCards(shelf, firstSlot, tweets);
		}
		return insertJoinedCards(shelf, firstSlot, tweets, this.engine.equals("oracle"));
	}

}
