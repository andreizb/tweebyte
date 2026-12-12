/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import org.springframework.context.annotation.Conditional;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Service;
import reactor.core.publisher.Flux;

import ro.tweebyte.search.IndexedSearchEngine;
import ro.tweebyte.search.WordSimilarity;
import ro.tweebyte.tweetservice.entity.TweetEntity;

@Primary
@Service
@Conditional(IndexedSearchEngine.class)
public class IndexedTweetSearch implements TweetSearch {

	private final IndexedTweetCandidates candidates;

	public IndexedTweetSearch(IndexedTweetCandidates candidates) {
		this.candidates = candidates;
	}

	@Override
	public Flux<TweetEntity> findBySimilarity(String searchTerm, int limit, long offset) {
		return Flux.defer(() -> {
			var query = new WordSimilarity(searchTerm);
			if (!query.canMatch()) {
				return Flux.empty();
			}
			return this.candidates.findCandidates(query.candidateKeys(), query.minimum())
					.collect(() -> query.new Page<TweetEntity>(limit, offset), (page, row) -> page.accept(row, row.getContent()))
					.flatMapIterable(WordSimilarity.Page::results);
		});
	}
}
