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
	void bindsUuidCollectionsForUnnestAndInfersUnaliasedCountLabel() {
		NativeSql.BoundSql bound = NativeSql.bind(
			"SELECT t.id AS tweet_id FROM unnest(CAST($1 AS uuid[])) AS t(id)",
			List.of(new Parameter(List.of(java.util.UUID.randomUUID()), List.class)));
		assertEquals("SELECT t.id AS tweet_id FROM unnest(CAST(?1 AS uuid[])) AS t(id)", bound.sql());
		assertTrue(bound.parameters().getFirst().value() instanceof java.util.UUID[]);
		assertEquals(List.of("count"), NativeSql.columns("SELECT COUNT(\"follows\".\"id\") FROM \"follows\""));
	}

	@Test
	void doesNotTreatCteReturningRowsAsTheOuterMutationResult() {
		String statement = "WITH del AS (DELETE FROM mentions WHERE id=$1 RETURNING id) " +
			"INSERT INTO mentions(id,user_id,text,tweet_id) VALUES ($1,$2,$3,$4)";
		org.junit.jupiter.api.Assertions.assertFalse(NativeSql.returnsRows(statement));
	}

	@Test
	void mapsKnownWildcardProjectionColumnsAndExplicitAliases() {
		assertEquals(List.of("id", "user_id", "version", "content", "created_at", "media_ids"),
			NativeSql.columns("SELECT * FROM tweets WHERE user_id = $1"));
		assertEquals(List.of("total"), NativeSql.columns("SELECT count(*) AS total FROM likes"));
		assertEquals(List.of("user_name", "displayName"), NativeSql.columns(
			"SELECT \"users\".\"user_name\", \"users\".\"user_name\" AS \"displayName\" FROM \"users\""));
		assertEquals(List.of("id", "user_name", "email", "biography", "password", "is_private", "birth_date", "created_at", "profile_picture_id"),
			NativeSql.columns("SELECT \"users\".* FROM \"users\" WHERE \"users\".\"id\" = $1 LIMIT 2"));
		assertEquals(List.of("id", "user_name", "email", "biography", "password", "is_private", "birth_date", "created_at", "profile_picture_id"),
			NativeSql.columns("SELECT \"u\".* FROM \"users\" AS \"u\" WHERE \"u\".\"id\" = $1 LIMIT 2"));
	}
}
