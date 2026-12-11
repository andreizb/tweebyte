package ro.tweebyte.persistence.hibernate;

import java.net.URI;
import java.util.List;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.TimeUnit;

import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Run against an isolated, pre-seeded shelf using exactly the packaged service's runtime classpath. */
public final class ShelfTransactionProbe {
	private ShelfTransactionProbe() {}

	public static void main(String[] args) throws Exception {
		System.out.println("JDK: " + System.getProperty("java.vendor") + " " + System.getProperty("java.runtime.version"));
		String api = args[0];
		URI uri = URI.create(args[1]);
		String mode = args[2];
		SqlSettings settings = new SqlSettings(uri, System.getenv("DB_USER"), System.getenv("DB_PASSWORD"), 2,
				mode, System.getenv("DB_CA"));
		try (AsyncSqlProvider provider = new HibernateProviderFactory().open(api, settings)) {
			AsyncSqlProvider.Session session = await(provider.acquire());
			try {
				if (args.length == 4 && "connect-only".equals(args[3])) {
					var rows = await(session.execute("SELECT 1", List.of())).rows();
					if (rows.size() != 1 || !(rows.getFirst().getFirst() instanceof Number n) || n.intValue() != 1) {
						throw new IllegalStateException("connection control failed");
					}
					System.out.println("Connection control passed");
					return;
				}
				String source = api + " original";
				String committed = api + " committed";
				read(session, source, 0);
				await(session.begin());
				if (edit(session, source, committed, 0) != 1) throw new IllegalStateException("first edit did not win");
				await(session.commit());
				read(session, committed, 1);
				await(session.begin());
				if (edit(session, committed, "stale edit", 0) != 0) throw new IllegalStateException("stale edit succeeded");
				if (edit(session, committed, api + " transient", 1) != 1) throw new IllegalStateException("rollback edit absent");
				read(session, api + " transient", 2);
				await(session.rollback());
				read(session, committed, 1);
				if (mode.startsWith("VERIFY") || uri.getScheme().equals("oracle")) {
					String sql = switch (uri.getScheme()) {
						case "postgresql" -> "SELECT version FROM pg_stat_ssl WHERE ssl AND pid=pg_backend_pid()";
						case "mysql" -> "SELECT VARIABLE_VALUE FROM performance_schema.session_status WHERE VARIABLE_NAME='Ssl_cipher'";
						case "mariadb" -> "SELECT VARIABLE_VALUE FROM information_schema.SESSION_STATUS WHERE VARIABLE_NAME='Ssl_cipher'";
						case "sqlserver" -> "SELECT encrypt_option FROM sys.dm_exec_connections WHERE session_id=@@SPID AND encrypt_option IN ('TRUE','STRICT')";
						case "oracle" -> "SELECT SYS_CONTEXT('USERENV','NETWORK_PROTOCOL') FROM dual";
						default -> throw new IllegalArgumentException("missing TLS witness for " + uri.getScheme());
					};
					var facts = await(session.execute(sql, List.of())).rows();
					if (facts.size() != 1 || !(facts.getFirst().getFirst() instanceof String value) || value.isBlank()) {
						throw new IllegalStateException("server did not identify the requested workload transport");
					}
					if ("oracle".equals(uri.getScheme()) && !value.equalsIgnoreCase(mode.equals("DISABLE") ? "tcp" : "tcps")) {
						throw new IllegalStateException("Oracle workload connection used " + value);
					}
					System.out.println("Transport: " + value);
				}
			}
			finally {
				await(session.close());
			}
		}
	}

	private static long edit(AsyncSqlProvider.Session session, String from, String to, long version) throws Exception {
		return await(session.execute("UPDATE reading_shelf SET title=$1,revision=revision+1 WHERE title=$2 AND revision=$3",
				List.of(new Parameter(to, String.class), new Parameter(from, String.class), new Parameter(version, Long.class))))
				.rowsUpdated();
	}

	private static void read(AsyncSqlProvider.Session session, String title, long revision) throws Exception {
		var rows = await(session.execute("SELECT title,revision FROM reading_shelf WHERE title=$1",
				List.of(new Parameter(title, String.class)))).rows();
		if (rows.size() != 1 || !title.equals(rows.getFirst().get(0))
				|| !(rows.getFirst().get(1) instanceof Number number) || number.longValue() != revision) {
			throw new IllegalStateException("unexpected shelf at revision " + revision + ": " + rows);
		}
	}

	private static <T> T await(CompletionStage<T> operation) throws Exception {
		return operation.toCompletableFuture().get(30, TimeUnit.SECONDS);
	}
}
