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
import org.jooq.Record;

record JooqRow(Record record) implements Row, RowMetadata {

	@Override
	public <T> T get(int index, Class<T> type) {
		return this.record.get(index, type);
	}

	@Override
	public <T> T get(String name, Class<T> type) {
		return this.record.get(name, type);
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
			return this.field.getType();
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
