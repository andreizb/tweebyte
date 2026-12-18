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

import ro.tweebyte.interactionservice.entity.RetweetEntity;
import ro.tweebyte.interactionservice.model.TweetCount;

@Repository
public interface RetweetRepository extends ReactiveCrudRepository<RetweetEntity, UUID> {

	@Query("""
			SELECT p.* FROM (SELECT r.*, ROW_NUMBER() OVER (ORDER BY r.created_at DESC, r.id) AS page_row
			FROM retweets r WHERE r.retweeter_id=:userId) p WHERE p.page_row > :offset
			AND p.page_row <= CAST(:offset AS DECIMAL(20,0)) + :limit ORDER BY p.page_row
			""")
	Flux<RetweetEntity> findByRetweeterId(UUID userId, int limit, int offset);

	@Query("""
			SELECT p.* FROM (SELECT r.*, ROW_NUMBER() OVER (ORDER BY r.created_at DESC, r.id) AS page_row
			FROM retweets r WHERE r.original_tweet_id=:tweetId) p WHERE p.page_row > :offset
			AND p.page_row <= CAST(:offset AS DECIMAL(20,0)) + :limit ORDER BY p.page_row
			""")
	Flux<RetweetEntity> findByOriginalTweetId(UUID tweetId, int limit, int offset);

	Mono<Long> countByOriginalTweetId(UUID tweetId);

	@Query("SELECT original_tweet_id AS tweet_id, COUNT(*) AS total FROM retweets "
			+ "WHERE original_tweet_id IN (:tweetIds) GROUP BY original_tweet_id")
	Flux<TweetCount> countByOriginalTweetIdIn(Collection<UUID> tweetIds);

	@Query("SELECT media_id FROM retweet_media_references")
	Flux<String> findReferencedMediaIdStrings();

	default Flux<UUID> findReferencedMediaIds() {
		return findReferencedMediaIdStrings().map(UUID::fromString);
	}

}
