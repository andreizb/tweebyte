/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

/**
 * The interaction projections and ordering are shared by all three blocking entry points.
 *
 * @author Tweebyte contributors
 */
final class InteractionQueries {

	static final String FOLLOWED_IDS = "SELECT DISTINCT f.followedId FROM FollowEntity f";

	static final String FOLLOW_COUNTS = "SELECT (SELECT count(*) FROM follows WHERE followed_id = :userId AND status = :status) AS followers, "
			+ "(SELECT count(*) FROM follows WHERE follower_id = :userId AND status = :status) AS following";

	static final String LIKES_FOR_USER = "SELECT l FROM LikeEntity l WHERE l.userId = :userId AND l.likeableType = :likeableType "
			+ "ORDER BY l.id LIMIT :limit OFFSET :offset";

	static final String LIKE_COUNTS = "SELECT new ro.tweebyte.interactionservice.model.TweetCount(l.likeableId, CAST(COUNT(l) AS long)) "
			+ "FROM LikeEntity l WHERE l.likeableId IN :tweetIds AND l.likeableType = :likeableType "
			+ "GROUP BY l.likeableId";

	static final String LIKES_FOR_TARGET = "SELECT l FROM LikeEntity l WHERE l.likeableId = :likeableId AND l.likeableType = :likeableType "
			+ "ORDER BY l.id LIMIT :limit OFFSET :offset";

	static final String REPLIES = "SELECT r FROM ReplyEntity r WHERE r.tweetId = :tweetId "
			+ "ORDER BY r.createdAt DESC, r.id DESC LIMIT :limit OFFSET :offset";

	static final String TOP_REPLY = "SELECT NEW ro.tweebyte.interactionservice.model.ReplyDto(r.id, r.userId, r.content, r.createdAt, CAST(COALESCE(COUNT(l), 0) AS long)) "
			+ "FROM ReplyEntity r LEFT JOIN LikeEntity l ON r.id = l.likeableId AND l.likeableType = 'REPLY' "
			+ "WHERE r.tweetId = :tweetId " + "GROUP BY r.id, r.userId, r.content, r.createdAt "
			+ "ORDER BY COUNT(l) DESC, r.createdAt DESC, r.id";

	static final String REPLY_COUNTS = "SELECT new ro.tweebyte.interactionservice.model.TweetCount(r.tweetId, CAST(COUNT(r) AS long)) "
			+ "FROM ReplyEntity r WHERE r.tweetId IN :tweetIds GROUP BY r.tweetId";

	static final String TOP_REPLIES = "SELECT new ro.tweebyte.interactionservice.model.TopReply("
			+ "r.tweetId, r.id, r.userId, r.content, r.createdAt, CAST(COALESCE(COUNT(l), 0) AS long)) "
			+ "FROM ReplyEntity r LEFT JOIN LikeEntity l ON r.id = l.likeableId AND l.likeableType = 'REPLY' "
			+ "WHERE r.tweetId IN :tweetIds " + "GROUP BY r.tweetId, r.id, r.userId, r.content, r.createdAt "
			+ "ORDER BY r.tweetId, COUNT(l) DESC, r.createdAt DESC, r.id";

	static final String INTERACTIONS = """
			with pageTweets as (
			    select l.likeableId as tweetId from LikeEntity l where l.likeableType = 'TWEET' and l.likeableId in :tweetIds
			    union select r.tweetId from ReplyEntity r where r.tweetId in :tweetIds
			    union select t.originalTweetId from RetweetEntity t where t.originalTweetId in :tweetIds
			), scores as (
			    select r.id as replyId, r.tweetId as tweetId, r.createdAt as createdAt, count(k.id) as likes
			    from ReplyEntity r left join LikeEntity k on k.likeableId = r.id and k.likeableType = 'REPLY'
			    where r.tweetId in :tweetIds group by r.id, r.tweetId, r.createdAt
			), ranked as (
			    select s.replyId as replyId, s.tweetId as tweetId, s.likes as likes,
			        row_number() over (partition by s.tweetId order by s.likes desc, s.createdAt desc, s.replyId) as pos
			    from scores s
			)
			select p.tweetId as tweetId,
			    (select count(l.id) from LikeEntity l where l.likeableId = p.tweetId and l.likeableType = 'TWEET') as likeCount,
			    (select count(r.id) from ReplyEntity r where r.tweetId = p.tweetId) as replyCount,
			    (select count(t.id) from RetweetEntity t where t.originalTweetId = p.tweetId) as retweetCount,
			    best.id as topReplyId, best.userId as topReplyUserId, best.content as topReplyContent,
			    best.createdAt as topReplyCreatedAt, rankedReply.likes as topReplyLikeCount
			from pageTweets p left join ranked rankedReply on rankedReply.tweetId = p.tweetId and rankedReply.pos = 1
			left join ReplyEntity best on best.id = rankedReply.replyId
			""";

	static final String REPLY_MEDIA = "SELECT media_id FROM reply_media_references";

	static final String RETWEETS_FOR_USER = "SELECT rt FROM RetweetEntity rt WHERE rt.retweeterId = :retweeterId "
			+ "ORDER BY rt.createdAt DESC, rt.id LIMIT :limit OFFSET :offset";

	static final String RETWEETS_FOR_TWEET = "SELECT rt FROM RetweetEntity rt WHERE rt.originalTweetId = :originalTweetId "
			+ "ORDER BY rt.createdAt DESC, rt.id LIMIT :limit OFFSET :offset";

	static final String RETWEET_COUNTS = "SELECT new ro.tweebyte.interactionservice.model.TweetCount(rt.originalTweetId, CAST(COUNT(rt) AS long)) "
			+ "FROM RetweetEntity rt WHERE rt.originalTweetId IN :tweetIds GROUP BY rt.originalTweetId";

	static final String RETWEET_MEDIA = "SELECT media_id FROM retweet_media_references";

	private InteractionQueries() {
	}

}
