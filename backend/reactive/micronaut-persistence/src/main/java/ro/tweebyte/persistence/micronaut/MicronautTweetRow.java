/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import java.time.LocalDateTime;
import java.util.Arrays;
import java.util.Objects;
import java.util.UUID;

import io.micronaut.data.annotation.Id;
import io.micronaut.data.annotation.MappedEntity;
import io.micronaut.data.annotation.MappedProperty;
import org.jspecify.annotations.Nullable;

/** Narrow mapping for real compile-time Micronaut Data tweet reads. */
@MappedEntity("tweets")
public record MicronautTweetRow(@Id UUID id,
		@MappedProperty("user_id") UUID userId,
		@Nullable Long version,
		String content,
		@MappedProperty("created_at") LocalDateTime createdAt,
		@MappedProperty("media_ids") UUID @Nullable [] mediaIds) {

	public MicronautTweetRow {
		mediaIds = mediaIds == null ? null : mediaIds.clone();
	}

	public UUID @Nullable [] mediaIds() {
		return this.mediaIds == null ? null : this.mediaIds.clone();
	}

	@Override
	public boolean equals(Object other) {
		if (this == other) {
			return true;
		}
		if (!(other instanceof MicronautTweetRow that)) {
			return false;
		}
		return Objects.equals(this.id, that.id) && Objects.equals(this.userId, that.userId)
				&& Objects.equals(this.version, that.version) && Objects.equals(this.content, that.content)
				&& Objects.equals(this.createdAt, that.createdAt) && Arrays.equals(this.mediaIds, that.mediaIds);
	}

	@Override
	public int hashCode() {
		int result = Objects.hash(this.id, this.userId, this.version, this.content, this.createdAt);
		return 31 * result + Arrays.hashCode(this.mediaIds);
	}

	@Override
	public String toString() {
		return "MicronautTweetRow[id=" + this.id + ", version=" + this.version
				+ ", mediaIds=" + Arrays.toString(this.mediaIds) + "]";
	}
}
