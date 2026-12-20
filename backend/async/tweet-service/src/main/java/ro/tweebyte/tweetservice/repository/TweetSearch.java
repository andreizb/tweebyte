/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.List;

import ro.tweebyte.tweetservice.entity.TweetEntity;

public interface TweetSearch {

	List<TweetEntity> findBySimilarity(String searchTerm, int limit, long offset);

}
