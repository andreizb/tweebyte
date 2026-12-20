/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import ro.tweebyte.tweetservice.entity.HashtagEntity;
import ro.tweebyte.tweetservice.model.HashtagProjection;
import ro.tweebyte.tweetservice.model.TweetHashtag;

public interface HashtagStore {

	<S extends HashtagEntity> S save(S entity);

	Optional<HashtagEntity> findByText(String text);

	List<HashtagEntity> findByTextIn(Collection<String> texts);

	List<HashtagEntity> findHashtagsByTweetId(UUID tweetId);

	List<TweetHashtag> findHashtagsByTweetIdIn(Collection<UUID> tweetIds);

	List<Object[]> findRelationRowsByTweetIdIn(Collection<UUID> tweetIds);

	List<HashtagProjection> findPopularHashtags();

}
