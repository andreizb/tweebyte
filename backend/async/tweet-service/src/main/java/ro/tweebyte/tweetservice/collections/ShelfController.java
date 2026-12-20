/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;

import jakarta.validation.Valid;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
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

@RestController
@RequestMapping("/collections")
public class ShelfController {

	private final ShelfStore store;

	private final Executor executor;

	@Autowired
	ShelfController(ObjectProvider<ShelfStore> stores, @Qualifier("ioExecutor") Executor executor) {
		this(stores.getObject(), executor);
	}

	public ShelfController(ShelfStore store, Executor executor) {
		this.store = store;
		this.executor = executor;
	}

	@GetMapping("/shelves/{id}")
	public CompletableFuture<ReadingShelf.Shelf> one(@PathVariable UUID id) {
		return CompletableFuture.supplyAsync(() -> this.store.one(id), this.executor);
	}

	@GetMapping("/owners/{owner}/shelves")
	public CompletableFuture<List<ReadingShelf.Shelf>> page(@PathVariable UUID owner,
			@RequestParam(defaultValue = "0") int offset,
			@RequestParam(defaultValue = "12") int limit) {
		ReadingShelf.bounds(offset, 0, 5_000_000);
		ReadingShelf.bounds(limit, 1, 64);
		return CompletableFuture.supplyAsync(() -> this.store.page(owner, offset, limit), this.executor);
	}

	@GetMapping("/owners/{owner}/catalog")
	public CompletableFuture<List<ReadingShelf.Detail>> catalog(@PathVariable UUID owner,
			@RequestParam(defaultValue = "0") int offset,
			@RequestParam(defaultValue = "12") int limit) {
		ReadingShelf.bounds(offset, 0, 5_000_000);
		ReadingShelf.bounds(limit, 1, 64);
		return CompletableFuture.supplyAsync(() -> this.store.catalog(owner, offset, limit), this.executor);
	}

	@GetMapping("/shelves/{id}/tree")
	public CompletableFuture<List<ReadingShelf.Detail>> tree(@PathVariable UUID id,
			@RequestParam(defaultValue = "1") int depth,
			@RequestParam(defaultValue = "4") int width) {
		ReadingShelf.bounds(depth, 0, 3);
		ReadingShelf.bounds(width, 1, 5);
		return CompletableFuture.supplyAsync(() -> this.store.tree(id, depth, width), this.executor);
	}

	@PostMapping("/owners/{owner}/shelves")
	@ResponseStatus(HttpStatus.CREATED)
	public CompletableFuture<ReadingShelf.Shelf> create(@PathVariable UUID owner,
			@Valid @RequestBody ReadingShelf.NewShelf body) {
		return CompletableFuture.supplyAsync(() -> this.store.create(owner, body), this.executor);
	}

	@PutMapping("/owners/{owner}/shelves/{id}")
	public CompletableFuture<ReadingShelf.Shelf> rename(@PathVariable UUID owner,
			@PathVariable UUID id,
			@Valid @RequestBody ReadingShelf.Rename body) {
		return CompletableFuture.supplyAsync(() -> this.store.rename(owner, id, body), this.executor);
	}

	@PostMapping("/owners/{owner}/shelves/{id}/cards")
	public CompletableFuture<ReadingShelf.Shelf> append(@PathVariable UUID owner,
			@PathVariable UUID id,
			@Valid @RequestBody ReadingShelf.Bookmarks body) {
		if (body.tweetIds().stream().distinct().count() != body.tweetIds().size()) {
			throw ReadingShelf.conflict();
		}
		return CompletableFuture.supplyAsync(() -> this.store.append(owner, id, body), this.executor);
	}

}
