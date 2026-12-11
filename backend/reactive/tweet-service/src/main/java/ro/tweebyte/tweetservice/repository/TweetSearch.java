/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import reactor.core.publisher.Flux;

import ro.tweebyte.tweetservice.entity.TweetEntity;

public interface TweetSearch {

	Flux<TweetEntity> findBySimilarity(String searchTerm, int limit, long offset);

}
