package ro.tweebyte.persistence.hibernate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;

import org.junit.jupiter.api.Test;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;

class NativeSqlTest {
	@Test
	void rewritesPostgresNumberedMarkersAndRetainsOriginalBindingOrder() {
		var first = new Parameter("one", String.class);
		var second = new Parameter(7, Integer.class);
		NativeSql.BoundSql bound = NativeSql.bind("select $2, $1, $2", List.of(first, second));

		assertEquals("select ?2, ?1, ?2", bound.sql());
		assertEquals(List.of(first, second), bound.parameters());
	}

	@Test
	void rejectsAnUnboundMarker() {
		assertThrows(IllegalArgumentException.class,
			() -> NativeSql.bind("select $2", List.of(new Parameter("one", String.class))));
	}

	@Test
	void givesTypedNullsAnExplicitPostgresCast() {
		NativeSql.BoundSql bound = NativeSql.bind("UPDATE users SET biography=$1 WHERE id=$2",
			List.of(new Parameter(null, String.class), new Parameter(java.util.UUID.randomUUID(), java.util.UUID.class)));
		assertEquals("UPDATE users SET biography=cast(?1 as varchar) WHERE id=?2", bound.sql());
	}

	@Test
	void identifiesReturningQueriesAsMaterializedRows() {
		assertTrue(NativeSql.returnsRows("insert into likes(id) values ($1) returning id"));
	}

	@Test
	void bindsUuidCollectionsForUnnest() {
		NativeSql.BoundSql bound = NativeSql.bind(
			"SELECT t.id AS tweet_id FROM unnest(CAST($1 AS uuid[])) AS t(id)",
			List.of(new Parameter(List.of(java.util.UUID.randomUUID()), List.class)));
		assertEquals("SELECT t.id AS tweet_id FROM unnest(CAST(?1 AS uuid[])) AS t(id)", bound.sql());
		assertTrue(bound.parameters().getFirst().value() instanceof java.util.UUID[]);
	}

	@Test
	void doesNotTreatCteReturningRowsAsTheOuterMutationResult() {
		String statement = "WITH del AS (DELETE FROM mentions WHERE id=$1 RETURNING id) " +
			"INSERT INTO mentions(id,user_id,text,tweet_id) VALUES ($1,$2,$3,$4)";
		org.junit.jupiter.api.Assertions.assertFalse(NativeSql.returnsRows(statement));
	}

}
