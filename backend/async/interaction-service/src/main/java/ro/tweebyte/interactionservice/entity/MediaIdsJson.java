/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.entity;

import java.util.UUID;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.AttributeConverter;
import jakarta.persistence.Converter;
import org.jspecify.annotations.Nullable;

/**
 * JSON storage for ordered media references on engines without UUID arrays.
 *
 * @author Tweebyte contributors
 */
@Converter
public class MediaIdsJson implements AttributeConverter<UUID[], String> {

	private static final ObjectMapper JSON = new ObjectMapper();

	@Override
	public @Nullable String convertToDatabaseColumn(UUID @Nullable [] ids) {
		try {
			return (ids != null) ? JSON.writeValueAsString(ids) : null;
		}
		catch (JsonProcessingException ex) {
			throw new IllegalArgumentException("Cannot serialize media references", ex);
		}
	}

	@Override
	public UUID @Nullable [] convertToEntityAttribute(@Nullable String json) {
		try {
			return (json != null) ? JSON.readValue(json, UUID[].class) : null;
		}
		catch (JsonProcessingException ex) {
			throw new IllegalArgumentException("Invalid stored media references", ex);
		}
	}

}
