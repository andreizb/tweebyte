/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.List;
import java.util.UUID;
import java.util.function.Function;

import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/** Each callback owns its row only while mapping. SQL and its bind order are service constants. */
interface ShelfDatabase {

	interface Row {
		<T> T get(int index, Class<T> type);
	}

	<T> Flux<T> rows(String sql, Function<Row, T> mapper, Object... values);

	Mono<Long> update(String sql, Object... values);

	<T> Mono<T> transaction(Function<ShelfDatabase, Mono<T>> work);

	default String pageClause() {
		return " LIMIT ? OFFSET ?";
	}

	default Object[] pageArgs(UUID owner, int offset, int limit) {
		return new Object[] { owner, limit, offset };
	}

	default String limitClause() {
		return " LIMIT ?";
	}

	default String lockedShelf(String columns) {
		return "SELECT " + columns + " FROM reading_shelf WHERE id=? AND owner_id=? FOR UPDATE";
	}

	default Mono<Long> insertCards(UUID shelf, int firstSlot, List<UUID> tweets) {
		return update("""
				INSERT INTO shelf_entry(shelf_id,tweet_id,slot)
				SELECT CAST(? AS uuid), x.id, CAST(? AS integer)+CAST(x.pos AS integer)-1
				FROM unnest(CAST(? AS uuid[])) WITH ORDINALITY x(id,pos)
				JOIN tweets t ON t.id=x.id ON CONFLICT (shelf_id,tweet_id) DO NOTHING
				""", shelf, firstSlot, tweets.toArray(UUID[]::new));
	}

}
