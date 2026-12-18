/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.Collection;
import java.util.List;
import java.util.UUID;

import org.springframework.data.r2dbc.repository.Query;
import org.springframework.data.repository.reactive.ReactiveCrudRepository;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import ro.tweebyte.interactionservice.entity.ReplyEntity;
import ro.tweebyte.interactionservice.model.TopReply;
import ro.tweebyte.interactionservice.model.TweetCount;
import ro.tweebyte.interactionservice.model.TweetInteractionRow;

@Repository
public interface ReplyRepository extends ReactiveCrudRepository<ReplyEntity, UUID> {

	@Query("""
			SELECT p.* FROM (SELECT r.*, ROW_NUMBER() OVER (ORDER BY r.created_at DESC, r.id DESC) AS page_row
			FROM replies r WHERE r.tweet_id=:tweetId) p
			WHERE p.page_row > :offset AND p.page_row <= CAST(:offset AS DECIMAL(20,0)) + :limit ORDER BY p.page_row
			""")
	Flux<ReplyEntity> findByTweetIdOrderByCreatedAtDescIdDesc(UUID tweetId, int limit, int offset);

	Mono<Long> countByTweetId(UUID tweetId);

	@Query("SELECT tweet_id, COUNT(*) AS total FROM replies WHERE tweet_id IN (:tweetIds) GROUP BY tweet_id")
	Flux<TweetCount> countByTweetIdIn(Collection<UUID> tweetIds);

	default Flux<TopReply> findTopReplyByLikesForTweetId(UUID tweetId) {
		return findTopRepliesByLikesForTweetIds(List.of(tweetId));
	}

	// Batched top-reply-per-tweet: rank replies within each tweet by likes (then
	// recency) via a window function and keep rank 1, so one query returns every
	// page tweet's top reply instead of a per-tweet round trip.
	@Query("SELECT ranked.tweet_id, ranked.id, ranked.user_id, ranked.content, ranked.created_at, ranked.like_count FROM ("
			+ "SELECT r.tweet_id, r.id, r.user_id, r.content, r.created_at, COUNT(l.id) AS like_count, "
			+ "ROW_NUMBER() OVER (PARTITION BY r.tweet_id ORDER BY COUNT(l.id) DESC, r.created_at DESC, r.id) AS rn "
			+ "FROM replies r " + "LEFT JOIN likes l ON r.id = l.likeable_id AND l.likeable_type = 'REPLY' "
			+ "WHERE r.tweet_id IN (:tweetIds) "
			+ "GROUP BY r.tweet_id, r.id, r.user_id, r.content, r.created_at) ranked " + "WHERE ranked.rn = 1")
	Flux<TopReply> findTopRepliesByLikesForTweetIds(Collection<UUID> tweetIds);

	// Rank only replies on the requested page. The service supplies zero counts for absent tweets.
	@Query("""
			WITH page_tweets AS (
			    SELECT likeable_id AS tweet_id FROM likes WHERE likeable_type='TWEET' AND likeable_id IN (:tweetIds)
			    UNION SELECT tweet_id FROM replies WHERE tweet_id IN (:tweetIds)
			    UNION SELECT original_tweet_id FROM retweets WHERE original_tweet_id IN (:tweetIds)
			), scores AS (
			    SELECT r.id AS reply_id, r.tweet_id, r.created_at, COUNT(k.id) AS reply_likes
			    FROM replies r LEFT JOIN likes k ON k.likeable_id=r.id AND k.likeable_type='REPLY'
			    WHERE r.tweet_id IN (:tweetIds) GROUP BY r.id, r.tweet_id, r.created_at
			), ranked AS (
			    SELECT s.reply_id, s.tweet_id, s.reply_likes,
			        ROW_NUMBER() OVER (PARTITION BY s.tweet_id ORDER BY s.reply_likes DESC, s.created_at DESC, s.reply_id) AS pos
			    FROM scores s
			)
			SELECT p.tweet_id,
			    (SELECT COUNT(*) FROM likes l WHERE l.likeable_id=p.tweet_id AND l.likeable_type='TWEET') AS like_count,
			    (SELECT COUNT(*) FROM replies r WHERE r.tweet_id=p.tweet_id) AS reply_count,
			    (SELECT COUNT(*) FROM retweets t WHERE t.original_tweet_id=p.tweet_id) AS retweet_count,
			    best.id AS top_reply_id, best.user_id AS top_reply_user_id, best.content AS top_reply_content,
			    best.created_at AS top_reply_created_at, sr.reply_likes AS top_reply_like_count
			FROM page_tweets p LEFT JOIN ranked sr ON sr.tweet_id=p.tweet_id AND sr.pos=1
			LEFT JOIN replies best ON best.id=sr.reply_id
			""")
	Flux<TweetInteractionRow> findInteractionsForTweets(Collection<UUID> tweetIds);

	@Query("SELECT media_id FROM reply_media_references")
	Flux<String> findReferencedMediaIdStrings();

	default Flux<UUID> findReferencedMediaIds() {
		return findReferencedMediaIdStrings().map(UUID::fromString);
	}

}
