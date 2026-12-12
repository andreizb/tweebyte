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
import org.springframework.data.jpa.repository.query.QueryUtils;
import org.springframework.data.support.PageableExecutionUtils;
import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.interactionservice.entity.FollowEntity;

@DirectInteractionRepository
public class OrmFollowStore extends OrmInteractionStore<FollowEntity> implements FollowStore {

	OrmFollowStore(EntityManagerInteractionAccess database) {
		super(database, FollowEntity.class);
	}

	@Override
	public List<UUID> findAllFollowedIds() {
		return this.database.select(InteractionQueries.FOLLOWED_IDS, UUID.class).getResultList();
	}

	@Override
	public Page<FollowEntity> findByStatus(FollowEntity.Status status, Pageable pageable) {
		String predicate = "from FollowEntity f where f.status=:status";
		var query = this.database.select(QueryUtils.applySorting("select f " + predicate, pageable.getSort(), "f"), FollowEntity.class)
			.setParameter("status", status);
		if (pageable.isPaged()) {
			query.setFirstResult(Math.toIntExact(pageable.getOffset())).setMaxResults(pageable.getPageSize());
		}
		return PageableExecutionUtils.getPage(query.getResultList(), pageable,
				() -> this.database.select("select count(f) " + predicate, Long.class).setParameter("status", status).getSingleResult());
	}

	@Override
	public List<FollowEntity> findByFollowerIdAndStatus(UUID userId, FollowEntity.Status status) {
		return this.database.select("select f from FollowEntity f where f.followerId=:id and f.status=:status", FollowEntity.class)
			.setParameter("id", userId).setParameter("status", status).getResultList();
	}

	@Override
	public List<FollowEntity> findByFollowerIdInAndStatus(Collection<UUID> followerIds, FollowEntity.Status status) {
		return this.database.select("select f from FollowEntity f where f.followerId in :ids and f.status=:status", FollowEntity.class)
			.setParameter("ids", followerIds).setParameter("status", status).getResultList();
	}

	@Override
	public List<FollowEntity> findByFollowedIdAndStatusOrderByCreatedAtDesc(UUID followedId, FollowEntity.Status status) {
		return this.database.select("select f from FollowEntity f where f.followedId=:id and f.status=:status order by f.createdAt desc",
				FollowEntity.class).setParameter("id", followedId).setParameter("status", status).getResultList();
	}

	@Override
	public long countByFollowedIdAndStatus(UUID followedId, FollowEntity.Status status) {
		return this.database.select("select count(f) from FollowEntity f where f.followedId=:id and f.status=:status", Long.class)
			.setParameter("id", followedId).setParameter("status", status).getSingleResult();
	}

	@Override
	public long countByFollowerIdAndStatus(UUID followerId, FollowEntity.Status status) {
		return this.database.select("select count(f) from FollowEntity f where f.followerId=:id and f.status=:status", Long.class)
			.setParameter("id", followerId).setParameter("status", status).getSingleResult();
	}

	@Override
	public FollowCountsRow countFollowersAndFollowing(UUID userId, String status) {
		Object[] row = (Object[]) this.database.nativeQuery(InteractionQueries.FOLLOW_COUNTS, Object[].class)
			.setParameter("userId", userId).setParameter("status", status).getSingleResult();
		return new Counts(((Number) row[0]).longValue(), ((Number) row[1]).longValue());
	}

	@Override
	public Optional<FollowEntity> findByFollowerIdAndFollowedId(UUID followerId, UUID followedId) {
		return Optional.ofNullable(this.database.select("select f from FollowEntity f where f.followerId=:src and f.followedId=:dst",
				FollowEntity.class).setParameter("src", followerId).setParameter("dst", followedId).getSingleResultOrNull());
	}

	@Override
	@Transactional
	public void deleteByFollowerIdAndFollowedId(UUID followerId, UUID followedId) {
		findByFollowerIdAndFollowedId(followerId, followedId).ifPresent(this.database::remove);
	}

	private record Counts(Long followers, Long following) implements FollowCountsRow {
		@Override
		public Long getFollowers() {
			return this.followers;
		}

		@Override
		public Long getFollowing() {
			return this.following;
		}
	}

}
