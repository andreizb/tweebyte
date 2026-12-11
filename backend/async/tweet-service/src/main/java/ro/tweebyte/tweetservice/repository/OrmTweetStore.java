/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

import jakarta.persistence.LockModeType;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.query.QueryUtils;
import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.tweetservice.entity.TweetEntity;

@Transactional(readOnly = true)
public class OrmTweetStore implements TweetStore {

	private static final String WITH_RELATIONS = "select t from TweetEntity t left join fetch t.mentions "
			+ "left join fetch t.hashtags where t.id=:id";

	private final EntityManagerTweetAccess database;

	public OrmTweetStore(EntityManagerTweetAccess database) {
		this.database = database;
	}

	@Override
	@Transactional
	public <S extends TweetEntity> S save(S entity) {
		if (entity.getVersion() == null) {
			this.database.persist(entity);
			return entity;
		}
		return this.database.merge(entity);
	}

	@Override
	@Transactional
	public void delete(TweetEntity tweet) {
		TweetEntity managed = this.database.find(TweetEntity.class, tweet.getId());
		if (managed != null) {
			this.database.remove(managed);
		}
	}

	@Override
	public Optional<TweetEntity> findById(UUID id) {
		return Optional.ofNullable(this.database.select(WITH_RELATIONS, TweetEntity.class)
			.setParameter("id", id).getSingleResultOrNull());
	}

	@Override
	public Optional<TweetEntity> findByIdAndUserId(UUID id, UUID userId) {
		return Optional.ofNullable(this.database.select(WITH_RELATIONS + " and t.userId=:owner", TweetEntity.class)
			.setParameter("id", id).setParameter("owner", userId).getSingleResultOrNull());
	}

	@Override
	public Optional<TweetEntity> findLockedByIdAndUserId(UUID id, UUID userId) {
		return Optional.ofNullable(this.database.select(TweetQueries.OWNED, TweetEntity.class)
			.setParameter("id", id).setParameter("userId", userId).setLockMode(LockModeType.PESSIMISTIC_WRITE)
			.getSingleResultOrNull());
	}

	@Override
	@Transactional
	public void claimRevision(TweetEntity tweet, long expectedRevision) {
		this.database.flush();
		if (tweet.getVersion() == expectedRevision) {
			this.database.claimRevision(tweet);
		}
	}

	private List<TweetEntity> page(String predicate, Object owners, Pageable pageable) {
		String hql = QueryUtils.applySorting("select t from TweetEntity t where " + predicate, pageable.getSort(), "t");
		var query = this.database.select(hql, TweetEntity.class).setParameter("owners", owners);
		if (pageable.isPaged()) {
			query.setFirstResult(Math.toIntExact(pageable.getOffset())).setMaxResults(pageable.getPageSize());
		}
		return query.getResultList();
	}

	@Override
	public List<TweetEntity> findByUserId(UUID userId, Pageable pageable) {
		return page("t.userId=:owners", userId, pageable);
	}

	@Override
	public List<TweetEntity> findByUserIdIn(List<UUID> userIds, Pageable pageable) {
		return userIds.isEmpty() ? List.of() : page("t.userId in :owners", userIds, pageable);
	}

	@Override
	public List<TweetEntity> findByUserIdOrderByCreatedAtDescIdDesc(UUID userId) {
		return this.database.select("select t from TweetEntity t where t.userId=:owner order by t.createdAt desc, t.id desc",
				TweetEntity.class).setParameter("owner", userId).getResultList();
	}

	@Override
	public List<TweetEntity> findByHashtag(String hashtag, Pageable page) {
		var query = this.database.select(TweetQueries.BY_HASHTAG, TweetEntity.class).setParameter("hashtag", hashtag);
		if (page.isPaged()) {
			query.setFirstResult(Math.toIntExact(page.getOffset())).setMaxResults(page.getPageSize());
		}
		return query.getResultList();
	}

	public List<TweetEntity> findBySimilarity(String searchTerm, int limit, long offset) {
		List<?> rows = this.database.nativeQuery(TweetQueries.SIMILARITY, TweetEntity.class)
			.setParameter("searchTerm", searchTerm).setParameter("limit", limit).setParameter("offset", offset).getResultList();
		return rows.stream().map(TweetEntity.class::cast).toList();
	}

	@Override
	public List<UUID> findReferencedMediaIds() {
		List<?> rows = this.database.nativeQuery(TweetQueries.MEDIA_REFERENCES, String.class).getResultList();
		return rows.stream().map(String.class::cast).map(UUID::fromString).toList();
	}

}
