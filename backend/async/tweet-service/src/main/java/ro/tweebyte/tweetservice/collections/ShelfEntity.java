/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import jakarta.persistence.Cacheable;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.FetchType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.OneToMany;
import jakarta.persistence.OrderBy;
import jakarta.persistence.Table;
import jakarta.persistence.Version;

@Cacheable
@org.hibernate.annotations.Cache(usage = org.hibernate.annotations.CacheConcurrencyStrategy.READ_WRITE, region = "shelves")
@Entity(name = "ReadingShelf")
@Table(name = "reading_shelf")
public class ShelfEntity {

	@Id
	UUID id;

	@Column(name = "owner_id", nullable = false)
	UUID ownerId;

	@Column(name = "parent_id")
	UUID parentId;

	@ManyToOne(fetch = FetchType.LAZY)
	@JoinColumn(name = "parent_id", insertable = false, updatable = false)
	ShelfEntity parent;

	String title;

	@Version
	long revision;

	@OneToMany(mappedBy = "parent")
	@OrderBy("id")
	List<ShelfEntity> children = new ArrayList<>();

	@OneToMany(mappedBy = "shelf")
	@OrderBy("slot")
	List<ShelfEntry> entries = new ArrayList<>();

	ReadingShelf.Shelf view() {
		return new ReadingShelf.Shelf(this.id, this.ownerId, this.parentId, this.title, this.revision);
	}

}
