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
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import ro.tweebyte.interactionservice.entity.ReplyEntity;
import ro.tweebyte.interactionservice.model.ReplyDto;
import ro.tweebyte.interactionservice.model.TopReply;
import ro.tweebyte.interactionservice.model.TweetCount;
import ro.tweebyte.interactionservice.model.TweetInteractionRow;

@Repository
public interface ReplyRepository extends JpaRepository<ReplyEntity, UUID>, ReplyStore {

	@Override
	<S extends ReplyEntity> S save(S entity);

	@Override
	void deleteAll(Iterable<? extends ReplyEntity> entities);

	@Override
	Optional<ReplyEntity> findById(UUID id);

	@Override
	List<ReplyEntity> findAll();

	@Override
	void deleteById(UUID id);

	@Override
	boolean existsById(UUID id);

	@Override
	default List<ReplyEntity> findByTweetIdOrderByCreatedAtDescIdDesc(UUID tweetId, int limit,
			int offset) {
		return (limit != 0) ? findByTweetIdOrderByCreatedAtDescIdDesc(tweetId, new OffsetPage(offset, limit)) : List.of();
	}

	@Query(InteractionQueries.REPLIES)
	List<ReplyEntity> findByTweetIdOrderByCreatedAtDescIdDesc(@Param("tweetId") UUID tweetId, Pageable page);

	long countByTweetId(UUID tweetId);

	@Query(InteractionQueries.TOP_REPLY)
	Page<ReplyDto> findTopReplyByLikesForTweetId(@Param("tweetId") UUID tweetId, Pageable pageable);

	// Batched count: one GROUP BY resolves the reply counts for a whole page of
	// tweets, replacing the per-tweet countByTweetId fan-out.
	@Query(InteractionQueries.REPLY_COUNTS)
	List<TweetCount> countByTweetIdIn(@Param("tweetIds") Collection<UUID> tweetIds);

	// Batched top-reply: one query resolves every reply (with its like count) for
	// a whole page of tweets, ordered so the top reply per tweet is the first row
	// in its tweet's group. The service picks the first row per tweetId — the
	// JPQL equivalent of the reactive stack's ROW_NUMBER() window pick, without a
	// window function (JPQL has none).
	@Query(InteractionQueries.TOP_REPLIES)
	List<TopReply> findRepliesByLikesForTweetIds(@Param("tweetIds") Collection<UUID> tweetIds);

	// Rank only replies on the requested page. The service supplies zero counts for absent tweets.
	@Query(InteractionQueries.INTERACTIONS)
	List<TweetInteractionRow> findInteractionsForTweets(@Param("tweetIds") Collection<UUID> tweetIds);

	@Query(value = InteractionQueries.REPLY_MEDIA,
			nativeQuery = true)
	List<UUID> findReferencedMediaIds();

}
