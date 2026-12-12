/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.service;

import java.util.Map;
import java.util.UUID;

import ro.tweebyte.tweetservice.model.TweetUpdateRequest;

/**
 * Performs an owner's mutation and its related row changes in a single transaction.
 *
 * @author Tweebyte contributors
 */
public interface OwnedTweetWrites {

	void updateTweetWithRelations(TweetUpdateRequest request, Map<String, UUID> resolvedMentions);

	void deleteOwnedTweet(UUID userId, UUID tweetId);

}
