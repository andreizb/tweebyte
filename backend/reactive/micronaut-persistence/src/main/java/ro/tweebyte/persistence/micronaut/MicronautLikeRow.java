/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import java.time.LocalDateTime;
import java.util.UUID;

import io.micronaut.data.annotation.Id;
import io.micronaut.data.annotation.MappedEntity;
import io.micronaut.data.annotation.MappedProperty;

/** Narrow mapping for a real compile-time Micronaut Data interaction lookup. */
@MappedEntity("likes")
public record MicronautLikeRow(@Id UUID id,
		@MappedProperty("user_id") UUID userId,
		@MappedProperty("likeable_id") UUID likeableId,
		@MappedProperty("likeable_type") String likeableType,
		@MappedProperty("created_at") LocalDateTime createdAt) {
}
