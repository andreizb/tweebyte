/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Queue;
import java.util.UUID;
import java.util.function.Function;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatExceptionOfType;

class ShelfStoreTests {

	private static final UUID OWNER = UUID.randomUUID();

	private static final UUID ROOT = UUID.randomUUID();

	private static final UUID CHILD = UUID.randomUUID();

	private static final UUID TWEET = UUID.randomUUID();

	private final ScriptedDatabase db = new ScriptedDatabase();

	private final ShelfController controller = new ShelfController(new ShelfStore(this.db));

	private static Object[] row(UUID id, UUID parent, UUID tweet) {
		return new Object[] { id, OWNER, parent, "saved", 4L, tweet, "article" };
	}

	@Test
	void catalogGroupsCardsAndRetainsShelvesWithNoCards() {
		this.db.returnRows(row(ROOT, null, TWEET), row(ROOT, null, CHILD), row(CHILD, ROOT, null));
		var details = this.controller.catalog(OWNER, 5, 2).block();
		assertThat(details).hasSize(2);
		assertThat(details.getFirst().cards()).extracting(ReadingShelf.Card::id).containsExactly(TWEET, CHILD);
		assertThat(details.getLast().cards()).isEmpty();
		assertThat(this.db.arguments.getFirst()).containsExactly(OWNER, 2, 5);
	}

	@Test
	void pageAndTreePreserveRootAndDescendantOrder() {
		this.db.returnRows(row(ROOT, null, null));
		assertThat(this.controller.page(OWNER, 0, 1).block()).extracting(ReadingShelf.Shelf::id).containsExactly(ROOT);
		this.db.returnRows(row(ROOT, null, null));
		this.db.returnRows(row(CHILD, ROOT, TWEET));
		assertThat(this.controller.tree(ROOT, 1, 4).block()).extracting(detail -> detail.shelf().id())
			.containsExactly(ROOT, CHILD);
		assertThat(this.db.arguments.getLast()).containsExactly(ROOT, 4);
	}

