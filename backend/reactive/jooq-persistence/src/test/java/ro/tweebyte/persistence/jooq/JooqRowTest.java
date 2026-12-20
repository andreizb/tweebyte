/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.jooq;

import org.jooq.JSON;
import org.jooq.JSONB;
import org.jooq.SQLDialect;
import org.jooq.impl.DSL;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;

class JooqRowTest {

    @Test
    void exposesJsonAsTextWithoutChangingTypedValuesOrSqlNulls() {
        var json = DSL.field(DSL.name("payload"), JSON.class);
        var jsonb = DSL.field(DSL.name("binary_payload"), JSONB.class);
        var count = DSL.field(DSL.name("count"), Integer.class);
        var record = DSL.using(SQLDialect.POSTGRES).newRecord(json, jsonb, count)
                .values(JSON.valueOf("[1]"), JSONB.valueOf("[2]"), 7);
        var row = new JooqRow(record);

        assertThat(row.get(0, Object.class)).isEqualTo("[1]");
        assertThat(row.get(1, String.class)).isEqualTo("[2]");
        assertThat(row.get(0, JSON.class)).isEqualTo(JSON.valueOf("[1]"));
        assertThat(row.get("payload", String.class)).isEqualTo("[1]");
        assertThat(row.get("binary_payload", Object.class)).isEqualTo("[2]");
        assertThat(row.get("binary_payload", JSONB.class)).isEqualTo(JSONB.valueOf("[2]"));
        assertThat(row.get(2, Integer.class)).isEqualTo(7);
        assertThat(row.get("count", Integer.class)).isEqualTo(7);
        assertThat(row.getMetadata().getColumnMetadata("payload").getJavaType()).isEqualTo(String.class);
        assertThat(row.getColumnMetadata(1).getType().getJavaType()).isEqualTo(String.class);
        assertThat(row.getColumnMetadata(2).getJavaType()).isEqualTo(Integer.class);
        assertThat(row.getColumnMetadatas()).hasSize(3);
        assertThatIllegalArgumentException().isThrownBy(() -> row.getColumnMetadata("missing"));

        record.set(jsonb, null);
        assertThat(row.get("binary_payload", String.class)).isNull();
        assertThat(row.get(1, Object.class)).isNull();
    }
}
