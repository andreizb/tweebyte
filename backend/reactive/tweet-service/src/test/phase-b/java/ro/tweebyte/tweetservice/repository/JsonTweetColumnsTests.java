/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.tweetservice.repository;

import java.nio.ByteBuffer;
import java.util.UUID;

import io.r2dbc.spi.Row;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class JsonTweetColumnsTests {

	private static final UUID ID = UUID.fromString("5f8b3127-8e47-4c25-903d-e601fed72a49");

	@Test
	void bindsAndReadsNativeAndBinaryKeys() {
		byte[] bytes = ByteBuffer.allocate(16).putLong(ID.getMostSignificantBits()).putLong(ID.getLeastSignificantBits()).array();
		Row row = mock(Row.class);
		JsonTweetColumns nativeKeys = new JsonTweetColumns(false);
		when(row.get("id", UUID.class)).thenReturn(ID);
		assertThat(nativeKeys.bindId(ID)).isEqualTo(ID);
		assertThat(nativeKeys.id(row, "id")).isEqualTo(ID);
		JsonTweetColumns binaryKeys = new JsonTweetColumns(true);
		assertThat((byte[]) binaryKeys.bindId(ID)).containsExactly(bytes);
		assertThat(binaryKeys.id(row, "id")).isNull();
		when(row.get("id", byte[].class)).thenReturn(bytes);
		assertThat(binaryKeys.id(row, "id")).isEqualTo(ID);
	}

	@Test
	void preservesNullEmptyAndPopulatedStoredMedia() {
		Row row = mock(Row.class);
		JsonTweetColumns columns = new JsonTweetColumns(true);
		assertThat(columns.media(row, "media")).isNull();
		when(row.get("media", String.class)).thenReturn("[]", "[\"" + ID + "\"]");
		assertThat(columns.media(row, "media")).isEmpty();
		assertThat(columns.media(row, "media")).containsExactly(ID);
	}

}
