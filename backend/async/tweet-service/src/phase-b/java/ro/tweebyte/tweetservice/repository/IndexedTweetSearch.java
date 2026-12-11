/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.List;

import org.springframework.context.annotation.Conditional;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.search.IndexedSearchEngine;
import ro.tweebyte.search.WordSimilarity;
import ro.tweebyte.tweetservice.entity.TweetEntity;

@Primary
@Service
@Conditional(IndexedSearchEngine.class)
public class IndexedTweetSearch implements TweetSearch {

	private final IndexedCandidateRows candidates;
	private final EntityManagerTweetAccess database;

	public IndexedTweetSearch(IndexedCandidateRows candidates, EntityManagerTweetAccess database) {
		this.candidates = candidates;
		this.database = database;
	}

	@Override
	@Transactional(readOnly = true)
	public List<TweetEntity> findBySimilarity(String searchTerm, int limit, long offset) {
		var query = new WordSimilarity(searchTerm);
		if (!query.canMatch()) {
			return List.of();
		}
		var page = query.new Page<TweetEntity>(limit, offset);
		try (var rows = this.candidates.findCandidates(query.candidateKeys(), query.minimum())) {
			rows.forEach(row -> {
				page.accept(row, row.getContent());
				this.database.detach(row);
			});
		}
		return page.results();
	}
}
