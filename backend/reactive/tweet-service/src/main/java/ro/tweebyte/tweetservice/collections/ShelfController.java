/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.List;
import java.util.UUID;

import jakarta.validation.Valid;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@RequestMapping("/collections")
public class ShelfController {

	private final ShelfStore store;

	@Autowired
	ShelfController(ObjectProvider<ShelfStore> stores) {
		this(stores.getObject());
	}

	public ShelfController(ShelfStore store) {
		this.store = store;
	}

	@GetMapping("/shelves/{id}")
	public Mono<ReadingShelf.Shelf> one(@PathVariable UUID id) {
		return this.store.one(id);
	}

	@GetMapping("/owners/{owner}/shelves")
	public Mono<List<ReadingShelf.Shelf>> page(@PathVariable UUID owner,
			@RequestParam(defaultValue = "0") int offset,
			@RequestParam(defaultValue = "12") int limit) {
		ReadingShelf.bounds(offset, 0, 5_000_000);
		ReadingShelf.bounds(limit, 1, 64);
		return this.store.page(owner, offset, limit);
	}

	@GetMapping("/owners/{owner}/catalog")
	public Mono<List<ReadingShelf.Detail>> catalog(@PathVariable UUID owner,
			@RequestParam(defaultValue = "0") int offset,
			@RequestParam(defaultValue = "12") int limit) {
		ReadingShelf.bounds(offset, 0, 5_000_000);
		ReadingShelf.bounds(limit, 1, 64);
		return this.store.catalog(owner, offset, limit);
	}

	@GetMapping("/shelves/{id}/tree")
	public Mono<List<ReadingShelf.Detail>> tree(@PathVariable UUID id,
			@RequestParam(defaultValue = "1") int depth,
			@RequestParam(defaultValue = "4") int width) {
		ReadingShelf.bounds(depth, 0, 3);
		ReadingShelf.bounds(width, 1, 5);
		return this.store.tree(id, depth, width);
	}

	@PostMapping("/owners/{owner}/shelves")
	@ResponseStatus(HttpStatus.CREATED)
	public Mono<ReadingShelf.Shelf> create(@PathVariable UUID owner,
			@Valid @RequestBody ReadingShelf.NewShelf body) {
		return this.store.create(owner, body);
	}

	@PutMapping("/owners/{owner}/shelves/{id}")
	public Mono<ReadingShelf.Shelf> rename(@PathVariable UUID owner,
			@PathVariable UUID id,
			@Valid @RequestBody ReadingShelf.Rename body) {
		return this.store.rename(owner, id, body);
	}

	@PostMapping("/owners/{owner}/shelves/{id}/cards")
	public Mono<ReadingShelf.Shelf> append(@PathVariable UUID owner,
			@PathVariable UUID id,
			@Valid @RequestBody ReadingShelf.Bookmarks body) {
		if (body.tweetIds().stream().distinct().count() != body.tweetIds().size()) {
			throw ReadingShelf.conflict();
		}
		return this.store.append(owner, id, body);
	}

}
