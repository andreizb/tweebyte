/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Map;
import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.LockModeType;
import jakarta.persistence.Query;
import jakarta.persistence.TypedQuery;
import org.springframework.stereotype.Component;

/**
 * Direct Jakarta operations used by tweet persistence, shelf transactions and indexed search.
 *
 * @author Tweebyte contributors
 */
@Component
public class EntityManagerTweetAccess {

	protected final EntityManager em;

	public EntityManagerTweetAccess(EntityManager em) {
		this.em = em;
	}

	public <T> TypedQuery<T> select(String hql, Class<T> type) {
		return this.em.createQuery(hql, type);
	}

	public Query nativeQuery(String sql, Class<?> type) {
		return this.em.createNativeQuery(sql, type);
	}

	public <T> T find(Class<T> type, UUID id) {
		return this.em.find(type, id);
	}

	public <T> T findForUpdate(Class<T> type, UUID id) {
		return this.em.find(type, id, LockModeType.PESSIMISTIC_WRITE);
	}

	public <T> T reference(Class<T> type, UUID id) {
		return this.em.getReference(type, id);
	}

	public Object identifier(Object row) {
		return this.em.getEntityManagerFactory().getPersistenceUnitUtil().getIdentifier(row);
	}

	public void claimRevision(Object row) {
		this.em.lock(row, LockModeType.PESSIMISTIC_FORCE_INCREMENT);
	}

	public void persist(Object row) {
		this.em.persist(row);
	}

	public <T> T merge(T row) {
		return this.em.merge(row);
	}

	public void remove(Object row) {
		this.em.remove(row);
	}

	public void detach(Object row) {
		this.em.detach(row);
	}

	public void flush() {
		this.em.flush();
	}

	public void refresh(Object row) {
		this.em.refresh(row);
	}

	public int update(String hql, Map<String, ?> parameters) {
		var query = this.em.createQuery(hql);
		parameters.forEach(query::setParameter);
		return query.executeUpdate();
	}

}
