/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.util.List;
import java.util.UUID;

import jakarta.persistence.EntityManager;
import jakarta.persistence.TypedQuery;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Repository;

import ro.tweebyte.userservice.entity.MediaAssetEntity;

@Repository
@Primary
@ConditionalOnProperty(name = "tweebyte.persistence.api", havingValue = "entity-manager")
public class EntityManagerMediaAssetStore extends OrmMediaAssetStore {

	private final EntityManager em;

	public EntityManagerMediaAssetStore(EntityManager em) {
		this.em = em;
	}

	@Override
	<T> TypedQuery<T> select(String hql, Class<T> type) {
		return this.em.createQuery(hql, type);
	}

	@Override
	MediaAssetEntity find(UUID id) {
		return this.em.find(MediaAssetEntity.class, id);
	}

	@Override
	void persist(MediaAssetEntity asset) {
		this.em.persist(asset);
	}

	@Override
	<S extends MediaAssetEntity> S merge(S asset) {
		return this.em.merge(asset);
	}

	@Override
	void deleteIds(List<UUID> ids) {
		this.em.createQuery(DELETE_BY_IDS).setParameter("ids", ids).executeUpdate();
	}

}
