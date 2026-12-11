/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.tweetservice.entity.TweetEntity;
import ro.tweebyte.tweetservice.repository.EntityManagerTweetAccess;

@Service
@RequiredArgsConstructor
@Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
public class ShelfStore {

	private final EntityManagerTweetAccess database;

	public ReadingShelf.Shelf one(UUID id) {
		return view(require(id));
	}

	private ShelfEntity require(UUID id) {
		ShelfEntity shelf = this.database.find(ShelfEntity.class, id);
		if (shelf == null) {
			throw ReadingShelf.missing();
		}
		return shelf;
	}

	private ShelfEntity owned(UUID id, UUID owner) {
		ShelfEntity shelf = this.database.findForUpdate(ShelfEntity.class, id);
		if (shelf == null || !shelf.getOwnerId().equals(owner)) {
			throw ReadingShelf.missing();
		}
		return shelf;
	}

	public List<ReadingShelf.Shelf> page(UUID owner, int offset, int limit) {
		return this.database.select("from ReadingShelf s where s.ownerId=:owner and s.parent is null order by s.id",
				ShelfEntity.class).setParameter("owner", owner).setFirstResult(offset).setMaxResults(limit)
			.getResultList().stream().map(this::view).toList();
	}

	public List<ReadingShelf.Detail> catalog(UUID owner, int offset, int limit) {
		List<UUID> ids = this.database.select(
				"select s.id from ReadingShelf s where s.ownerId=:owner and s.parent is null order by s.id",
				UUID.class).setParameter("owner", owner).setFirstResult(offset).setMaxResults(limit).getResultList();
		if (ids.isEmpty()) {
			return List.of();
		}
		return this.database.select("""
				select distinct s from ReadingShelf s left join fetch s.entries e left join fetch e.tweet
				where s.id in :ids order by s.id
				""", ShelfEntity.class).setParameter("ids", ids).getResultList().stream().map(this::detail).toList();
	}

	private ReadingShelf.Shelf view(ShelfEntity shelf) {
		// Reading a proxy's identifier does not fetch another shelf when rendering a tree.
		ShelfEntity parent = shelf.getParent();
		UUID parentId = (parent == null) ? null : (UUID) this.database.identifier(parent);
		return new ReadingShelf.Shelf(shelf.getId(), shelf.getOwnerId(), parentId, shelf.getTitle(), shelf.getRevision());
	}

	private ReadingShelf.Detail detail(ShelfEntity shelf) {
		return new ReadingShelf.Detail(view(shelf), shelf.getEntries().stream().map(ShelfEntry::view).toList());
	}

	public List<ReadingShelf.Detail> tree(UUID id, int depth, int width) {
		List<ReadingShelf.Detail> result = new ArrayList<>();
		visit(require(id), depth, width, result);
		return result;
	}

	private void visit(ShelfEntity shelf, int depth, int width, List<ReadingShelf.Detail> result) {
		result.add(detail(shelf));
		if (depth > 0) {
			// Bound the collection at the database even for a shelf with many children.
			for (ShelfEntity child : this.database.select(
					"from ReadingShelf s where s.parent=:parent order by s.id", ShelfEntity.class)
				.setParameter("parent", shelf).setMaxResults(width).getResultList()) {
				visit(child, depth - 1, width, result);
			}
		}
	}

	@Transactional
	public ReadingShelf.Shelf create(UUID owner, ReadingShelf.NewShelf body) {
		ShelfEntity shelf = new ShelfEntity();
		if (body.parentId() != null) {
			shelf.parent = owned(body.parentId(), owner);
		}
		shelf.id = UUID.randomUUID();
		shelf.ownerId = owner;
		shelf.title = body.title().strip();
		this.database.persist(shelf);
		return view(shelf);
	}

	@Transactional
	public ReadingShelf.Shelf rename(UUID owner, UUID id, ReadingShelf.Rename body) {
		int changed = this.database.update("""
				update ReadingShelf s set s.title=:title, s.revision=s.revision+1
				where s.id=:id and s.ownerId=:owner and s.revision=:rev
				""", Map.of("title", body.title().strip(), "id", id, "owner", owner, "rev", body.revision()));
		if (changed == 0) {
			owned(id, owner);
			throw ReadingShelf.conflict();
		}
		return one(id);
	}

	@Transactional
	public ReadingShelf.Shelf append(UUID owner, UUID id, ReadingShelf.Bookmarks body) {
		ShelfEntity shelf = owned(id, owner);
		int next = this.database.select(
				"select coalesce(max(e.slot), -1) + 1 from ReadingShelfEntry e where e.shelf=:shelf", Integer.class)
			.setParameter("shelf", shelf).getSingleResult();
		if (next + body.tweetIds().size() > 64) {
			throw ReadingShelf.conflict();
		}
		if (this.database.select("select count(t) from TweetEntity t where t.id in :ids", Long.class)
			.setParameter("ids", body.tweetIds()).getSingleResult() != body.tweetIds().size()
				|| this.database.select("select count(e) from ReadingShelfEntry e where e.shelf=:shelf and e.tweet.id in :ids",
						Long.class).setParameter("shelf", shelf).setParameter("ids", body.tweetIds()).getSingleResult() > 0) {
			throw ReadingShelf.conflict();
		}
		for (UUID tweetId : body.tweetIds()) {
			ShelfEntry entry = new ShelfEntry();
			entry.id = new ShelfEntry.Key(id, tweetId);
			entry.shelf = shelf;
			entry.tweet = this.database.reference(TweetEntity.class, tweetId);
			entry.slot = next++;
			this.database.persist(entry);
		}
		this.database.flush();
		this.database.update("update ReadingShelf s set s.revision=s.revision+1 where s.id=:id", Map.of("id", id));
		this.database.refresh(shelf);
		return view(shelf);
	}

}
