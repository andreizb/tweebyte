/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.UUID;

import org.springframework.data.annotation.Id;
import org.springframework.data.relational.core.mapping.Column;
import org.springframework.data.relational.core.mapping.Table;

@Table("reading_shelf")
record ShelfRow(@Id UUID id, @Column("owner_id") UUID ownerId, @Column("parent_id") UUID parentId,
		String title, long revision) {

	ReadingShelf.Shelf view() {
		return new ReadingShelf.Shelf(this.id, this.ownerId, this.parentId, this.title, this.revision);
	}

}
