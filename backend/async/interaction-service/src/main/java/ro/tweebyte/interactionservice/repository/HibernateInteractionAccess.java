/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.Query;
import jakarta.persistence.TypedQuery;
import org.hibernate.Session;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Component;

@Component
@Primary
@ConditionalOnProperty(name = "tweebyte.persistence.api", havingValue = "hibernate-session")
class HibernateInteractionAccess extends EntityManagerInteractionAccess {

	HibernateInteractionAccess(EntityManager em) {
		super(em);
	}

	private Session session() {
		return this.em.unwrap(Session.class);
	}

	@Override
	<T> TypedQuery<T> select(String hql, Class<T> type) {
		return session().createQuery(hql, type);
	}

	@Override
	Query nativeQuery(String sql, Class<?> type) {
		return session().createNativeQuery(sql, type);
	}

	@Override
	<T> T find(Class<T> type, UUID id) {
		return session().find(type, id);
	}

	@Override
	void persist(Object row) {
		session().persist(row);
	}

	@Override
	<T> T merge(T row) {
		return session().merge(row);
	}

	@Override
	void remove(Object row) {
		session().remove(row);
	}

}
