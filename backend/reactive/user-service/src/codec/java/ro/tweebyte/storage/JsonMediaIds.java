/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.storage;

import java.util.UUID;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.core.convert.converter.Converter;
import org.springframework.data.convert.ReadingConverter;
import org.springframework.data.convert.WritingConverter;

/** The JSON representation retains media position, duplicate identifiers and empty arrays. */
public final class JsonMediaIds {
	private static final ObjectMapper JSON = new ObjectMapper();

	private JsonMediaIds() {}

	@WritingConverter
	public enum Writer implements Converter<UUID[], String> {
		INSTANCE;

		@Override
		public String convert(UUID[] ids) {
			try {
				return JSON.writeValueAsString(ids);
			}
			catch (JsonProcessingException e) {
				throw new IllegalArgumentException("Cannot serialize media references", e);
			}
		}
	}

	@ReadingConverter
	public enum Reader implements Converter<String, UUID[]> {
		INSTANCE;

		@Override
		public UUID[] convert(String text) {
			try {
				return JSON.readValue(text, UUID[].class);
			}
			catch (JsonProcessingException e) {
				throw new IllegalArgumentException("Invalid stored media references", e);
			}
		}
	}
}
