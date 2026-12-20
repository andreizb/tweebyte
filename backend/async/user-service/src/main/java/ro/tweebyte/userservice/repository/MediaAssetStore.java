/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import ro.tweebyte.userservice.entity.MediaAssetEntity;

/**
 * Media operations used by uploads, lookups, profile changes and stale-asset cleanup.
 *
 * @author Tweebyte contributors
 */
public interface MediaAssetStore {

	<S extends MediaAssetEntity> S save(S asset);

	Optional<MediaAssetEntity> findById(UUID id);

	boolean existsById(UUID id);

	Optional<MediaAssetEntity> findByChecksum(long checksum);

	List<UUID> findStaleIds(LocalDateTime cutoff);

	List<UUID> findReferencedSourceMediaIds();

	void deleteAllByIdInBatch(Iterable<UUID> ids);

}
