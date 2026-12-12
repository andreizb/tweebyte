/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.interactionservice.entity.FollowEntity;
import ro.tweebyte.interactionservice.entity.InteractionEntity;

@Transactional(readOnly = true)
public abstract class OrmInteractionStore<T extends InteractionEntity> {

	protected final EntityManagerInteractionAccess database;
	private final Class<T> entityType;

	OrmInteractionStore(EntityManagerInteractionAccess database, Class<T> entityType) {
		this.database = database;
		this.entityType = entityType;
	}

	@Transactional
	public <S extends T> S save(S entity) {
		boolean isNew = (entity instanceof FollowEntity follow) ? follow.isNew() : entity.getId() == null;
		if (isNew) {
			this.database.persist(entity);
			return entity;
		}
		return this.database.merge(entity);
	}

	public Optional<T> findById(UUID id) {
		return Optional.ofNullable(this.database.find(this.entityType, id));
	}

	public boolean existsById(UUID id) {
		String hql = "select count(e) from " + this.entityType.getSimpleName() + " e where e.id=:id";
		return this.database.select(hql, Long.class).setParameter("id", id).getSingleResult() != 0;
	}

	public List<T> findAll() {
		return this.database.select("select e from " + this.entityType.getSimpleName() + " e", this.entityType).getResultList();
	}

	@Transactional
	public void deleteById(UUID id) {
		findById(id).ifPresent(this.database::remove);
	}

	@Transactional
	public void deleteAll(Iterable<? extends T> entities) {
		for (T entity : entities) {
			deleteById(entity.getId());
		}
	}

	protected List<UUID> mediaReferences(String sql) {
		List<?> rows = this.database.nativeQuery(sql, String.class).getResultList();
		return rows.stream().map(String.class::cast).map(UUID::fromString).toList();
	}

}
