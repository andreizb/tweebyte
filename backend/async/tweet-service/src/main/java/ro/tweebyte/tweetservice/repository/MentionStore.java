/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.UUID;

import ro.tweebyte.tweetservice.entity.MentionEntity;
import ro.tweebyte.tweetservice.model.TweetMention;

public interface MentionStore {

	List<MentionEntity> findMentionsByTweetId(UUID tweetId);

	List<TweetMention> findMentionsByTweetIdIn(Collection<UUID> tweetIds);

}
