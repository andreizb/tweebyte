/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.TypedQuery;
import org.hibernate.Session;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Repository;

import ro.tweebyte.userservice.entity.UserEntity;

@Repository
@Primary
@ConditionalOnProperty(name = "tweebyte.persistence.api", havingValue = "hibernate-session")
public class HibernateUserStore extends OrmUserStore {

	private final EntityManager em;

	public HibernateUserStore(EntityManager em) {
		this.em = em;
	}

	private Session session() {
		return this.em.unwrap(Session.class);
	}

	@Override
	<T> TypedQuery<T> select(String query, Class<T> type) {
		return session().createQuery(query, type);
	}

	@Override
	UserEntity find(UUID id) {
		return session().find(UserEntity.class, id);
	}

	@Override
	void persist(UserEntity user) {
		session().persist(user);
	}

	@Override
	<S extends UserEntity> S merge(S user) {
		return session().merge(user);
	}

	@Override
	void remove(UserEntity user) {
		session().remove(user);
	}

}
