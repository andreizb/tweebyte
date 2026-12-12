/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.function.Function;

import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/**
 * Each callback owns its row only while mapping. SQL and its bind order are service constants.
 *
 * @author Tweebyte contributors
 */
interface ShelfDatabase {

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

	/**
	 * Insert matching tweets while the caller holds the shelf lock.
	 * @param shelf shelf that owns the bookmarks
	 * @param firstSlot first position in the ordered shelf
	 * @param tweets tweet identifiers in request order
	 * @param oracle whether the engine requires FROM dual
	 * @return the inserted row count used by the caller to roll back short inserts
	 */
	default Mono<Long> insertJoinedCards(UUID shelf, int firstSlot, List<UUID> tweets, boolean oracle) {
		List<String> rows = new ArrayList<>();
		List<Object> bindings = new ArrayList<>();
		bindings.add(shelf);
		for (UUID tweet : tweets) {
			rows.add("SELECT ? tweet_id, " + (firstSlot + rows.size()) + " slot" + (oracle ? " FROM dual" : ""));
			bindings.add(tweet);
		}
		bindings.add(shelf);
		String sql = "INSERT INTO shelf_entry(shelf_id,tweet_id,slot) SELECT ?,t.id,incoming.slot FROM ("
				+ String.join(" UNION ALL ", rows) + ") incoming JOIN tweets t ON t.id=incoming.tweet_id "
				+ "WHERE NOT EXISTS (SELECT 1 FROM shelf_entry e WHERE e.shelf_id=? AND e.tweet_id=t.id)";
		return update(sql, bindings.toArray());
	}

	interface Row {
		<T> T get(int index, Class<T> type);
	}

}
