/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.interactionservice.entity.LikeEntity;
import ro.tweebyte.interactionservice.model.TweetCount;

@DirectInteractionRepository
public class OrmLikeStore extends OrmInteractionStore<LikeEntity> implements LikeStore {

	OrmLikeStore(EntityManagerInteractionAccess database) {
		super(database, LikeEntity.class);
	}

	@Override
	public List<LikeEntity> findByUserIdAndLikeableType(UUID userId, LikeEntity.LikeableType likeableType, int limit, int offset) {
		return this.database.select(InteractionQueries.LIKES_FOR_USER, LikeEntity.class).setParameter("userId", userId)
			.setParameter("likeableType", likeableType).setParameter("limit", limit).setParameter("offset", offset).getResultList();
	}

	@Override
	public List<TweetCount> countByLikeableIdInAndLikeableType(Collection<UUID> tweetIds, LikeEntity.LikeableType likeableType) {
		return this.database.select(InteractionQueries.LIKE_COUNTS, TweetCount.class).setParameter("tweetIds", tweetIds)
			.setParameter("likeableType", likeableType).getResultList();
	}

	@Override
	public Optional<LikeEntity> findByUserIdAndLikeableIdAndLikeableType(UUID userId, UUID likeableId, LikeEntity.LikeableType likeableType) {
		String hql = "select l from LikeEntity l where l.userId=:user and l.likeableId=:target and l.likeableType=:kind";
		return Optional.ofNullable(this.database.select(hql, LikeEntity.class).setParameter("user", userId)
			.setParameter("target", likeableId).setParameter("kind", likeableType).getSingleResultOrNull());
	}

	@Override
	public List<LikeEntity> findByLikeableIdAndLikeableType(UUID likeableId, LikeEntity.LikeableType likeableType, int limit, int offset) {
		return this.database.select(InteractionQueries.LIKES_FOR_TARGET, LikeEntity.class).setParameter("likeableId", likeableId)
			.setParameter("likeableType", likeableType).setParameter("limit", limit).setParameter("offset", offset).getResultList();
	}

	@Override
	public long countByLikeableIdAndLikeableType(UUID likeableId, LikeEntity.LikeableType likeableType) {
		return this.database.select("select count(l) from LikeEntity l where l.likeableId=:id and l.likeableType=:kind", Long.class)
			.setParameter("id", likeableId).setParameter("kind", likeableType).getSingleResult();
	}

	@Override
	@Transactional
	public void deleteByUserIdAndLikeableIdAndLikeableType(UUID userId, UUID likeableId, LikeEntity.LikeableType likeableType) {
		findByUserIdAndLikeableIdAndLikeableType(userId, likeableId, likeableType).ifPresent(this.database::remove);
	}

}
