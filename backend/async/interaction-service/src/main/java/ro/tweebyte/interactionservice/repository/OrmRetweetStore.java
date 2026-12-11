/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.UUID;

import ro.tweebyte.interactionservice.entity.RetweetEntity;
import ro.tweebyte.interactionservice.model.TweetCount;

@DirectInteractionRepository
public class OrmRetweetStore extends OrmInteractionStore<RetweetEntity> implements RetweetStore {

	OrmRetweetStore(EntityManagerInteractionAccess database) {
		super(database, RetweetEntity.class);
	}

	@Override
	public List<RetweetEntity> findByRetweeterId(UUID userId, int limit, int offset) {
		return this.database.select(InteractionQueries.RETWEETS_FOR_USER, RetweetEntity.class).setParameter("retweeterId", userId)
			.setParameter("limit", limit).setParameter("offset", offset).getResultList();
	}

	@Override
	public List<RetweetEntity> findByOriginalTweetId(UUID tweetId, int limit, int offset) {
		return this.database.select(InteractionQueries.RETWEETS_FOR_TWEET, RetweetEntity.class).setParameter("originalTweetId", tweetId)
			.setParameter("limit", limit).setParameter("offset", offset).getResultList();
	}

	@Override
	public long countByOriginalTweetId(UUID tweetId) {
		return this.database.select("select count(r) from RetweetEntity r where r.originalTweetId=:id", Long.class)
			.setParameter("id", tweetId).getSingleResult();
	}

	@Override
	public List<TweetCount> countByOriginalTweetIdIn(Collection<UUID> tweetIds) {
		return this.database.select(InteractionQueries.RETWEET_COUNTS, TweetCount.class).setParameter("tweetIds", tweetIds).getResultList();
	}

	@Override
	public List<UUID> findReferencedMediaIds() {
		return mediaReferences(InteractionQueries.RETWEET_MEDIA);
	}

}
