/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

import java.time.LocalDateTime;
import java.util.UUID;

import org.junit.jupiter.api.Test;

class MicronautModelSemanticsTest {

	@Test
	void tweetRowUsesValueEqualityForPostgresArrayAndDefensiveCopies() {
		UUID firstMediaId = UUID.randomUUID();
		UUID secondMediaId = UUID.randomUUID();
		UUID[] source = { firstMediaId, secondMediaId };
		MicronautTweetRow row = tweetRow(source);
		source[0] = UUID.randomUUID();

		MicronautTweetRow equivalent = tweetRow(new UUID[] { firstMediaId, secondMediaId });
		assertEquals(equivalent, row);
		assertEquals(equivalent.hashCode(), row.hashCode());
		assertEquals(equivalent.toString(), row.toString());

		row.mediaIds()[0] = UUID.randomUUID();
		assertEquals(equivalent, row);
		assertNotEquals(tweetRow(new UUID[] { secondMediaId, firstMediaId }), row);
	}

	@Test
	void matchesOnlyTheGeneratedEntityLookup() {
		assertEquals("tweets", MicronautDataRepositories.generatedPrimaryKeyTable(
				"SELECT \"tweets\".* FROM \"tweets\" WHERE \"tweets\".\"id\" = $1 LIMIT 2"));
		assertNull(MicronautDataRepositories.generatedPrimaryKeyTable(
				"SELECT \"Tweets\".* FROM \"Tweets\" WHERE \"Tweets\".\"id\" = $1 LIMIT 2"));
		assertNull(MicronautDataRepositories.generatedPrimaryKeyTable(
				"SELECT \"tweets\".* FROM \"tweets\" WHERE \"tweets\".\"user_id\" = $1 LIMIT 2"));
	}

	private static MicronautTweetRow tweetRow(UUID[] mediaIds) {
		return new MicronautTweetRow(UUID.fromString("00000000-0000-0000-0000-000000000001"),
				UUID.fromString("00000000-0000-0000-0000-000000000002"), null, "content",
				LocalDateTime.parse("2026-11-28T12:00:00"), mediaIds);
	}
}
