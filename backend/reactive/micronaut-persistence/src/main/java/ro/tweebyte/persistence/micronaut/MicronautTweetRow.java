/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import java.time.LocalDateTime;
import java.util.UUID;

import io.micronaut.data.annotation.Id;
import io.micronaut.data.annotation.MappedEntity;
import io.micronaut.data.annotation.MappedProperty;

/** Narrow mapping for real compile-time Micronaut Data tweet reads. */
@MappedEntity("tweets")
public record MicronautTweetRow(@Id UUID id,
		@MappedProperty("user_id") UUID userId,
		Long version,
		String content,
		@MappedProperty("created_at") LocalDateTime createdAt,
		@MappedProperty("media_ids") UUID[] mediaIds) {
}