	@Test
	void validatesPageAndTreeBoundsBeforeReadingAndReturnsMissingShelves() {
		assertThatExceptionOfType(ResponseStatusException.class).isThrownBy(() -> this.controller.page(OWNER, -1, 1))
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.BAD_REQUEST);
		assertThatExceptionOfType(ResponseStatusException.class).isThrownBy(() -> this.controller.tree(ROOT, 4, 1))
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.BAD_REQUEST);
		assertThat(this.db.sql).isEmpty();
		this.db.returnRows();
		assertThatExceptionOfType(ResponseStatusException.class).isThrownBy(() -> this.controller.one(ROOT).block())
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.NOT_FOUND);
		this.db.returnRows();
		assertThatExceptionOfType(ResponseStatusException.class).isThrownBy(() -> this.controller.tree(ROOT, 1, 1).block())
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.NOT_FOUND);
	}

	@Test
	void createBindsOwnerAndChecksParentOwnership() {
		this.db.counts.add(1L);
		var root = this.controller.create(OWNER, new ReadingShelf.NewShelf(" root ", null)).block();
		assertThat(root.ownerId()).isEqualTo(OWNER);
		assertThat(this.db.arguments.getLast()).containsExactly(root.id(), OWNER, "root");
		this.db.returnRows(row(ROOT, null, null));
		this.db.counts.add(1L);
		var child = this.controller.create(OWNER, new ReadingShelf.NewShelf(" child ", ROOT)).block();
		assertThat(child.parentId()).isEqualTo(ROOT);
		assertThat(this.db.arguments.getLast()).containsExactly(child.id(), OWNER, "child", ROOT);
	}

	@Test
	void renameDistinguishesAStaleRevisionFromAnUnknownOwner() {
		var rename = new ReadingShelf.Rename(" updated ", 4L);
		this.db.counts.add(1L);
		this.db.returnRows(row(ROOT, null, null));
		assertThat(this.controller.rename(OWNER, ROOT, rename).block().id()).isEqualTo(ROOT);
		assertThat(this.db.arguments.getFirst()).containsExactly("updated", ROOT, OWNER, 4L);
		this.db.counts.add(0L);
		this.db.returnRows(row(ROOT, null, null));
		assertThatExceptionOfType(ResponseStatusException.class).isThrownBy(() -> this.controller.rename(OWNER, ROOT, rename).block())
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.CONFLICT);
		this.db.counts.add(0L);
		this.db.returnRows();
		assertThatExceptionOfType(ResponseStatusException.class).isThrownBy(() -> this.controller.rename(OWNER, ROOT, rename).block())
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.NOT_FOUND);
	}

	@Test
	void appendUsesTheNextSlotAndAdvancesTheRevisionOnlyAfterACompleteInsert() {
		var bookmarks = new ReadingShelf.Bookmarks(List.of(TWEET));
		this.db.returnRows(row(ROOT, null, null));
		this.db.returnRows(new Object[] { 63 });
		this.db.counts.addAll(List.of(1L, 1L));
		assertThat(this.controller.append(OWNER, ROOT, bookmarks).block().revision()).isEqualTo(5L);
		assertThat(this.db.arguments.get(2)[1]).isEqualTo(63);
		int previous = this.db.sql.size();
		this.db.returnRows(row(ROOT, null, null));
		this.db.returnRows(new Object[] { 3 });
		this.db.counts.add(0L);
		assertThatExceptionOfType(ResponseStatusException.class).isThrownBy(() -> this.controller.append(OWNER, ROOT, bookmarks).block())
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.CONFLICT);
		assertThat(this.db.sql.subList(previous, this.db.sql.size())).noneMatch(query -> query.startsWith("UPDATE"));
	}

	@Test
	void duplicateAndOverflowBookmarksAreRejectedWithoutInserting() {
		assertThatExceptionOfType(ResponseStatusException.class)
			.isThrownBy(() -> this.controller.append(OWNER, ROOT, new ReadingShelf.Bookmarks(List.of(TWEET, TWEET))))
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.CONFLICT);
		assertThat(this.db.sql).isEmpty();
		this.db.returnRows(row(ROOT, null, null));
		this.db.returnRows(new Object[] { 64 });
		assertThatExceptionOfType(ResponseStatusException.class)
			.isThrownBy(() -> this.controller.append(OWNER, ROOT, new ReadingShelf.Bookmarks(List.of(TWEET))).block())
			.extracting(ResponseStatusException::getStatusCode).isEqualTo(HttpStatus.CONFLICT);
		assertThat(this.db.sql).noneMatch(query -> query.startsWith("INSERT"));
	}

	private static final class ScriptedDatabase implements ShelfDatabase {

		private final Queue<List<Object[]>> responses = new ArrayDeque<>();

		private final Queue<Long> counts = new ArrayDeque<>();

		private final List<String> sql = new ArrayList<>();

		private final List<Object[]> arguments = new ArrayList<>();

		void returnRows(Object[]... rows) {
			this.responses.add(Arrays.asList(rows));
		}

		@Override
		public <T> Flux<T> rows(String query, Function<Row, T> mapper, Object... args) {
			return Flux.defer(() -> {
				this.sql.add(query);
				this.arguments.add(args);
				return Flux.fromIterable(this.responses.remove()).map(values -> mapper.apply(new Row() {
					@Override
					public <R> R get(int index, Class<R> type) {
						return type.cast(values[index]);
					}
				}));
			});
		}

		@Override
		public Mono<Long> update(String query, Object... args) {
			return Mono.fromSupplier(() -> {
				this.sql.add(query);
				this.arguments.add(args);
				return this.counts.remove();
			});
		}

		@Override
		public <T> Mono<T> transaction(Function<ShelfDatabase, Mono<T>> work) {
			return Mono.defer(() -> work.apply(this));
		}

	}

}
