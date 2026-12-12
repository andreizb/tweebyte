/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import jakarta.persistence.TypedQuery;
import org.springframework.data.domain.Pageable;
import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.userservice.entity.UserEntity;

/**
 * Shared user queries for the two imperative API entry points.
 *
 * @author Tweebyte contributors
 */
@Transactional(readOnly = true)
abstract class OrmUserStore implements UserStore {

	abstract <T> TypedQuery<T> select(String query, Class<T> type);

	abstract UserEntity find(UUID id);

	abstract void persist(UserEntity user);

	abstract <S extends UserEntity> S merge(S user);

	abstract void remove(UserEntity user);

	@Override
	@Transactional
	public <S extends UserEntity> S save(S user) {
		if (user.isNew()) {
			persist(user);
			return user;
		}
		return merge(user);
	}

	@Override
	@Transactional
	public void delete(UserEntity user) {
		deleteById(user.getId());
	}

	@Override
	@Transactional
	public void deleteById(UUID id) {
		UserEntity user = find(id);
		if (user != null) {
			remove(user);
		}
	}

	@Override
	public Optional<UserEntity> findById(UUID id) {
		return Optional.ofNullable(find(id));
	}

	@Override
	public List<UserEntity> findAllById(Iterable<UUID> ids) {
		List<UUID> keys = new ArrayList<>();
		ids.forEach(keys::add);
		if (keys.isEmpty()) {
			return List.of();
		}
		return select("select u from UserEntity u where u.id in :keys", UserEntity.class)
			.setParameter("keys", keys).getResultList();
	}

	private boolean exists(String field, String value, UUID except) {
		String predicate = "u." + field + "=:value";
		if (except != null) {
			predicate += " and u.id<>:except";
		}
		TypedQuery<UUID> query = select("select u.id from UserEntity u where " + predicate, UUID.class)
			.setParameter("value", value).setMaxResults(1);
		if (except != null) {
			query.setParameter("except", except);
		}
		return !query.getResultList().isEmpty();
	}

	@Override
	public boolean existsByEmail(String email) {
		return exists("email", email, null);
	}

	@Override
	public boolean existsByEmailAndIdNot(String email, UUID id) {
		return exists("email", email, id);
	}

	@Override
	public boolean existsByUserName(String userName) {
		return exists("userName", userName, null);
	}

	@Override
	public boolean existsByUserNameAndIdNot(String userName, UUID id) {
		return exists("userName", userName, id);
	}

	@Override
	public Optional<UserEntity> findByEmail(String email) {
		return select("select u from UserEntity u where u.email=:email", UserEntity.class)
			.setParameter("email", email).getResultList().stream().findFirst();
	}

	@Override
	public Optional<UserEntity> findByUserName(String userName) {
		return select("select u from UserEntity u where u.userName=:name", UserEntity.class)
			.setParameter("name", userName).getResultList().stream().findFirst();
	}

	@Override
	public List<UserEntity> searchUsers(String query, Pageable page) {
		var selection = select("select u from UserEntity u where lower(u.userName) like lower(:query) order by u.id", UserEntity.class)
			.setParameter("query", query);
		if (page.isPaged()) {
			selection.setFirstResult(Math.toIntExact(page.getOffset())).setMaxResults(page.getPageSize());
		}
		return selection.getResultList();
	}

	@Override
	public List<UUID> findReferencedProfilePictureIds() {
		return select("select distinct u.profilePictureId from UserEntity u where u.profilePictureId is not null",
				UUID.class).getResultList();
	}

}
