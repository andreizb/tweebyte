/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.entity;

import java.util.UUID;

import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class MediaIdsJsonTests {

	@Test
	void preservesSqlNullEmptyArraysAndOrderedReferences() {
		var converter = new MediaIdsJson();
		assertThat(converter.convertToDatabaseColumn(null)).isNull();
		assertThat(converter.convertToEntityAttribute(null)).isNull();
		assertThat(converter.convertToDatabaseColumn(new UUID[0])).isEqualTo("[]");
		assertThat(converter.convertToEntityAttribute("[]")).isEmpty();
		UUID[] ids = { new UUID(0, 3), new UUID(0, 1) };
		assertThat(converter.convertToEntityAttribute(converter.convertToDatabaseColumn(ids))).containsExactly(ids);
		assertThatThrownBy(() -> converter.convertToEntityAttribute("[invalid]")).isInstanceOf(IllegalArgumentException.class);
	}

}
