/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.BiFunction;

import io.r2dbc.spi.Row;
import io.r2dbc.spi.RowMetadata;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.mockito.ArgumentCaptor;
import org.mockito.ArgumentMatchers;
import org.springframework.data.r2dbc.core.R2dbcEntityTemplate;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.r2dbc.core.FetchSpec;
import org.springframework.r2dbc.core.RowsFetchSpec;
import org.springframework.transaction.ReactiveTransactionManager;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalStateException;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.BDDMockito.given;
import static org.mockito.BDDMockito.then;
import static org.mockito.Mockito.mock;

class PortableDatabaseTests {

	private static final UUID OWNER = UUID.randomUUID();

	private final DatabaseClient client = mock(DatabaseClient.class);

	private final DatabaseClient.GenericExecuteSpec spec = mock(DatabaseClient.GenericExecuteSpec.class);

	private PortableDatabase database(String engine) {
		R2dbcEntityTemplate template = mock(R2dbcEntityTemplate.class);
		given(template.getDatabaseClient()).willReturn(this.client);
		given(this.client.sql(anyString())).willReturn(this.spec);
		given(this.spec.bind(anyString(), any())).willReturn(this.spec);
		return new PortableDatabase(engine, template, mock(ReactiveTransactionManager.class));
	}

	@ParameterizedTest
	@CsvSource({ "postgresql,false,false", "sqlserver,false,true", "oracle,true,true", "mysql,true,false", "mariadb,true,false" })
	void usesTheEnginePaginationLockAndUuidBinding(String engine, boolean binary, boolean fetch) {
		var db = database(engine);
		assertThat(db.binaryKeys()).isEqualTo(binary);
		if (fetch) {
			assertThat(db.pageClause()).contains("OFFSET ? ROWS FETCH NEXT ? ROWS ONLY");
			assertThat(db.pageArgs(OWNER, 5, 2)).containsExactly(OWNER, 5, 2);
			assertThat(db.limitClause()).contains("OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY");
		}
		else {
			assertThat(db.pageClause()).contains("LIMIT ? OFFSET ?");
			assertThat(db.pageArgs(OWNER, 5, 2)).containsExactly(OWNER, 2, 5);
			assertThat(db.limitClause()).contains("LIMIT ?");
		}
		assertThat(db.lockedShelf("id").contains("WITH (UPDLOCK, ROWLOCK)")).isEqualTo("sqlserver".equals(engine));
		FetchSpec<Map<String, Object>> rows = mock();
		given(this.spec.fetch()).willReturn(rows);
		given(rows.rowsUpdated()).willReturn(Mono.just(1L));
		assertThat(db.update("UPDATE t SET title=? WHERE owner_id=?", "new", OWNER).block()).isOne();
		then(this.client).should().sql("UPDATE t SET title=:val0 WHERE owner_id=:val1");
		then(this.spec).should().bind("val0", "new");
		if (binary) {
			then(this.spec).should().bind("val1", PortableDatabase.bytes(OWNER));
		}
		else {
			then(this.spec).should().bind("val1", OWNER);
		}
	}

	@ParameterizedTest
	@CsvSource({ "postgresql,unnest", "oracle,FROM dual", "mysql,UNION ALL", "mariadb,UNION ALL", "sqlserver,UNION ALL" })
	void bulkInsertUsesTheEngineRowSource(String engine, String rowSource) {
		var db = database(engine);
		FetchSpec<Map<String, Object>> rows = mock();
		given(this.spec.fetch()).willReturn(rows);
		given(rows.rowsUpdated()).willReturn(Mono.just(2L));
		assertThat(db.insertCards(OWNER, 7, List.of(UUID.randomUUID(), UUID.randomUUID())).block()).isEqualTo(2L);
		var sql = ArgumentCaptor.forClass(String.class);
		then(this.client).should().sql(sql.capture());
		assertThat(sql.getValue()).contains(rowSource).contains("JOIN tweets");
	}

	@ParameterizedTest
	@CsvSource({ "oracle,true", "postgresql,false" })
	void mapsBinaryAndDriverNativeColumnsOnTheResultRow(String engine, boolean binary) {
		var db = database(engine);
		Row row = mock(Row.class);
		given(row.get(0, byte[].class)).willReturn(PortableDatabase.bytes(OWNER));
		given(row.get(0, UUID.class)).willReturn(OWNER);
		given(row.get(1, String.class)).willReturn("saved");
		RowsFetchSpec<String> result = mock();
		given(this.spec.map(ArgumentMatchers.<BiFunction<Row, RowMetadata, String>>any())).willAnswer(invocation -> {
			BiFunction<Row, RowMetadata, String> mapper = invocation.getArgument(0);
			String value = mapper.apply(row, null);
			given(result.all()).willReturn(Flux.just(value));
			return result;
		});
		assertThat(db.rows("SELECT id,title FROM reading_shelf",
				data -> data.get(0, UUID.class) + "/" + data.get(1, String.class)).collectList().block())
			.containsExactly(OWNER + "/saved");
		if (binary) {
			then(row).should().get(0, byte[].class);
		}
		else {
			then(row).should().get(0, UUID.class);
		}
	}

	@Test
	void nullBinaryIdsRemainNullAndIncorrectBindCountsFailBeforeDatabaseAccess() {
		assertThat(PortableDatabase.uuid(null)).isNull();
		var db = database("oracle");
		assertThatIllegalStateException().isThrownBy(() -> db.update("DELETE FROM reading_shelf WHERE id=?"))
			.withMessageContaining("bindings");
		then(this.client).shouldHaveNoInteractions();
	}

}
