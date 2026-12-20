/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import ro.tweebyte.tweetservice.entity.HashtagEntity;
import ro.tweebyte.tweetservice.model.HashtagProjection;
import ro.tweebyte.tweetservice.model.TweetHashtag;

@Repository
public interface HashtagRepository extends JpaRepository<HashtagEntity, UUID>, HashtagStore {

	@Override
	<S extends HashtagEntity> S save(S entity);

	Optional<HashtagEntity> findByText(String text);

	List<HashtagEntity> findByTextIn(Collection<String> texts);

	@Query(value = TweetQueries.HASHTAGS, nativeQuery = true)
	List<HashtagEntity> findHashtagsByTweetId(UUID tweetId);

	// Batched lookup: one join over the tweet_hashtag table resolves the
	// hashtags for a whole page of tweets, replacing the per-tweet
	// findHashtagsByTweetId fan-out. Each row carries its tweet id so the
	// service can group hashtags back per tweet.
	@Query(TweetQueries.PAGE_HASHTAGS)
	List<TweetHashtag> findHashtagsByTweetIdIn(@Param("tweetIds") Collection<UUID> tweetIds);

	// NULLIF supplies a typed null using the hashtag identifier's per-engine UUID mapping.
	@Query(TweetQueries.PAGE_RELATIONS)
	List<Object[]> findRelationRowsByTweetIdIn(@Param("tweetIds") Collection<UUID> tweetIds);

	// No LIMIT — returns every hashtag ordered by usage, matching reactive's
	// findPopularHashtags() which applies no pagination either.
	@Query(TweetQueries.POPULAR)
	List<HashtagProjection> findPopularHashtags();

}
