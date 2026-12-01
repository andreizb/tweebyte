/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Service
@RequiredArgsConstructor
public class ShelfStore {

	private static final String COLUMNS = "id, owner_id, parent_id, title, revision";

	private static final String ROOTS = "SELECT " + COLUMNS + " FROM reading_shelf "
			+ "WHERE owner_id=? AND parent_id IS NULL ORDER BY id LIMIT ? OFFSET ?";

	private static final String WITH_CARDS = """
			SELECT s.id, s.owner_id, s.parent_id, s.title, s.revision, t.id, t.content
			FROM (%s) s LEFT JOIN shelf_entry e ON e.shelf_id=s.id
			LEFT JOIN tweets t ON t.id=e.tweet_id ORDER BY s.id, e.slot
			""";

	private final ShelfDatabase db;

	private static ReadingShelf.Shelf shelf(ShelfDatabase.Row row) {
		return new ReadingShelf.Shelf(row.get(0, UUID.class), row.get(1, UUID.class), row.get(2, UUID.class),
				row.get(3, String.class), row.get(4, Long.class));
	}

	private static Mono<ReadingShelf.Shelf> one(ShelfDatabase db, UUID id) {
		return db.rows("SELECT " + COLUMNS + " FROM reading_shelf WHERE id=?", ShelfStore::shelf, id)
			.singleOrEmpty().switchIfEmpty(Mono.error(ReadingShelf::missing));
	}

	public Mono<ReadingShelf.Shelf> one(UUID id) {
		return one(this.db, id);
	}

	public Mono<List<ReadingShelf.Shelf>> page(UUID owner, int offset, int limit) {
		return this.db.rows(ROOTS, ShelfStore::shelf, owner, limit, offset).collectList();
	}

	private record Joined(ReadingShelf.Shelf shelf, ReadingShelf.Card card) {
	}

	private static Flux<ReadingShelf.Detail> details(ShelfDatabase db, String roots, Object... args) {
		return db.rows(WITH_CARDS.formatted(roots), row -> {
			UUID tweet = row.get(5, UUID.class);
			return new Joined(shelf(row), tweet == null ? null : new ReadingShelf.Card(tweet, row.get(6, String.class)));
		}, args).bufferUntilChanged(joined -> joined.shelf().id()).map(group -> {
			List<ReadingShelf.Card> cards = new ArrayList<>();
			for (Joined row : group) {
				if (row.card() != null) {
					cards.add(row.card());
				}
			}
			return new ReadingShelf.Detail(group.getFirst().shelf(), cards);
		});
	}

	public Mono<List<ReadingShelf.Detail>> catalog(UUID owner, int offset, int limit) {
		return details(this.db, ROOTS, owner, limit, offset).collectList();
	}

	public Mono<List<ReadingShelf.Detail>> tree(UUID id, int depth, int width) {
		return this.db.transaction(tx -> details(tx, "SELECT " + COLUMNS + " FROM reading_shelf WHERE id=?", id)
			.singleOrEmpty().switchIfEmpty(Mono.error(ReadingShelf::missing))
			.flatMap(root -> visit(tx, root, depth, width).collectList()));
	}

	private static Flux<ReadingShelf.Detail> visit(ShelfDatabase tx, ReadingShelf.Detail root, int depth, int width) {
		if (depth == 0) {
			return Flux.just(root);
		}
		String children = "SELECT " + COLUMNS + " FROM reading_shelf WHERE parent_id=? ORDER BY id LIMIT ?";
		// Close this result before another statement uses the same transaction connection.
		return Flux.just(root).concatWith(details(tx, children, root.shelf().id(), width).collectList()
			.flatMapMany(rows -> Flux.fromIterable(rows).concatMap(child -> visit(tx, child, depth - 1, width))));
	}

	private static Mono<ReadingShelf.Shelf> owned(ShelfDatabase tx, UUID id, UUID owner) {
		return tx.rows("SELECT " + COLUMNS + " FROM reading_shelf WHERE id=? AND owner_id=? FOR UPDATE",
				ShelfStore::shelf, id, owner).singleOrEmpty().switchIfEmpty(Mono.error(ReadingShelf::missing));
	}

	public Mono<ReadingShelf.Shelf> create(UUID owner, ReadingShelf.NewShelf body) {
		return Mono.defer(() -> {
			UUID id = UUID.randomUUID();
			String title = body.title().strip();
			String insert = "INSERT INTO reading_shelf(id,owner_id,title,parent_id) VALUES(?,?,?,";
			return this.db.transaction(tx -> {
				Mono<Long> work = body.parentId() == null
						? tx.update(insert + "NULL)", id, owner, title)
						: owned(tx, body.parentId(), owner).then(tx.update(insert + "?)", id, owner, title, body.parentId()));
				return work.thenReturn(new ReadingShelf.Shelf(id, owner, body.parentId(), title, 0));
			});
		});
	}

	public Mono<ReadingShelf.Shelf> rename(UUID owner, UUID id, ReadingShelf.Rename body) {
		return this.db.transaction(tx -> tx.update("""
				UPDATE reading_shelf SET title=?, revision=revision+1 WHERE id=? AND owner_id=? AND revision=?
				""", body.title().strip(), id, owner, body.revision()).flatMap(count -> count == 1 ? one(tx, id)
					: owned(tx, id, owner).then(Mono.error(ReadingShelf::conflict))));
	}

	public Mono<ReadingShelf.Shelf> append(UUID owner, UUID id, ReadingShelf.Bookmarks body) {
		return this.db.transaction(tx -> owned(tx, id, owner).flatMap(shelf ->
				tx.rows("SELECT coalesce(max(slot),-1) + 1 FROM shelf_entry WHERE shelf_id=?",
						row -> row.get(0, Integer.class), id).single().flatMap(next -> {
							if (next + body.tweetIds().size() > 64) {
								return Mono.error(ReadingShelf::conflict);
							}
							return tx.update("""
									INSERT INTO shelf_entry(shelf_id,tweet_id,slot)
									SELECT CAST(? AS uuid), x.id, CAST(? AS integer)+CAST(x.pos AS integer)-1
									FROM unnest(CAST(? AS uuid[])) WITH ORDINALITY x(id,pos)
									JOIN tweets t ON t.id=x.id ON CONFLICT (shelf_id,tweet_id) DO NOTHING
									""", id, next, body.tweetIds().toArray(UUID[]::new))
								.flatMap(count -> count == body.tweetIds().size()
										? tx.update("UPDATE reading_shelf SET revision=revision+1 WHERE id=?", id)
										: Mono.error(ReadingShelf::conflict))
								.thenReturn(new ReadingShelf.Shelf(id, owner, shelf.parentId(), shelf.title(),
										shelf.revision() + 1));
						})));
	}

}
