/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.Map;
import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.Query;
import jakarta.persistence.TypedQuery;
import org.hibernate.LockMode;
import org.hibernate.Session;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Component;

/**
 * Resolve the Hibernate session bound to the calling transaction for each entry.
 *
 * @author Tweebyte contributors
 */
@Component
@Primary
@ConditionalOnProperty(name = "tweebyte.persistence.api", havingValue = "hibernate-session")
public class HibernateTweetAccess extends EntityManagerTweetAccess {

	public HibernateTweetAccess(EntityManager em) {
		super(em);
	}

	private Session session() {
		return this.em.unwrap(Session.class);
	}

	@Override
	public <T> TypedQuery<T> select(String hql, Class<T> type) {
		return session().createQuery(hql, type);
	}

	@Override
	public Query nativeQuery(String sql, Class<?> type) {
		return session().createNativeQuery(sql, type);
	}

	@Override
	public <T> T find(Class<T> type, UUID id) {
		return session().find(type, id);
	}

	@Override
	public <T> T findForUpdate(Class<T> type, UUID id) {
		return session().find(type, id, LockMode.PESSIMISTIC_WRITE);
	}

	@Override
	public <T> T reference(Class<T> type, UUID id) {
		return session().getReference(type, id);
	}

	@Override
	public Object identifier(Object row) {
		return session().getIdentifier(row);
	}

	@Override
	public void claimRevision(Object row) {
		session().lock(row, LockMode.PESSIMISTIC_FORCE_INCREMENT);
	}

	@Override
	public void persist(Object row) {
		session().persist(row);
	}

	@Override
	public <T> T merge(T row) {
		return session().merge(row);
	}

	@Override
	public void remove(Object row) {
		session().remove(row);
	}

	@Override
	public void detach(Object row) {
		session().detach(row);
	}

	@Override
	public void flush() {
		session().flush();
	}

	@Override
	public void refresh(Object row) {
		session().refresh(row);
	}

	@Override
	public int update(String hql, Map<String, ?> parameters) {
		var query = session().createMutationQuery(hql);
		parameters.forEach(query::setParameter);
		return query.executeUpdate();
	}

}
