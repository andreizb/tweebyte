/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.List;
import java.util.UUID;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.PositiveOrZero;
import jakarta.validation.constraints.Size;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

/**
 * Wire representation shared by the reading-shelves UI and the tweet API.
 *
 * @author Tweebyte contributors
 */
public final class ReadingShelf {

	private ReadingShelf() {
	}

	static ResponseStatusException missing() {
		return new ResponseStatusException(HttpStatus.NOT_FOUND, "Shelf unavailable");
	}

	static ResponseStatusException conflict() {
		return new ResponseStatusException(HttpStatus.CONFLICT, "Shelf changed or bookmark conflicts");
	}

	static void bounds(int value, int min, int max) {
		if (value < min || value > max) {
			throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Outside the supported range");
		}
	}

	public record Shelf(UUID id, UUID ownerId, UUID parentId, String title, long revision) {
	}

	public record Card(UUID id, String content) {
	}

	public record Detail(Shelf shelf, List<Card> cards) {
	}

	public record NewShelf(@NotBlank @Size(max = 120) String title, UUID parentId) {
	}

	public record Rename(@NotBlank @Size(max = 120) String title, @NotNull @PositiveOrZero Long revision) {
	}

	public record Bookmarks(@NotEmpty @Size(max = 64) List<@NotNull UUID> tweetIds) {
	}

}
