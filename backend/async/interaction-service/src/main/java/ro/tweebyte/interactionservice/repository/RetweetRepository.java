/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import ro.tweebyte.interactionservice.entity.RetweetEntity;
import ro.tweebyte.interactionservice.model.TweetCount;

@Repository
public interface RetweetRepository extends JpaRepository<RetweetEntity, UUID>, RetweetStore {

	@Override
	<S extends RetweetEntity> S save(S entity);

	@Override
	void deleteAll(Iterable<? extends RetweetEntity> entities);

	@Override
	Optional<RetweetEntity> findById(UUID id);

	@Override
	List<RetweetEntity> findAll();

	@Override
	void deleteById(UUID id);

	@Query(InteractionQueries.RETWEETS_FOR_USER)
	List<RetweetEntity> findByRetweeterId(@Param("retweeterId") UUID userId, @Param("limit") int limit,
			@Param("offset") int offset);

	@Query(InteractionQueries.RETWEETS_FOR_TWEET)
	List<RetweetEntity> findByOriginalTweetId(@Param("originalTweetId") UUID tweetId, @Param("limit") int limit,
			@Param("offset") int offset);

	long countByOriginalTweetId(UUID tweetId);

	// Batched count: one GROUP BY resolves the retweet counts for a whole page of
	// tweets, replacing the per-tweet countByOriginalTweetId fan-out.
	@Query(InteractionQueries.RETWEET_COUNTS)
	List<TweetCount> countByOriginalTweetIdIn(@Param("tweetIds") Collection<UUID> tweetIds);

	@Query(value = InteractionQueries.RETWEET_MEDIA,
			nativeQuery = true)
	List<UUID> findReferencedMediaIds();

}
