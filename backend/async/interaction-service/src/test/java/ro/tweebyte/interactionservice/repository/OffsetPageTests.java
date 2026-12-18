/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.UUID;

import org.junit.jupiter.api.Test;

import ro.tweebyte.interactionservice.entity.LikeEntity.LikeableType;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;

class OffsetPageTests {

	@Test
	void preservesPartialPageOffsetInBothDirections() {
		var page = new OffsetPage(7, 5);
		assertThat(page.getPageSize()).isEqualTo(5);
		assertThat(page.getPageNumber()).isOne();
		assertThat(page.getOffset()).isEqualTo(7);
		assertThat(page.getSort().isUnsorted()).isTrue();
		assertThat(page.next().getOffset()).isEqualTo(12);
		assertThat(page.previousOrFirst().getOffset()).isEqualTo(2);
		assertThat(page.previousOrFirst().previousOrFirst()).isEqualTo(page.first());
		assertThat(page.first().hasPrevious()).isFalse();
		assertThat(page.hasPrevious()).isTrue();
		assertThat(page.withPage(3).getOffset()).isEqualTo(15);
	}

	@Test
	void rejectsInvalidRanges() {
		assertThatIllegalArgumentException().isThrownBy(() -> new OffsetPage(-1, 5));
		assertThatIllegalArgumentException().isThrownBy(() -> new OffsetPage(0, 0));
		assertThatIllegalArgumentException().isThrownBy(() -> new OffsetPage(0, -1));
	}

	@Test
	void forwardsExactOffsetsToEveryInteractionQuery() {
		var id = UUID.randomUUID();
		var likes = mock(LikeRepository.class, CALLS_REAL_METHODS);
		var replies = mock(ReplyRepository.class, CALLS_REAL_METHODS);
		var retweets = mock(RetweetRepository.class, CALLS_REAL_METHODS);
		var page = new OffsetPage(7, 5);
		likes.findByUserIdAndLikeableType(id, LikeableType.TWEET, 5, 7);
		likes.findByLikeableIdAndLikeableType(id, LikeableType.REPLY, 5, 7);
		replies.findByTweetIdOrderByCreatedAtDescIdDesc(id, 5, 7);
		retweets.findByOriginalTweetId(id, 5, 7);
		retweets.findByRetweeterId(id, 5, 7);
		verify(likes).findByUserIdAndLikeableType(id, LikeableType.TWEET, page);
		verify(likes).findByLikeableIdAndLikeableType(id, LikeableType.REPLY, page);
		verify(replies).findByTweetIdOrderByCreatedAtDescIdDesc(id, page);
		verify(retweets).findByOriginalTweetId(id, page);
		verify(retweets).findByRetweeterId(id, page);
	}

	@Test
	void zeroLimitSkipsDatabaseQueries() {
		var id = UUID.randomUUID();
		var likes = mock(LikeRepository.class, CALLS_REAL_METHODS);
		var replies = mock(ReplyRepository.class, CALLS_REAL_METHODS);
		var retweets = mock(RetweetRepository.class, CALLS_REAL_METHODS);
		assertThat(likes.findByUserIdAndLikeableType(id, LikeableType.TWEET, 0, 7)).isEmpty();
		assertThat(likes.findByLikeableIdAndLikeableType(id, LikeableType.REPLY, 0, 7)).isEmpty();
		assertThat(replies.findByTweetIdOrderByCreatedAtDescIdDesc(id, 0, 7)).isEmpty();
		assertThat(retweets.findByOriginalTweetId(id, 0, 7)).isEmpty();
		assertThat(retweets.findByRetweeterId(id, 0, 7)).isEmpty();
		verify(likes).findByUserIdAndLikeableType(id, LikeableType.TWEET, 0, 7);
		verify(likes).findByLikeableIdAndLikeableType(id, LikeableType.REPLY, 0, 7);
		verify(replies).findByTweetIdOrderByCreatedAtDescIdDesc(id, 0, 7);
		verify(retweets).findByOriginalTweetId(id, 0, 7);
		verify(retweets).findByRetweeterId(id, 0, 7);
		verifyNoMoreInteractions(likes, replies, retweets);
	}

}
