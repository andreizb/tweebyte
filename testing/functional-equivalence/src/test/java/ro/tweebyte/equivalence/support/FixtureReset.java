/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.equivalence.support;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

/** Clears only the three service stores identified by an installed synthetic fixture. */
final class FixtureReset {

	private static final List<String> ROLES = List.of("user", "tweet", "interaction");

	private static final Set<String> ENGINES = Set.of("postgresql", "oracle", "sqlserver", "mysql", "mariadb");

	private static final Map<String, Connection> RESET_CONNECTIONS = new LinkedHashMap<>();

	private FixtureReset() {
	}

	static String setting(String key) {
		String value = System.getenv(key);
		if (value == null || value.isBlank()) {
			throw new IllegalStateException("Missing functional target setting " + key);
		}
		return value;
	}

	static boolean enabled() {
		return System.getenv("TWEEBYTE_FE_FIXTURE") != null || System.getenv("TWEEBYTE_FE_ENGINE") != null;
	}

	static synchronized void clear() {
		String engine = setting("TWEEBYTE_FE_ENGINE");
		Path root = Path.of(setting("TWEEBYTE_FE_FIXTURE"));
		try {
			JsonNode manifest = new ObjectMapper().readTree(root.resolve("manifest.json").toFile());
			if (!ENGINES.contains(engine) || !engine.equals(manifest.path("engine").asText())) {
				throw new IllegalStateException("The fixture manifest and target engine differ");
			}
			int format = manifest.path("format").asInt(-1);
			if (format != 1 && (format != 2 || !manifest.path("logical_seed_sha256").asText().matches("[a-f0-9]{64}"))) {
				throw new IllegalStateException("Unsupported fixture format or invalid logical seed digest");
			}
			String fixture = UUID.fromString(manifest.path("fixture_id").asText()).toString();
			// Check every marker and script again before writing through any connection.
			List<Store> stores = new ArrayList<>();
			for (String role : ROLES) {
				stores.add(checkedStore(root, manifest, engine, fixture, role));
			}
			for (Store store : stores) {
				store.apply();
			}
			for (Store store : stores) {
				store.connection().commit();
			}
		}
		catch (IOException | SQLException | NoSuchAlgorithmException | RuntimeException ex) {
			try {
				closeConnections();
			}
			catch (SQLException cleanup) {
				ex.addSuppressed(cleanup);
			}
			throw new IllegalStateException("Unable to reset the installed functional fixture", ex);
		}
	}

	private static Store checkedStore(Path root, JsonNode manifest, String engine, String fixture, String role)
			throws IOException, SQLException, NoSuchAlgorithmException {
		String relative = role + "/reset.sql";
		byte[] bytes = Files.readAllBytes(root.resolve(relative));
		String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
		if (!digest.equals(manifest.path("sha256").path(relative).asText())) {
			throw new IllegalStateException("Changed fixture reset for " + role);
		}
		Connection db = RESET_CONNECTIONS.get(role);
		if (db == null) {
			db = connection(engine, role);
			RESET_CONNECTIONS.put(role, db);
			db.setAutoCommit(false);
		}
		try (PreparedStatement marker = db.prepareStatement(
				"SELECT COUNT(*) FROM tweebyte_fixture WHERE slot=1 AND fixture_id=? AND service_role=?")) {
			marker.setString(1, fixture);
			marker.setString(2, role);
			try (ResultSet result = marker.executeQuery()) {
				if (!result.next() || result.getInt(1) != 1) {
					throw new IllegalStateException("Wrong or absent functional fixture for " + role);
				}
			}
		}
		return new Store(db, new String(bytes, StandardCharsets.UTF_8).lines().toList());
	}

	static Connection connection(String engine, String role) throws SQLException {
		String prefix = "TWEEBYTE_FE_" + role.toUpperCase(Locale.ROOT);
		String url = setting(prefix + "_JDBC_URL");
		if (!url.startsWith("jdbc:" + engine + ":")) {
			throw new IllegalStateException("Mismatched JDBC engine for " + role);
		}
		return DriverManager.getConnection(url, setting(prefix + "_USER"), setting(prefix + "_PASSWORD"));
	}

	static synchronized void closeConnections() throws SQLException {
		SQLException failure = null;
		for (Connection connection : RESET_CONNECTIONS.values()) {
			try (connection) {
				if (!connection.getAutoCommit()) {
					connection.rollback();
				}
			}
			catch (SQLException ex) {
				if (failure == null) {
					failure = ex;
				}
				else {
					failure.addSuppressed(ex);
				}
			}
		}
		RESET_CONNECTIONS.clear();
		if (failure != null) {
			throw failure;
		}
	}

	private record Store(Connection connection, List<String> statements) {

		void apply() throws SQLException {
			try (Statement statement = this.connection.createStatement()) {
				for (String sql : this.statements) {
					if (!sql.endsWith(";")) {
						throw new IllegalStateException("Invalid generated fixture reset statement");
					}
					statement.executeUpdate(sql.substring(0, sql.length() - 1));
				}
			}
		}

	}

}
