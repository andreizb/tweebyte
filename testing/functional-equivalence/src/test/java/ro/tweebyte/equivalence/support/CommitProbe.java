/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.equivalence.support;

import java.nio.ByteBuffer;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

/** Independent SQL observation of committed gateway writes. */
public final class CommitProbe {

	private CommitProbe() {
	}

	private static String engine() {
		return FixtureReset.enabled() ? FixtureReset.setting("TWEEBYTE_FE_ENGINE") : "postgresql";
	}

	private static Connection connection(String engine, String role, int localPort) throws SQLException {
		if (FixtureReset.enabled()) {
			return FixtureReset.connection(engine, role);
		}
		return DriverManager.getConnection("jdbc:postgresql://localhost:" + localPort + "/" + role + "_service_db",
				System.getProperty("fe.pg.user", "postgres"), System.getProperty("fe.pg.password", "postgres"));
	}

	public static void assertBiography(String username, String expected) throws SQLException {
		String engine = engine();
		String stored = (engine.equals("oracle") && expected.isEmpty()) ? null : expected;
		try (var db = connection(engine, "user", 54321);
				var statement = db.prepareStatement("SELECT biography FROM users WHERE user_name=?")) {
			statement.setString(1, username);
			try (var row = statement.executeQuery()) {
				requireRow(row, "committed user profile");
				assertThat(row.getString(1)).as("stored biography").isEqualTo(stored);
				requireEnd(row, "one row for the profile");
			}
		}
	}

	public static void assertMedia(UUID id, byte[] bytes) throws SQLException {
		String engine = engine();
		try (var db = connection(engine, "user", 54321);
				var statement = db.prepareStatement("SELECT size_bytes, data FROM media_assets WHERE id=?")) {
			bindId(statement, engine, id);
			try (var row = statement.executeQuery()) {
				requireRow(row, "committed upload behind the returned media id");
				assertThat(row.getLong(1)).isEqualTo(bytes.length);
				assertThat(row.getBytes(2)).containsExactly(bytes);
				requireEnd(row, "one committed upload for the returned media id");
			}
		}
	}

	public static void assertRevision(UUID id, long revision, String content, String tag) throws SQLException {
		String engine = engine();
		String sql = """
				SELECT t.version, t.content, h.text FROM tweets t
				JOIN tweet_hashtag th ON th.tweet_id=t.id JOIN hashtags h ON h.id=th.hashtag_id
				WHERE t.id=?
				""";
		try (var db = connection(engine, "tweet", 54322); var statement = db.prepareStatement(sql)) {
			bindId(statement, engine, id);
			try (var row = statement.executeQuery()) {
				requireRow(row, "committed tweet and winning hashtag");
				assertThat(row.getLong(1)).isEqualTo(revision);
				assertThat(row.getString(2)).isEqualTo(content);
				assertThat(row.getString(3)).isEqualTo(tag);
				requireEnd(row, "no stale hashtag from the losing transaction");
			}
		}
	}

	private static void requireRow(ResultSet rows, String expectation) throws SQLException {
		if (!rows.next()) {
			throw new AssertionError("Missing row: " + expectation);
		}
	}

	private static void requireEnd(ResultSet rows, String expectation) throws SQLException {
		if (rows.next()) {
			throw new AssertionError("Unexpected additional row: " + expectation);
		}
	}

	private static void bindId(PreparedStatement statement, String engine, UUID id) throws SQLException {
		switch (engine) {
			case "postgresql" -> statement.setObject(1, id);
			case "sqlserver" -> statement.setString(1, id.toString());
			case "mysql", "mariadb", "oracle" -> statement.setBytes(1,
					ByteBuffer.allocate(16).putLong(id.getMostSignificantBits()).putLong(id.getLeastSignificantBits()).array());
			default -> throw new IllegalArgumentException("Unknown engine " + engine);
		}
	}

}
