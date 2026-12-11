/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.hibernate.SessionFactory;
import org.hibernate.cfg.Configuration;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.data.jpa.repository.support.JpaRepositoryFactory;

import ro.tweebyte.userservice.entity.UserEntity;

import static org.assertj.core.api.Assertions.assertThat;

/** Observes the connection that executed the Spring Data application call. */
@EnabledIfEnvironmentVariable(named = "TWEEBYTE_ISOLATION_RESULT", matches = ".+")
class WorkloadIsolationDatabaseTests {

	private static final Map<String, Integer> LEVELS = Map.of("READ UNCOMMITTED", 1, "READ COMMITTED", 2,
			"REPEATABLE READ", 4, "SERIALIZABLE", 8, "READ COMMITTED RCSI", 2, "SNAPSHOT", 4096);

	private static final Map<String, String> SQL = Map.of(
			"postgresql", "select pg_backend_pid(), current_setting('transaction_isolation')",
			"mysql", "select connection_id(), @@session.transaction_isolation",
			"mariadb", "select connection_id(), @@session.tx_isolation",
			"oracle", "select sys_context('USERENV','SID') from dual",
			"sqlserver", "select @@spid,s.transaction_isolation_level,d.is_read_committed_snapshot_on,d.snapshot_isolation_state "
				+ "from sys.dm_exec_sessions s join sys.databases d on d.database_id=db_id() where s.session_id=@@spid");

	@Test
	void repositoryAndIsolationWitnessShareTheWorkloadConnection() throws Exception {
		String engine = System.getenv("TWEEBYTE_DB_ENGINE");
		String url = System.getenv("TWEEBYTE_USER_JDBC_URL");
		String user = System.getenv("TWEEBYTE_USER_DB_USER");
		String password = System.getenv("TWEEBYTE_USER_DB_PASSWORD");
		var config = new Configuration().addAnnotatedClass(UserEntity.class)
			.setProperty("hibernate.connection.url", url).setProperty("hibernate.connection.username", user)
			.setProperty("hibernate.connection.password", password).setProperty("hibernate.hbm2ddl.auto", "validate");
		if (List.of("oracle", "mysql", "mariadb").contains(engine)) {
			config.setProperty("hibernate.type.preferred_uuid_jdbc_type", "BINARY");
		}
		var receipts = new ArrayList<Map<String, Object>>();
		try (var factory = config.buildSessionFactory()) {
			for (String level : System.getenv("TWEEBYTE_ISOLATION_LEVELS").split(",")) {
				try (var db = DriverManager.getConnection(url, user, password);
						var session = factory.withOptions().connection(db).openSession()) {
					String name = "isolationwitness";
					UUID id = UUID.randomUUID();
					factory.inTransaction(other -> other.persist(UserEntity.builder().id(id).userName(name)
						.email(name + "@example.invalid").password("synthetic").isPrivate(false)
						.biography("before").birthDate(LocalDate.of(2000, 1, 1)).createdAt(LocalDateTime.of(2026, 1, 1, 0, 0)).isInsertable(true).build()));
					db.setTransactionIsolation(LEVELS.get(level));
					var tx = session.beginTransaction();
					try {
						var repository = new JpaRepositoryFactory(session).getRepository(UserRepository.class);
						var row = repository.findByUserName(name).orElseThrow();
						assertThat(row.getBiography()).isEqualTo("before");
						Map<String, Object> receipt = session.doReturningWork(connection -> {
							assertThat(connection).isSameAs(db);
							var data = new LinkedHashMap<String, Object>();
							data.put("requested", level);
							data.put("jdbc_level", connection.getTransactionIsolation());
							try (var statement = connection.createStatement(); var result = statement.executeQuery(SQL.get(engine))) {
								if (!result.next()) {
									throw new SQLException("Isolation query returned no row for " + engine);
								}
								data.put("session_id", result.getString(1));
								data.put("raw_isolation", "oracle".equals(engine) ? connection.getTransactionIsolation() : result.getString(2));
								data.put("isolation_source", "oracle".equals(engine) ? "jdbc" : "server");
								if ("sqlserver".equals(engine)) {
									data.put("is_read_committed_snapshot_on", result.getBoolean(3));
									data.put("snapshot_isolation_state", result.getInt(4));
								}
							}
							return data;
						});
						if ("oracle".equals(engine) || ("postgresql".equals(engine) && level.equals("READ UNCOMMITTED"))) {
							session.clear();
							if ("oracle".equals(engine)) {
								factory.inTransaction(other -> other.find(UserEntity.class, id).setBiography("after"));
								String after = repository.findById(id).orElseThrow().getBiography();
								assertThat(after).isEqualTo("SERIALIZABLE".equals(level) ? "before" : "after");
								receipt.put("after_peer_commit", after);
							}
							else {
								assertPeerUpdateIsInvisible(factory, repository, id);
								receipt.put("dirty_read_visible", false);
							}
						}
						receipts.add(receipt);
						tx.commit();
					}
					finally {
						if (tx.isActive()) {
							tx.rollback();
						}
						factory.inTransaction(other -> other.remove(other.find(UserEntity.class, id)));
					}
				}
			}
		}
		Files.writeString(Path.of(System.getenv("TWEEBYTE_ISOLATION_RESULT")), new ObjectMapper().writeValueAsString(receipts));
	}

	private static void assertPeerUpdateIsInvisible(SessionFactory factory, UserRepository repository, UUID id) {
		try (var writer = factory.openSession()) {
			var separate = writer.beginTransaction();
			try {
				writer.find(UserEntity.class, id).setBiography("uncommitted");
				writer.flush();
				assertThat(repository.findById(id).orElseThrow().getBiography()).isEqualTo("before");
			}
			finally {
				separate.rollback();
			}
		}
	}

}
