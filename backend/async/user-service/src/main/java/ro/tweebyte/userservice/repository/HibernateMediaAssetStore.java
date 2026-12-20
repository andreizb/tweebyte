/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.util.List;
import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.TypedQuery;
import org.hibernate.Session;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Repository;

import ro.tweebyte.userservice.entity.MediaAssetEntity;

@Repository
@Primary
@ConditionalOnProperty(name = "tweebyte.persistence.api", havingValue = "hibernate-session")
public class HibernateMediaAssetStore extends OrmMediaAssetStore {

	private final EntityManager em;

	public HibernateMediaAssetStore(EntityManager em) {
		this.em = em;
	}

	private Session session() {
		return this.em.unwrap(Session.class);
	}

	@Override
	<T> TypedQuery<T> select(String hql, Class<T> type) {
		return session().createQuery(hql, type);
	}

	@Override
	MediaAssetEntity find(UUID id) {
		return session().find(MediaAssetEntity.class, id);
	}

	@Override
	void persist(MediaAssetEntity asset) {
		session().persist(asset);
	}

	@Override
	<S extends MediaAssetEntity> S merge(S asset) {
		return session().merge(asset);
	}

	@Override
	void deleteIds(List<UUID> ids) {
		session().createMutationQuery(DELETE_BY_IDS).setParameter("ids", ids).executeUpdate();
	}

}
