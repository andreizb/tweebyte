/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.data.domain.Pageable;

import ro.tweebyte.tweetservice.entity.TweetEntity;

public interface TweetStore {

	<S extends TweetEntity> S save(S entity);

	void delete(TweetEntity tweet);

	Optional<TweetEntity> findById(UUID id);

	Optional<TweetEntity> findByIdAndUserId(UUID id, UUID userId);

	Optional<TweetEntity> findLockedByIdAndUserId(UUID id, UUID userId);

	List<TweetEntity> findByUserId(UUID userId, Pageable pageable);

	List<TweetEntity> findByUserIdOrderByCreatedAtDescIdDesc(UUID userId);

	List<TweetEntity> findByHashtag(String hashtag, int limit, int offset);

	List<TweetEntity> findByUserIdIn(List<UUID> userIds, Pageable pageable);

	List<UUID> findReferencedMediaIds();

}
