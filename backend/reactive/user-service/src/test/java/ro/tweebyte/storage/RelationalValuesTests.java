/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.storage;

import java.nio.ByteBuffer;
import java.util.UUID;

import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.Row;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.support.DefaultListableBeanFactory;
import org.springframework.data.relational.RelationalManagedTypes;
import org.springframework.data.relational.core.mapping.NamingStrategy;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.mock;

class RelationalValuesTests {

	private static final UUID ID = UUID.fromString("00112233-4455-6677-8899-aabbccddeeff");

	@Test
	void binaryUuidRespectsByteOrderAndTheDriversBufferPosition() {
		byte[] bytes = RelationalValues.BytesFromUuid.INSTANCE.convert(ID);
		assertThat(java.util.HexFormat.of().formatHex(bytes)).isEqualTo("00112233445566778899aabbccddeeff");
		ByteBuffer source = ByteBuffer.allocate(17).put((byte) 0).put(bytes).flip().position(1);
		assertThat(RelationalValues.UuidFromBuffer.INSTANCE.convert(source)).isEqualTo(ID);
		assertThat(source.position()).isOne();
		assertThatIllegalArgumentException().isThrownBy(() -> RelationalValues.UuidFromBytes.INSTANCE.convert(new byte[15]));
	}

	@Test
	void scalarProjectionAcceptsPhysicalKeyTypesAndDelegatesUnrecognisedTypes() {
		Row row = mock(Row.class);
		byte[] bytes = RelationalValues.BytesFromUuid.INSTANCE.convert(ID);
		for (Object key : new Object[] { ID, ID.toString(), bytes, ByteBuffer.wrap(bytes) }) {
			given(row.get(0)).willReturn(key);
			assertThat(RelationalValues.UuidFromRow.INSTANCE.convert(row)).isEqualTo(ID);
		}
		given(row.get(0)).willReturn(null);
		assertThat(RelationalValues.UuidFromRow.INSTANCE.convert(row)).isNull();
		given(row.get(0)).willReturn(42);
		given(row.get(0, UUID.class)).willReturn(ID);
		assertThat(RelationalValues.UuidFromRow.INSTANCE.convert(row)).isEqualTo(ID);
	}

	@Test
	void mediaJsonPreservesOrderAndDuplicatesAndRejectsAnInvalidStoredValue() {
		UUID[] media = { ID, UUID.randomUUID(), ID };
		assertThat(JsonMediaIds.Reader.INSTANCE.convert(JsonMediaIds.Writer.INSTANCE.convert(media))).containsExactly(media);
		assertThat(JsonMediaIds.Reader.INSTANCE.convert("[]")).isEmpty();
		assertThatIllegalArgumentException().isThrownBy(() -> JsonMediaIds.Reader.INSTANCE.convert("invalid media"));
	}

	@Test
	void registersOnlyTheConversionsSelectedForTheEngine() {
		ConnectionFactory factory = mock(ConnectionFactory.class);
		given(factory.getMetadata()).willReturn(() -> "PostgreSQL");
		RelationalConfiguration config = new RelationalConfiguration();
		var nativeTypes = config.r2dbcCustomConversions(factory, false, false);
		assertThat(nativeTypes.hasCustomWriteTarget(UUID.class, byte[].class)).isFalse();
		var portable = config.r2dbcCustomConversions(factory, true, true);
		assertThat(portable.hasCustomWriteTarget(UUID.class, byte[].class)).isTrue();
		assertThat(portable.hasCustomWriteTarget(UUID[].class, String.class)).isTrue();
		var beans = new DefaultListableBeanFactory();
		var mapping = config.r2dbcMappingContext(beans.getBeanProvider(NamingStrategy.class), portable,
				RelationalManagedTypes.fromIterable(java.util.List.of()));
		assertThat(mapping.getPersistentEntities()).isEmpty();
	}

}
