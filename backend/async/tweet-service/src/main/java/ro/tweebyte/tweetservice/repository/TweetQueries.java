/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

/**
 * The application uses the same queries and result ordering at each native ORM entry point.
 *
 * @author Tweebyte contributors
 */
final class TweetQueries {

	static final String OWNED = "select t from TweetEntity t where t.id = :id and t.userId = :userId";

	static final String SIMILARITY = "SELECT * FROM tweets WHERE :searchTerm <% content ORDER BY word_similarity(:searchTerm, content) DESC, created_at DESC, id DESC LIMIT :limit OFFSET :offset";

	static final String BY_HASHTAG = "select t from TweetEntity t join t.hashtags h where h.text = :hashtag "
			+ "order by t.createdAt desc, t.id desc limit :limit offset :offset";

	static final String MEDIA_REFERENCES = "SELECT media_id FROM tweet_media_references";

	static final String HASHTAGS = "SELECT h.* FROM hashtags h " + "INNER JOIN tweet_hashtag th ON h.id = th.hashtag_id "
			+ "WHERE th.tweet_id = :tweetId " + "ORDER BY h.text, h.id";

	static final String PAGE_HASHTAGS = "SELECT new ro.tweebyte.tweetservice.model.TweetHashtag(t.id, h.id, h.text) "
			+ "FROM TweetEntity t JOIN t.hashtags h WHERE t.id IN :tweetIds ORDER BY t.id, h.text, h.id";

	static final String PAGE_RELATIONS = """
			with relations as (
			    select t.id as tweetId, 'H' as kind, h.id as relationId, nullif(h.id, h.id) as userId, h.text as text
			    from TweetEntity t join t.hashtags h where t.id in :tweetIds
			    union all
			    select m.tweetEntity.id as tweetId, 'M' as kind, m.id as relationId, m.userId as userId, m.text as text
			    from MentionEntity m where m.tweetEntity.id in :tweetIds
			)
			select r.tweetId, r.kind, r.relationId, r.userId, r.text from relations r
			order by r.tweetId, r.kind, r.text, r.relationId
			""";

	static final String POPULAR = "select h.id as id, h.text as text, count(t.id) as count from TweetEntity t join t.hashtags h "
			+ "group by h.id, h.text order by count(t.id) desc, h.id";

	static final String MENTIONS = "SELECT m FROM MentionEntity m WHERE m.tweetEntity.id = :tweetId ORDER BY m.text, m.id";

	static final String PAGE_MENTIONS = "SELECT new ro.tweebyte.tweetservice.model.TweetMention(m.tweetEntity.id, m.id, m.userId, m.text) "
			+ "FROM MentionEntity m WHERE m.tweetEntity.id IN :tweetIds ORDER BY m.tweetEntity.id, m.text, m.id";

	private TweetQueries() {
	}

}
