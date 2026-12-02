/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.UUID;

import org.springframework.data.r2dbc.repository.Query;
import org.springframework.data.repository.reactive.ReactiveCrudRepository;
import reactor.core.publisher.Flux;

interface ShelfRepository extends ReactiveCrudRepository<ShelfRow, UUID> {

	@Query("SELECT id, owner_id, parent_id, title, revision FROM reading_shelf "
			+ "WHERE owner_id=:owner AND parent_id IS NULL ORDER BY id LIMIT :limit OFFSET :offset")
	Flux<ShelfRow> roots(UUID owner, int limit, int offset);

}
