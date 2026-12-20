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
			+ "order by t.createdAt desc, t.id desc";

	static final String MEDIA_REFERENCES = "SELECT media_id FROM tweet_media_references";

	static final String HASHTAGS = "SELECT h.* FROM hashtags h " + "INNER JOIN tweet_hashtag th ON h.id = th.hashtag_id "
			+ "WHERE th.tweet_id = :tweetId " + "ORDER BY h.text, h.id";

	static final String PAGE_HASHTAGS = "SELECT new ro.tweebyte.tweetservice.model.TweetHashtag(t.id, h.id, h.text) "
			+ "FROM TweetEntity t JOIN t.hashtags h WHERE t.id IN :tweetIds ORDER BY t.id, h.text, h.id";

	static final String PAGE_RELATIONS = """
			select pageRows.postKey, pageRows.relationKind, pageRows.itemKey, pageRows.memberKey, pageRows.itemText
			from (
			    select t.id as postKey, 'H' as relationKind, h.id as itemKey, nullif(h.id, h.id) as memberKey, h.text as itemText
			    from TweetEntity t join t.hashtags h where t.id in :tweetIds
			    union all
			    select m.tweetEntity.id as postKey, 'M' as relationKind, m.id as itemKey, m.userId as memberKey, m.text as itemText
			    from MentionEntity m where m.tweetEntity.id in :tweetIds
			) pageRows
			order by pageRows.postKey, pageRows.relationKind, pageRows.itemText, pageRows.itemKey
			""";

	static final String POPULAR = "select new ro.tweebyte.tweetservice.model.HashtagDto(h.id, h.text, count(t.id)) from TweetEntity t join t.hashtags h "
			+ "group by h.id, h.text order by count(t.id) desc, h.id";

	static final String MENTIONS = "SELECT m FROM MentionEntity m WHERE m.tweetEntity.id = :tweetId ORDER BY m.text, m.id";

	static final String PAGE_MENTIONS = "SELECT new ro.tweebyte.tweetservice.model.TweetMention(m.tweetEntity.id, m.id, m.userId, m.text) "
			+ "FROM MentionEntity m WHERE m.tweetEntity.id IN :tweetIds ORDER BY m.tweetEntity.id, m.text, m.id";

	private TweetQueries() {
	}

}
