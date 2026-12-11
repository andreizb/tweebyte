/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import ro.tweebyte.interactionservice.entity.LikeEntity;
import ro.tweebyte.interactionservice.model.TweetCount;

public interface LikeStore {

	<S extends LikeEntity> S save(S entity);

	void deleteAll(Iterable<? extends LikeEntity> entities);

	List<LikeEntity> findAll();

	List<LikeEntity> findByUserIdAndLikeableType(UUID userId,
			LikeEntity.LikeableType likeableType, int limit,
			int offset);

	List<TweetCount> countByLikeableIdInAndLikeableType(Collection<UUID> tweetIds,
			LikeEntity.LikeableType likeableType);

	Optional<LikeEntity> findByUserIdAndLikeableIdAndLikeableType(UUID userId, UUID likeableId,
			LikeEntity.LikeableType likeableType);

	List<LikeEntity> findByLikeableIdAndLikeableType(UUID likeableId,
			LikeEntity.LikeableType likeableType, int limit,
			int offset);

	long countByLikeableIdAndLikeableType(UUID likeableId, LikeEntity.LikeableType likeableType);

	void deleteByUserIdAndLikeableIdAndLikeableType(UUID userId, UUID likeableId, LikeEntity.LikeableType likeableType);

}
