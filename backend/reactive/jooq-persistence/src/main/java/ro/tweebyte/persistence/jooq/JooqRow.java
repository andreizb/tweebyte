/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import java.util.Arrays;
import java.util.List;

import io.r2dbc.spi.ColumnMetadata;
import io.r2dbc.spi.Row;
import io.r2dbc.spi.RowMetadata;
import org.jooq.Field;
import org.jooq.JSON;
import org.jooq.JSONB;
import org.jooq.Record;

record JooqRow(Record record) implements Row, RowMetadata {

	@Override
	public <T> T get(int index, Class<T> type) {
		if (storesJson(this.record.field(index)) && (type == Object.class || type == String.class)) {
			return type.cast(jsonText(this.record.get(index)));
		}
		return this.record.get(index, type);
	}

	@Override
	public <T> T get(String name, Class<T> type) {
		if (storesJson(this.record.field(name)) && (type == Object.class || type == String.class)) {
			return type.cast(jsonText(this.record.get(name)));
		}
		return this.record.get(name, type);
	}

	private static boolean storesJson(Field<?> field) {
		return field != null && (field.getType() == JSON.class || field.getType() == JSONB.class);
	}

	private static String jsonText(Object value) {
		if (value instanceof JSON json) {
			return json.data();
		}
		return value == null ? null : ((JSONB) value).data();
	}

	@Override
	public RowMetadata getMetadata() {
		return this;
	}

	@Override
	public ColumnMetadata getColumnMetadata(int index) {
		return new Column(this.record.field(index));
	}

	@Override
	public ColumnMetadata getColumnMetadata(String name) {
		Field<?> field = this.record.field(name);
		if (field == null) {
			throw new IllegalArgumentException("Unknown result column: " + name);
		}
		return new Column(field);
	}

	@Override
	public List<? extends ColumnMetadata> getColumnMetadatas() {
		return Arrays.stream(this.record.fields()).map(Column::new).toList();
	}

	private record Column(Field<?> field) implements ColumnMetadata {

		@Override
		public String getName() {
			return this.field.getName();
		}

		@Override
		public Class<?> getJavaType() {
			return storesJson(this.field) ? String.class : this.field.getType();
		}

		@Override
		public io.r2dbc.spi.Type getType() {
			return new io.r2dbc.spi.Type() {
				@Override
				public Class<?> getJavaType() {
					return Column.this.getJavaType();
				}

				@Override
				public String getName() {
					return Column.this.field.getDataType().getTypeName();
				}
			};
		}

	}

}
