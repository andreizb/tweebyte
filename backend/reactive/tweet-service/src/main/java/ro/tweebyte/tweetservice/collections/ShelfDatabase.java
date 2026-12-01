/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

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

}
