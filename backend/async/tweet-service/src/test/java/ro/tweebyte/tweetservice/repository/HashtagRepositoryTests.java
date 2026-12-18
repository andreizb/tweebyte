/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.data.jpa.test.autoconfigure.DataJpaTest;
import org.springframework.boot.jpa.test.autoconfigure.TestEntityManager;
import org.springframework.test.context.junit.jupiter.SpringExtension;

import ro.tweebyte.tweetservice.entity.HashtagEntity;
import ro.tweebyte.tweetservice.entity.TweetEntity;
import ro.tweebyte.tweetservice.model.HashtagProjection;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.tuple;

@ExtendWith(SpringExtension.class)
@DataJpaTest
class HashtagRepositoryTests {

	@Autowired
	private TestEntityManager entityManager;

	@Autowired
	private HashtagRepository hashtagRepository;

	@Test
	void findByText() {
		String text = "example";
		HashtagEntity hashtagEntity = new HashtagEntity();
		hashtagEntity.setText(text);

		this.entityManager.persist(hashtagEntity);
		this.entityManager.flush();

		Optional<HashtagEntity> foundHashtag = this.hashtagRepository.findByText(text);

		assertThat(foundHashtag).isPresent();
		assertThat(foundHashtag.get().getText()).isEqualTo(text);
	}

	@Test
	void findPopularHashtagsReturnsMappedIdsInCountOrder() {
		HashtagEntity hashtag1 = new HashtagEntity();
		hashtag1.setText("hashtag1");
		this.entityManager.persist(hashtag1);

		HashtagEntity hashtag2 = new HashtagEntity();
		hashtag2.setText("hashtag2");
		this.entityManager.persist(hashtag2);

		persistTweet(Set.of(hashtag1, hashtag2));
		persistTweet(Set.of(hashtag1));

		List<HashtagProjection> popularHashtags = this.hashtagRepository.findPopularHashtags();

		assertThat(popularHashtags)
			.extracting(HashtagProjection::getId, HashtagProjection::getText, HashtagProjection::getCount)
			.containsExactly(tuple(hashtag1.getId(), "hashtag1", 2L), tuple(hashtag2.getId(), "hashtag2", 1L));
	}

	private void persistTweet(Set<HashtagEntity> hashtags) {
		TweetEntity tweet = new TweetEntity();
		tweet.setId(UUID.randomUUID());
		tweet.setHashtags(hashtags);
		tweet.setContent("Tagged tweet");
		tweet.setCreatedAt(LocalDateTime.of(2026, 1, 1, 12, 0));
		tweet.setUserId(UUID.randomUUID());
		this.entityManager.persist(tweet);
	}

}
