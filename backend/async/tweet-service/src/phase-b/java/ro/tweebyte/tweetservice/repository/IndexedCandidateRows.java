/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Collection;
import java.util.stream.Stream;

import ro.tweebyte.tweetservice.entity.TweetEntity;

interface IndexedCandidateRows {

	Stream<TweetEntity> findCandidates(Collection<Integer> keys, int minimum);

}
