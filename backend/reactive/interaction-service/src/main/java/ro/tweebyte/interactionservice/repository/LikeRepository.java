/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.UUID;

import org.springframework.data.r2dbc.repository.Query;
import org.springframework.data.repository.reactive.ReactiveCrudRepository;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import ro.tweebyte.interactionservice.entity.LikeEntity;
import ro.tweebyte.interactionservice.model.TweetCount;

@Repository
public interface LikeRepository extends ReactiveCrudRepository<LikeEntity, UUID> {

	@Query("""
			SELECT p.* FROM (SELECT l.*, ROW_NUMBER() OVER (ORDER BY l.id) AS page_row
			FROM likes l WHERE l.user_id=:userId AND l.likeable_type=:likeableType) p
			WHERE p.page_row > :offset AND p.page_row <= CAST(:offset AS DECIMAL(20,0)) + :limit ORDER BY p.page_row
			""")
	Flux<LikeEntity> findByUserIdAndLikeableType(UUID userId, String likeableType, int limit, int offset);

	Mono<LikeEntity> findByUserIdAndLikeableIdAndLikeableType(UUID userId, UUID likeableId, String likeableType);

	@Query("""
			SELECT p.* FROM (SELECT l.*, ROW_NUMBER() OVER (ORDER BY l.id) AS page_row
			FROM likes l WHERE l.likeable_id=:likeableId AND l.likeable_type=:likeableType) p
			WHERE p.page_row > :offset AND p.page_row <= CAST(:offset AS DECIMAL(20,0)) + :limit ORDER BY p.page_row
			""")
	Flux<LikeEntity> findByLikeableIdAndLikeableType(UUID likeableId, String likeableType, int limit, int offset);

	Mono<Long> countByLikeableIdAndLikeableType(UUID likeableId, String likeableType);

	@Query("SELECT likeable_id AS tweet_id, COUNT(*) AS total FROM likes "
			+ "WHERE likeable_id IN (:tweetIds) AND likeable_type = :likeableType GROUP BY likeable_id")
	Flux<TweetCount> countByLikeableIdInAndLikeableType(Collection<UUID> tweetIds, String likeableType);

	Mono<Void> deleteByUserIdAndLikeableIdAndLikeableType(UUID userId, UUID likeableId, String likeableType);

}
