/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.UUID;

import io.micronaut.data.annotation.Id;
import io.micronaut.data.annotation.MappedEntity;
import io.micronaut.data.annotation.MappedProperty;
import org.jspecify.annotations.Nullable;

/** Narrow mapping for real compile-time Micronaut Data user reads. */
@MappedEntity("users")
public record MicronautUserRow(@Id UUID id,
		@MappedProperty("user_name") String userName,
		String email,
		String biography,
		String password,
		@MappedProperty("birth_date") LocalDate birthDate,
		@MappedProperty("created_at") LocalDateTime createdAt,
		@MappedProperty("is_private") Boolean isPrivate,
		@MappedProperty("profile_picture_id") @Nullable UUID profilePictureId) {
}
