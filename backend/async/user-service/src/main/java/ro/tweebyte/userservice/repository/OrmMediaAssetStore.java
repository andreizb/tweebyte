/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import jakarta.persistence.TypedQuery;
import org.springframework.transaction.annotation.Transactional;

import ro.tweebyte.userservice.entity.MediaAssetEntity;

@Transactional(readOnly = true)
abstract class OrmMediaAssetStore implements MediaAssetStore {

	static final String DELETE_BY_IDS = "delete from MediaAssetEntity m where m.id in :ids";

	abstract <T> TypedQuery<T> select(String hql, Class<T> type);

	abstract MediaAssetEntity find(UUID id);

	abstract void persist(MediaAssetEntity asset);

	abstract <S extends MediaAssetEntity> S merge(S asset);

	abstract void deleteIds(List<UUID> ids);

	@Override
	@Transactional
	public <S extends MediaAssetEntity> S save(S asset) {
		if (asset.isNew()) {
			persist(asset);
			return asset;
		}
		return merge(asset);
	}

	@Override
	public Optional<MediaAssetEntity> findById(UUID id) {
		return Optional.ofNullable(find(id));
	}

	@Override
	public boolean existsById(UUID id) {
		return !select("select m.id from MediaAssetEntity m where m.id = :id", UUID.class)
			.setParameter("id", id).getResultList().isEmpty();
	}

	@Override
	public Optional<MediaAssetEntity> findByChecksum(long checksum) {
		return Optional.ofNullable(select("select m from MediaAssetEntity m where m.checksum = :checksum", MediaAssetEntity.class)
			.setParameter("checksum", checksum).getSingleResultOrNull());
	}

	@Override
	public List<UUID> findStaleIds(LocalDateTime cutoff) {
		return select("select m.id from MediaAssetEntity m where m.createdAt < :cutoff", UUID.class)
			.setParameter("cutoff", cutoff).getResultList();
	}

	@Override
	public List<UUID> findReferencedSourceMediaIds() {
		return select("select distinct m.sourceMediaId from MediaAssetEntity m where m.sourceMediaId is not null",
				UUID.class).getResultList();
	}

	@Override
	@Transactional
	public void deleteAllByIdInBatch(Iterable<UUID> ids) {
		List<UUID> keys = new ArrayList<>();
		ids.forEach(keys::add);
		if (!keys.isEmpty()) {
			deleteIds(keys);
		}
	}

}
