/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import ro.tweebyte.interactionservice.entity.LikeEntity;
import ro.tweebyte.interactionservice.model.TweetCount;

@Repository
public interface LikeRepository extends JpaRepository<LikeEntity, UUID>, LikeStore {

	@Override
	<S extends LikeEntity> S save(S entity);

	@Override
	void deleteAll(Iterable<? extends LikeEntity> entities);

	@Override
	List<LikeEntity> findAll();

	@Override
	default List<LikeEntity> findByUserIdAndLikeableType(UUID userId,
			LikeEntity.LikeableType likeableType, int limit,
			int offset) {
		return (limit != 0) ? findByUserIdAndLikeableType(userId, likeableType, new OffsetPage(offset, limit)) : List.of();
	}

	@Query(InteractionQueries.LIKES_FOR_USER)
	List<LikeEntity> findByUserIdAndLikeableType(@Param("userId") UUID userId,
			@Param("likeableType") LikeEntity.LikeableType likeableType, Pageable page);

	// Batched count: one GROUP BY resolves the like counts for a whole page of
	// tweets, replacing the per-tweet countByLikeableIdAndLikeableType fan-out.
	@Query(InteractionQueries.LIKE_COUNTS)
	List<TweetCount> countByLikeableIdInAndLikeableType(@Param("tweetIds") Collection<UUID> tweetIds,
			@Param("likeableType") LikeEntity.LikeableType likeableType);

	Optional<LikeEntity> findByUserIdAndLikeableIdAndLikeableType(UUID userId, UUID likeableId,
			LikeEntity.LikeableType likeableType);

	@Override
	default List<LikeEntity> findByLikeableIdAndLikeableType(UUID likeableId,
			LikeEntity.LikeableType likeableType, int limit,
			int offset) {
		return (limit != 0) ? findByLikeableIdAndLikeableType(likeableId, likeableType, new OffsetPage(offset, limit)) : List.of();
	}

	@Query(InteractionQueries.LIKES_FOR_TARGET)
	List<LikeEntity> findByLikeableIdAndLikeableType(@Param("likeableId") UUID likeableId,
			@Param("likeableType") LikeEntity.LikeableType likeableType, Pageable page);

	long countByLikeableIdAndLikeableType(UUID likeableId, LikeEntity.LikeableType likeableType);

	void deleteByUserIdAndLikeableIdAndLikeableType(UUID userId, UUID likeableId, LikeEntity.LikeableType likeableType);

}
