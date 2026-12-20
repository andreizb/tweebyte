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

import ro.tweebyte.interactionservice.entity.FollowEntity;

public interface FollowStore {

	<S extends FollowEntity> S save(S entity);

	void deleteAll(Iterable<? extends FollowEntity> entities);

	Optional<FollowEntity> findById(UUID id);

	List<UUID> findAllFollowedIds();

	Page<FollowEntity> findByStatus(FollowEntity.Status status, Pageable pageable);

	List<FollowEntity> findByFollowerIdAndStatus(UUID userId, FollowEntity.Status status);

	List<FollowEntity> findByFollowerIdInAndStatus(Collection<UUID> followerIds, FollowEntity.Status status);

	List<FollowEntity> findByFollowedIdAndStatusOrderByCreatedAtDesc(UUID followedId, FollowEntity.Status status);

	long countByFollowedIdAndStatus(UUID followedId, FollowEntity.Status status);

	long countByFollowerIdAndStatus(UUID followerId, FollowEntity.Status status);

	FollowCountsRow countFollowersAndFollowing(UUID userId, String status);

	Optional<FollowEntity> findByFollowerIdAndFollowedId(UUID followerId, UUID followedId);

	void deleteByFollowerIdAndFollowedId(UUID followerId, UUID followedId);

}
