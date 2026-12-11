/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.tweetservice.repository;

import java.util.UUID;

import io.r2dbc.spi.Row;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import ro.tweebyte.storage.JsonMediaIds;
import ro.tweebyte.storage.RelationalValues;

@Component
@ConditionalOnProperty(name = "tweebyte.database.json-media", havingValue = "true")
public class JsonTweetColumns extends TweetColumns {
	private final boolean binary;

	public JsonTweetColumns(@Value("${tweebyte.database.binary-uuid:false}") boolean binary) {
		this.binary = binary;
	}

	@Override
	public Object bindId(UUID id) {
		return this.binary ? RelationalValues.BytesFromUuid.INSTANCE.convert(id) : id;
	}

	@Override
	public UUID id(Row row, String name) {
		if (!this.binary) {
			return super.id(row, name);
		}
		byte[] bytes = row.get(name, byte[].class);
		return bytes == null ? null : RelationalValues.UuidFromBytes.INSTANCE.convert(bytes);
	}

	@Override
	public UUID[] media(Row row, String name) {
		String text = row.get(name, String.class);
		return text == null ? null : JsonMediaIds.Reader.INSTANCE.convert(text);
	}
}
