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

import ro.tweebyte.persistence.micronaut.MicronautDataSqlProvider;
import ro.tweebyte.persistence.micronaut.MicronautShelfRepository;
import ro.tweebyte.persistence.micronaut.MicronautShelfRow;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;

@Service
@Primary
@Profile("micronaut")
public class MicronautShelfStore extends ShelfStore {

	private final MicronautShelfRepository shelves;

	MicronautShelfStore(ShelfDatabase db, AsyncSqlProvider provider) {
		super(db);
		this.shelves = ((MicronautDataSqlProvider) provider).repositories().shelves();
	}

	private static ReadingShelf.Shelf view(MicronautShelfRow row) {
		return new ReadingShelf.Shelf(row.id(), row.ownerId(), row.parentId(), row.title(), row.revision());
	}

	@Override
	public Mono<ReadingShelf.Shelf> one(UUID id) {
		return this.shelves.findById(id).map(MicronautShelfStore::view).switchIfEmpty(Mono.error(ReadingShelf::missing));
	}

	@Override
	public Mono<List<ReadingShelf.Shelf>> page(UUID owner, int offset, int limit) {
		return this.shelves.roots(owner, limit, offset).map(MicronautShelfStore::view).collectList();
	}

}
