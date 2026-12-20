/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Collection;
import java.util.UUID;

import org.springframework.data.r2dbc.repository.Query;
import org.springframework.data.repository.Repository;
import org.springframework.data.repository.query.Param;
import reactor.core.publisher.Flux;

import ro.tweebyte.search.WordSimilarity;
import ro.tweebyte.tweetservice.entity.TweetEntity;

public interface IndexedTweetCandidates extends Repository<TweetEntity, UUID> {

	@Query(WordSimilarity.CANDIDATES)
	Flux<TweetEntity> findCandidates(@Param("keys") Collection<Integer> keys, @Param("minimum") int minimum);

}
