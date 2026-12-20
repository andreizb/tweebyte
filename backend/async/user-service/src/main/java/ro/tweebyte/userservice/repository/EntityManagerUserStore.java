/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.TypedQuery;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Repository;

import ro.tweebyte.userservice.entity.UserEntity;

@Repository
@Primary
@ConditionalOnProperty(name = "tweebyte.persistence.api", havingValue = "entity-manager")
public class EntityManagerUserStore extends OrmUserStore {

	private final EntityManager em;

	public EntityManagerUserStore(EntityManager em) {
		this.em = em;
	}

	@Override
	<T> TypedQuery<T> select(String query, Class<T> type) {
		return this.em.createQuery(query, type);
	}

	@Override
	UserEntity find(UUID id) {
		return this.em.find(UserEntity.class, id);
	}

	@Override
	void persist(UserEntity user) {
		this.em.persist(user);
	}

	@Override
	<S extends UserEntity> S merge(S user) {
		return this.em.merge(user);
	}

	@Override
	void remove(UserEntity user) {
		this.em.remove(user);
	}

}
