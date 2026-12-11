/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.time.LocalDateTime;
import java.util.Collection;
import java.util.List;
import java.util.UUID;

import lombok.AllArgsConstructor;
import lombok.Getter;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.support.PageableExecutionUtils;

import ro.tweebyte.interactionservice.entity.ReplyEntity;
import ro.tweebyte.interactionservice.model.ReplyDto;
import ro.tweebyte.interactionservice.model.TopReply;
import ro.tweebyte.interactionservice.model.TweetCount;
import ro.tweebyte.interactionservice.model.TweetInteractionRow;

@DirectInteractionRepository
public class OrmReplyStore extends OrmInteractionStore<ReplyEntity> implements ReplyStore {

	OrmReplyStore(EntityManagerInteractionAccess database) {
		super(database, ReplyEntity.class);
	}

	@Override
	public List<ReplyEntity> findByTweetIdOrderByCreatedAtDescIdDesc(UUID tweetId, int limit, int offset) {
		return this.database.select(InteractionQueries.REPLIES, ReplyEntity.class).setParameter("tweetId", tweetId)
			.setParameter("limit", limit).setParameter("offset", offset).getResultList();
	}

	@Override
	public long countByTweetId(UUID tweetId) {
		return this.database.select("select count(r) from ReplyEntity r where r.tweetId=:id", Long.class)
			.setParameter("id", tweetId).getSingleResult();
	}

	@Override
	public Page<ReplyDto> findTopReplyByLikesForTweetId(UUID tweetId, Pageable pageable) {
		var query = this.database.select(InteractionQueries.TOP_REPLY, ReplyDto.class).setParameter("tweetId", tweetId);
		if (pageable.isPaged()) {
			query.setFirstResult(Math.toIntExact(pageable.getOffset())).setMaxResults(pageable.getPageSize());
		}
		return PageableExecutionUtils.getPage(query.getResultList(), pageable, () -> countByTweetId(tweetId));
	}

	@Override
	public List<TweetCount> countByTweetIdIn(Collection<UUID> tweetIds) {
		return this.database.select(InteractionQueries.REPLY_COUNTS, TweetCount.class).setParameter("tweetIds", tweetIds).getResultList();
	}

	@Override
	public List<TopReply> findRepliesByLikesForTweetIds(Collection<UUID> tweetIds) {
		return this.database.select(InteractionQueries.TOP_REPLIES, TopReply.class).setParameter("tweetIds", tweetIds).getResultList();
	}

	@Override
	public List<TweetInteractionRow> findInteractionsForTweets(Collection<UUID> tweetIds) {
		return List.copyOf(this.database.select(InteractionQueries.INTERACTIONS, RankedInteraction.class)
			.setParameter("tweetIds", tweetIds).getResultList());
	}

	@Override
	public List<UUID> findReferencedMediaIds() {
		return mediaReferences(InteractionQueries.REPLY_MEDIA);
	}

	@Getter
	@AllArgsConstructor
	static final class RankedInteraction implements TweetInteractionRow {
		private final UUID tweetId;
		private final Long likeCount;
		private final Long replyCount;
		private final Long retweetCount;
		private final UUID topReplyId;
		private final UUID topReplyUserId;
		private final String topReplyContent;
		private final LocalDateTime topReplyCreatedAt;
		private final Long topReplyLikeCount;
	}

}
