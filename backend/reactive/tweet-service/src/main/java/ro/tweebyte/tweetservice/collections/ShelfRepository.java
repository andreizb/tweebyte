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

	@Query("""
			SELECT id, owner_id, parent_id, title, revision
			FROM (SELECT s.*, ROW_NUMBER() OVER (ORDER BY s.id) AS position_in_page
			      FROM reading_shelf s WHERE s.owner_id=:owner AND s.parent_id IS NULL) ranked
			WHERE position_in_page > :offset AND position_in_page <= CAST(:offset AS DECIMAL(20,0)) + :limit
			ORDER BY position_in_page
			""")
	Flux<ShelfRow> roots(UUID owner, int limit, int offset);

}
