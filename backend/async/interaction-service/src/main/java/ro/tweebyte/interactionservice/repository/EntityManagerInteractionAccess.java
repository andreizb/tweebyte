/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.Query;
import jakarta.persistence.TypedQuery;
import org.springframework.stereotype.Component;

@Component
class EntityManagerInteractionAccess {

	protected final EntityManager em;

	EntityManagerInteractionAccess(EntityManager em) {
		this.em = em;
	}

	<T> TypedQuery<T> select(String hql, Class<T> type) {
		return this.em.createQuery(hql, type);
	}

	Query nativeQuery(String sql, Class<?> type) {
		return this.em.createNativeQuery(sql, type);
	}

	<T> T find(Class<T> type, UUID id) {
		return this.em.find(type, id);
	}

	void persist(Object row) {
		this.em.persist(row);
	}

	<T> T merge(T row) {
		return this.em.merge(row);
	}

	void remove(Object row) {
		this.em.remove(row);
	}

}
