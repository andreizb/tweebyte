/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Collection;
import java.util.UUID;
import java.util.stream.Stream;

import jakarta.persistence.QueryHint;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.jpa.repository.QueryHints;
import org.springframework.data.repository.Repository;
import org.springframework.data.repository.query.Param;

import ro.tweebyte.search.WordSimilarity;
import ro.tweebyte.tweetservice.entity.TweetEntity;

public interface IndexedTweetCandidates extends Repository<TweetEntity, UUID>, IndexedCandidateRows {

	@QueryHints(@QueryHint(name = "org.hibernate.fetchSize", value = "256"))
	@Query(value = WordSimilarity.CANDIDATES, nativeQuery = true)
	Stream<TweetEntity> findCandidates(@Param("keys") Collection<Integer> keys, @Param("minimum") int minimum);

}
