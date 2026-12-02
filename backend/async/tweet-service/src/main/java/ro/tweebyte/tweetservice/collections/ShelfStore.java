/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.LockModeType;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.tweetservice.entity.TweetEntity;

@Service
@RequiredArgsConstructor
@Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
public class ShelfStore {

	private final EntityManager em;

	public ReadingShelf.Shelf one(UUID id) {
		return require(id).view();
	}

	private ShelfEntity require(UUID id) {
		ShelfEntity shelf = this.em.find(ShelfEntity.class, id);
		if (shelf == null) {
			throw ReadingShelf.missing();
		}
		return shelf;
	}

	private ShelfEntity owned(UUID id, UUID owner) {
		ShelfEntity shelf = this.em.find(ShelfEntity.class, id, LockModeType.PESSIMISTIC_WRITE);
		if (shelf == null || !shelf.ownerId.equals(owner)) {
			throw ReadingShelf.missing();
		}
		return shelf;
	}

	public List<ReadingShelf.Shelf> page(UUID owner, int offset, int limit) {
		return this.em.createQuery("from ReadingShelf s where s.ownerId=:owner and s.parentId is null order by s.id",
				ShelfEntity.class).setParameter("owner", owner).setFirstResult(offset).setMaxResults(limit)
			.getResultList().stream().map(ShelfEntity::view).toList();
	}

	public List<ReadingShelf.Detail> catalog(UUID owner, int offset, int limit) {
		List<UUID> ids = this.em.createQuery(
				"select s.id from ReadingShelf s where s.ownerId=:owner and s.parentId is null order by s.id",
				UUID.class).setParameter("owner", owner).setFirstResult(offset).setMaxResults(limit).getResultList();
		if (ids.isEmpty()) {
			return List.of();
		}
		return this.em.createQuery("""
				select distinct s from ReadingShelf s left join fetch s.entries e left join fetch e.tweet
				where s.id in :ids order by s.id
				""", ShelfEntity.class).setParameter("ids", ids).getResultList().stream().map(this::detail).toList();
	}

	private ReadingShelf.Detail detail(ShelfEntity shelf) {
		return new ReadingShelf.Detail(shelf.view(), shelf.entries.stream().map(ShelfEntry::view).toList());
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
			for (ShelfEntity child : this.em.createQuery(
					"from ReadingShelf s where s.parent=:parent order by s.id", ShelfEntity.class)
				.setParameter("parent", shelf).setMaxResults(width).getResultList()) {
				visit(child, depth - 1, width, result);
			}
		}
	}

	@Transactional
	public ReadingShelf.Shelf create(UUID owner, ReadingShelf.NewShelf body) {
		if (body.parentId() != null) {
			owned(body.parentId(), owner);
		}
		ShelfEntity shelf = new ShelfEntity();
		shelf.id = UUID.randomUUID();
		shelf.ownerId = owner;
		shelf.parentId = body.parentId();
		shelf.title = body.title().strip();
		this.em.persist(shelf);
		return shelf.view();
	}

	@Transactional
	public ReadingShelf.Shelf rename(UUID owner, UUID id, ReadingShelf.Rename body) {
		int changed = this.em.createQuery("""
				update ReadingShelf s set s.title=:title, s.revision=s.revision+1
				where s.id=:id and s.ownerId=:owner and s.revision=:rev
				""").setParameter("title", body.title().strip()).setParameter("id", id)
			.setParameter("owner", owner).setParameter("rev", body.revision()).executeUpdate();
		if (changed == 0) {
			owned(id, owner);
			throw ReadingShelf.conflict();
		}
		return one(id);
	}

	@Transactional
	public ReadingShelf.Shelf append(UUID owner, UUID id, ReadingShelf.Bookmarks body) {
		ShelfEntity shelf = owned(id, owner);
		int next = this.em.createQuery(
				"select coalesce(max(e.slot), -1) + 1 from ReadingShelfEntry e where e.shelf=:shelf", Integer.class)
			.setParameter("shelf", shelf).getSingleResult();
		if (next + body.tweetIds().size() > 64) {
			throw ReadingShelf.conflict();
		}
		if (this.em.createQuery("select count(t) from TweetEntity t where t.id in :ids", Long.class)
			.setParameter("ids", body.tweetIds()).getSingleResult() != body.tweetIds().size()
				|| this.em.createQuery("select count(e) from ReadingShelfEntry e where e.shelf=:shelf and e.tweet.id in :ids",
						Long.class).setParameter("shelf", shelf).setParameter("ids", body.tweetIds()).getSingleResult() > 0) {
			throw ReadingShelf.conflict();
		}
		for (UUID tweetId : body.tweetIds()) {
			ShelfEntry entry = new ShelfEntry();
			entry.id = new ShelfEntry.Key(id, tweetId);
			entry.shelf = shelf;
			entry.tweet = this.em.getReference(TweetEntity.class, tweetId);
			entry.slot = next++;
			this.em.persist(entry);
		}
		this.em.flush();
		this.em.createQuery("update ReadingShelf s set s.revision=s.revision+1 where s.id=:id")
			.setParameter("id", id).executeUpdate();
		this.em.refresh(shelf);
		return shelf.view();
	}

}
