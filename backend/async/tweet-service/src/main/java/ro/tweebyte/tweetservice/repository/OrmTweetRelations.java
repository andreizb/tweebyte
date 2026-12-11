/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.tweetservice.entity.HashtagEntity;
import ro.tweebyte.tweetservice.entity.MentionEntity;
import ro.tweebyte.tweetservice.model.HashtagDto;
import ro.tweebyte.tweetservice.model.HashtagProjection;
import ro.tweebyte.tweetservice.model.TweetHashtag;
import ro.tweebyte.tweetservice.model.TweetMention;

@Transactional(readOnly = true)
public class OrmTweetRelations implements HashtagStore, MentionStore {

	private final EntityManagerTweetAccess database;

	public OrmTweetRelations(EntityManagerTweetAccess database) {
		this.database = database;
	}

	@Override
	@Transactional
	public <S extends HashtagEntity> S save(S hashtag) {
		if (hashtag.getId() == null) {
			this.database.persist(hashtag);
			return hashtag;
		}
		return this.database.merge(hashtag);
	}

	@Override
	public Optional<HashtagEntity> findByText(String text) {
		return Optional.ofNullable(this.database.select("select h from HashtagEntity h where h.text=:text", HashtagEntity.class)
			.setParameter("text", text).getSingleResultOrNull());
	}

	@Override
	public List<HashtagEntity> findByTextIn(Collection<String> texts) {
		return this.database.select("select h from HashtagEntity h where h.text in :texts", HashtagEntity.class)
			.setParameter("texts", texts).getResultList();
	}

	@Override
	public List<HashtagEntity> findHashtagsByTweetId(UUID tweetId) {
		List<?> rows = this.database.nativeQuery(TweetQueries.HASHTAGS, HashtagEntity.class)
			.setParameter("tweetId", tweetId).getResultList();
		return rows.stream().map(HashtagEntity.class::cast).toList();
	}

	@Override
	public List<TweetHashtag> findHashtagsByTweetIdIn(Collection<UUID> tweetIds) {
		return this.database.select(TweetQueries.PAGE_HASHTAGS, TweetHashtag.class)
			.setParameter("tweetIds", tweetIds).getResultList();
	}

	@Override
	public List<Object[]> findRelationRowsByTweetIdIn(Collection<UUID> tweetIds) {
		return this.database.select(TweetQueries.PAGE_RELATIONS, Object[].class).setParameter("tweetIds", tweetIds).getResultList();
	}

	@Override
	public List<HashtagProjection> findPopularHashtags() {
		return List.copyOf(this.database.select(TweetQueries.POPULAR, HashtagDto.class).getResultList());
	}

	@Override
	public List<MentionEntity> findMentionsByTweetId(UUID tweetId) {
		return this.database.select(TweetQueries.MENTIONS, MentionEntity.class).setParameter("tweetId", tweetId).getResultList();
	}

	@Override
	public List<TweetMention> findMentionsByTweetIdIn(Collection<UUID> tweetIds) {
		return this.database.select(TweetQueries.PAGE_MENTIONS, TweetMention.class).setParameter("tweetIds", tweetIds).getResultList();
	}

}
