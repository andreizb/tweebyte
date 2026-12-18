/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.model;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Set;
import java.util.UUID;

import com.fasterxml.jackson.annotation.JsonFormat;
import com.fasterxml.jackson.annotation.JsonFormat.Shape;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonInclude.Include;
import com.fasterxml.jackson.annotation.JsonProperty;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@NoArgsConstructor
@AllArgsConstructor
@JsonIgnoreProperties(ignoreUnknown = true)
@JsonInclude(Include.NON_EMPTY)
@Builder
public class TweetDto {

	@JsonProperty("id")
	private UUID id;

	@JsonProperty("user_id")
	private UUID userId;

	@JsonProperty("content")
	private String content;

	@JsonProperty("created_at")
	@JsonFormat(shape = Shape.STRING)
	private LocalDateTime createdAt;

	@JsonProperty("media_ids")
	private UUID[] mediaIds;

	@JsonProperty("mentions")
	private Set<MentionDto> mentions;

	@JsonProperty("hashtags")
	private Set<HashtagDto> hashtags;

	@JsonProperty("likes_count")
	private Long likesCount;

	@JsonProperty("replies_count")
	private Long repliesCount;

	@JsonProperty("retweets_count")
	private Long retweetsCount;

	@JsonProperty("top_reply")
	private ReplyDto topReply;

	@JsonProperty("replies")
	private List<ReplyDto> replies;

	@JsonProperty("user")
	private UserDto user;

	@JsonProperty("revision")
	private Long revision;

	public TweetDto(UUID id, UUID userId, String content, LocalDateTime createdAt, UUID[] mediaIds,
			Set<MentionDto> mentions, Set<HashtagDto> hashtags, Long likesCount, Long repliesCount,
			Long retweetsCount, ReplyDto topReply, List<ReplyDto> replies, UserDto user) {
		this(id, userId, content, createdAt, mediaIds, mentions, hashtags, likesCount, repliesCount,
				retweetsCount, topReply, replies, user, null);
	}

}
