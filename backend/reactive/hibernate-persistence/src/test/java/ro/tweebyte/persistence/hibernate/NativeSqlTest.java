package ro.tweebyte.persistence.hibernate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;

class NativeSqlTest {
	private static NativeSql.BoundSql bindPostgres(String sql, List<Parameter> parameters) {
		return NativeSql.bind(sql, parameters, true);
	}

	@Test
	void forwardsATypedNullWithoutPostgresTypeSyntaxToOtherEngines() {
		var parameter = new Parameter(null, UUID.class);
		var bound = NativeSql.bind("insert into t (id) values ($1)", List.of(parameter), false);
		assertEquals("insert into t (id) values (?1)", bound.sql());
		assertEquals(List.of(parameter), bound.parameters());
		assertTrue(NativeSql.returnsRows("insert into t (id) OUTPUT INSERTED.[id] values ($1)"));
		org.junit.jupiter.api.Assertions.assertFalse(NativeSql.returnsRows("update t set output=$1"));
	}

	@Test
	void rewritesPostgresNumberedMarkersAndRetainsOriginalBindingOrder() {
		var first = new Parameter("one", String.class);
		var second = new Parameter(7, Integer.class);
		NativeSql.BoundSql bound = bindPostgres("select $2, $1, $2", List.of(first, second));

		assertEquals("select ?2, ?1, ?2", bound.sql());
		assertEquals(List.of(first, second), bound.parameters());
	}

	@Test
	void rejectsAnUnboundMarker() {
		assertThrows(IllegalArgumentException.class,
			() -> bindPostgres("select $2", List.of(new Parameter("one", String.class))));
	}

	@Test
	void givesTypedNullsAnExplicitPostgresCast() {
		NativeSql.BoundSql bound = bindPostgres("UPDATE users SET biography=$1 WHERE id=$2",
			List.of(new Parameter(null, String.class), new Parameter(java.util.UUID.randomUUID(), java.util.UUID.class)));
		assertEquals("UPDATE users SET biography=cast(?1 as varchar) WHERE id=?2", bound.sql());
	}

	@Test
	void castsSupportedTypedNullsToTheirPostgresTypes() {
		List<Object[]> cases = List.of(
			new Object[] { String.class, "varchar" },
			new Object[] { Character.class, "varchar" },
			new Object[] { char.class, "varchar" },
			new Object[] { UUID.class, "uuid" },
			new Object[] { Boolean.class, "boolean" },
			new Object[] { boolean.class, "boolean" },
			new Object[] { Byte.class, "int2" },
			new Object[] { byte.class, "int2" },
			new Object[] { Short.class, "int2" },
			new Object[] { short.class, "int2" },
			new Object[] { Integer.class, "int4" },
			new Object[] { int.class, "int4" },
			new Object[] { Long.class, "int8" },
			new Object[] { long.class, "int8" },
			new Object[] { Float.class, "float4" },
			new Object[] { float.class, "float4" },
			new Object[] { Double.class, "float8" },
			new Object[] { double.class, "float8" },
			new Object[] { BigDecimal.class, "numeric" },
			new Object[] { LocalDate.class, "date" },
			new Object[] { java.sql.Date.class, "date" },
			new Object[] { LocalDateTime.class, "timestamp" },
			new Object[] { java.sql.Timestamp.class, "timestamp" },
			new Object[] { OffsetDateTime.class, "timestamptz" },
			new Object[] { Instant.class, "timestamptz" },
			new Object[] { byte[].class, "bytea" },
			new Object[] { UUID[].class, "uuid[]" }
		);

		for (Object[] testCase : cases) {
			Class<?> type = (Class<?>) testCase[0];
			String postgresType = (String) testCase[1];
			assertEquals("SELECT cast(?1 as " + postgresType + ")",
				bindPostgres("SELECT $1", List.of(new Parameter(null, type))).sql(), type.getTypeName());
		}
	}

	@Test
	void identifiesReturningQueriesAsMaterializedRows() {
		assertTrue(NativeSql.returnsRows("insert into likes(id) values ($1) returning id"));
	}

	@Test
	void bindsUuidCollectionsForUnnest() {
		NativeSql.BoundSql bound = bindPostgres(
			"SELECT t.id AS tweet_id FROM unnest($1) AS t(id)",
			List.of(new Parameter(List.of(UUID.randomUUID(), UUID.randomUUID()), List.class)));
		assertEquals("SELECT t.id AS tweet_id FROM unnest(cast(?1 as uuid[])) AS t(id)", bound.sql());
		assertTrue(bound.parameters().getFirst().value() instanceof UUID[]);
		assertEquals(2, ((UUID[]) bound.parameters().getFirst().value()).length);
	}

	@Test
	void preservesExplicitUnnestCastAndConvertsTypedCollection() {
		UUID id = UUID.randomUUID();
		NativeSql.BoundSql bound = bindPostgres(
			"SELECT t.id FROM unnest(CAST($1 AS uuid[])) AS t(id)",
			List.of(new Parameter(List.of(id), List.class)));
		assertEquals("SELECT t.id FROM unnest(CAST(?1 AS uuid[])) AS t(id)", bound.sql());
		assertEquals(UUID[].class, bound.parameters().getFirst().type());
		assertEquals(List.of(id), List.of((UUID[]) bound.parameters().getFirst().value()));
	}

	@Test
	void rejectsUnsupportedNullTypesAndNonArrayUnnestValues() {
		assertThrows(IllegalArgumentException.class,
			() -> bindPostgres("SELECT $1", List.of(new Parameter(null, Object.class))));
		assertThrows(IllegalArgumentException.class,
			() -> bindPostgres("SELECT * FROM unnest($1) AS item(id)",
				List.of(new Parameter("not-an-array", String.class))));
		assertThrows(IllegalArgumentException.class,
			() -> bindPostgres("SELECT * FROM unnest($1) AS item(value)",
				List.of(new Parameter(List.of(new Object()), List.class))));
	}

	@Test
	void doesNotTreatCteReturningRowsAsTheOuterMutationResult() {
		String statement = "WITH del AS (DELETE FROM mentions WHERE id=$1 RETURNING id) " +
			"INSERT INTO mentions(id,user_id,text,tweet_id) VALUES ($1,$2,$3,$4)";
		org.junit.jupiter.api.Assertions.assertFalse(NativeSql.returnsRows(statement));
	}

	@Test
	void ignoresNestedQuotedAndCommentedReturningWords() {
		assertTrue(NativeSql.returnsRows("UPDATE tweets SET text='RETURNING' WHERE id=$1 RETURNING id"));
		assertTrue(NativeSql.returnsRows("UPDATE tweets SET text=\"returning\" WHERE id=$1 RETURNING id"));
		assertTrue(NativeSql.returnsRows("UPDATE tweets SET text=(SELECT 'RETURNING') WHERE id=$1 RETURNING id"));
		assertTrue(NativeSql.returnsRows("UPDATE tweets SET text=$1 /* RETURNING */ WHERE id=$2 RETURNING id"));
		org.junit.jupiter.api.Assertions.assertFalse(NativeSql.returnsRows(
			"UPDATE tweets SET text='escaped '' RETURNING' WHERE id=$1"));
		org.junit.jupiter.api.Assertions.assertFalse(NativeSql.returnsRows(
			"UPDATE tweets SET text=$1 -- RETURNING\nWHERE id=$2"));
		org.junit.jupiter.api.Assertions.assertFalse(NativeSql.returnsRows(
			"WITH changed AS (UPDATE tweets SET text=$1 RETURNING id) " +
				"INSERT INTO tweet_audit(tweet_id) SELECT id FROM changed"));
	}

}
