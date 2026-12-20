/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;

import ro.tweebyte.interactionservice.entity.ReplyEntity;
import ro.tweebyte.interactionservice.model.ReplyDto;
import ro.tweebyte.interactionservice.model.TopReply;
import ro.tweebyte.interactionservice.model.TweetCount;
import ro.tweebyte.interactionservice.model.TweetInteractionRow;

public interface ReplyStore {

	<S extends ReplyEntity> S save(S entity);

	void deleteAll(Iterable<? extends ReplyEntity> entities);

	Optional<ReplyEntity> findById(UUID id);

	List<ReplyEntity> findAll();

	void deleteById(UUID id);

	boolean existsById(UUID id);

	List<ReplyEntity> findByTweetIdOrderByCreatedAtDescIdDesc(UUID tweetId, int limit,
			int offset);

	long countByTweetId(UUID tweetId);

	Page<ReplyDto> findTopReplyByLikesForTweetId(UUID tweetId, Pageable pageable);

	List<TweetCount> countByTweetIdIn(Collection<UUID> tweetIds);

	List<TopReply> findRepliesByLikesForTweetIds(Collection<UUID> tweetIds);

	List<TweetInteractionRow> findInteractionsForTweets(Collection<UUID> tweetIds);

	List<UUID> findReferencedMediaIds();

}
