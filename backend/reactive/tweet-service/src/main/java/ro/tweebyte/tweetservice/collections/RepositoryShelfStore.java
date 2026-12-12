/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.List;
import java.util.UUID;

import org.springframework.context.annotation.Primary;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import reactor.core.publisher.Mono;

@Service
@Primary
@Profile("!jooq & !micronaut & !quarkus & !hibernate-mutiny & !hibernate-stage")
class RepositoryShelfStore extends ShelfStore {

	private final ShelfRepository shelves;

	RepositoryShelfStore(ShelfDatabase db, ShelfRepository shelves) {
		super(db);
		this.shelves = shelves;
	}

	@Override
	public Mono<ReadingShelf.Shelf> one(UUID id) {
		return this.shelves.findById(id).map(ShelfRow::view).switchIfEmpty(Mono.error(ReadingShelf::missing));
	}

	@Override
	public Mono<List<ReadingShelf.Shelf>> page(UUID owner, int offset, int limit) {
		return this.shelves.roots(owner, limit, offset).map(ShelfRow::view).collectList();
	}

}
