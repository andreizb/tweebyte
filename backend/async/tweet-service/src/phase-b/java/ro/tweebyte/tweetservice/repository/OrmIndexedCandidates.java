/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Collection;
import java.util.stream.Stream;

import org.springframework.boot.autoconfigure.condition.ConditionalOnExpression;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Repository;

import ro.tweebyte.search.WordSimilarity;
import ro.tweebyte.tweetservice.entity.TweetEntity;

@Repository
@Primary
@ConditionalOnExpression(DirectTweetConfiguration.ENABLED)
class OrmIndexedCandidates implements IndexedCandidateRows {

	private final EntityManagerTweetAccess database;

	OrmIndexedCandidates(EntityManagerTweetAccess database) {
		this.database = database;
	}

	@Override
	public Stream<TweetEntity> findCandidates(Collection<Integer> keys, int minimum) {
		Stream<?> rows = this.database.nativeQuery(WordSimilarity.CANDIDATES, TweetEntity.class)
			.setHint("org.hibernate.fetchSize", 256).setParameter("keys", keys).setParameter("minimum", minimum).getResultStream();
		return rows.map(TweetEntity.class::cast);
	}

}
