/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.storage;

import java.nio.ByteBuffer;
import java.util.List;
import java.util.UUID;

import io.r2dbc.spi.Row;
import org.springframework.core.convert.converter.Converter;
import org.springframework.data.convert.ReadingConverter;
import org.springframework.data.convert.WritingConverter;

/** Network-order UUIDs for the service-owned RAW(16) and BINARY(16) columns. */
public final class RelationalValues {
	private RelationalValues() {}

	public static List<Object> binaryConverters() {
		return List.of(BytesFromUuid.INSTANCE, UuidFromBytes.INSTANCE, UuidFromBuffer.INSTANCE);
	}

	/** Scalar projections can expose a JSON-derived text identifier or a physical binary key. */
	@ReadingConverter
	public enum UuidFromRow implements Converter<Row, UUID> {
		INSTANCE;

		@Override
		public UUID convert(Row row) {
			return switch (row.get(0)) {
				case null -> null;
				case UUID id -> id;
				case String text -> UUID.fromString(text);
				case byte[] bytes -> UuidFromBytes.INSTANCE.convert(bytes);
				case ByteBuffer buffer -> UuidFromBuffer.INSTANCE.convert(buffer);
				default -> row.get(0, UUID.class);
			};
		}
	}

	@WritingConverter
	public enum BytesFromUuid implements Converter<UUID, byte[]> {
		INSTANCE;

		@Override
		public byte[] convert(UUID id) {
			return ByteBuffer.allocate(16).putLong(id.getMostSignificantBits()).putLong(id.getLeastSignificantBits()).array();
		}
	}

	@ReadingConverter
	public enum UuidFromBytes implements Converter<byte[], UUID> {
		INSTANCE;

		@Override
		public UUID convert(byte[] bytes) {
			return UuidFromBuffer.INSTANCE.convert(ByteBuffer.wrap(bytes));
		}
	}

	@ReadingConverter
	public enum UuidFromBuffer implements Converter<ByteBuffer, UUID> {
		INSTANCE;

		@Override
		public UUID convert(ByteBuffer source) {
			var bytes = source.asReadOnlyBuffer();
			if (bytes.remaining() != 16) {
				throw new IllegalArgumentException("Expected a 16-byte UUID");
			}
			return new UUID(bytes.getLong(), bytes.getLong());
		}
	}
}
