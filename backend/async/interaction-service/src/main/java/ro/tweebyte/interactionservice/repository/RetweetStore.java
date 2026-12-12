/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import ro.tweebyte.interactionservice.entity.RetweetEntity;
import ro.tweebyte.interactionservice.model.TweetCount;

public interface RetweetStore {

	<S extends RetweetEntity> S save(S entity);

	void deleteAll(Iterable<? extends RetweetEntity> entities);

	Optional<RetweetEntity> findById(UUID id);

	List<RetweetEntity> findAll();

	void deleteById(UUID id);

	List<RetweetEntity> findByRetweeterId(UUID userId, int limit,
			int offset);

	List<RetweetEntity> findByOriginalTweetId(UUID tweetId, int limit,
			int offset);

	long countByOriginalTweetId(UUID tweetId);

	List<TweetCount> countByOriginalTweetIdIn(Collection<UUID> tweetIds);

	List<UUID> findReferencedMediaIds();

}
