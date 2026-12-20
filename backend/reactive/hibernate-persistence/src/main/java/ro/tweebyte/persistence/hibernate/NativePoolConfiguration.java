package ro.tweebyte.persistence.hibernate;

import java.net.URI;
import java.nio.file.Path;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;

import io.vertx.core.net.ClientSSLOptions;
import io.vertx.core.net.PemTrustOptions;
import io.vertx.mssqlclient.EncryptionMode;
import io.vertx.mssqlclient.MSSQLConnectOptions;
import io.vertx.mysqlclient.MySQLConnectOptions;
import io.vertx.oracleclient.OracleConnectOptions;
import io.vertx.pgclient.PgConnectOptions;
import io.vertx.sqlclient.SqlConnectOptions;
import org.hibernate.dialect.MariaDBDialect;
import org.hibernate.dialect.MySQLDialect;
import org.hibernate.dialect.OracleDialect;
import org.hibernate.dialect.SQLServerDialect;
import org.hibernate.reactive.pool.impl.DefaultSqlClientPoolConfiguration;
import org.hibernate.reactive.provider.Settings;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Applies the application's TLS policy to the native client selected by Hibernate Reactive. */
public final class NativePoolConfiguration extends DefaultSqlClientPoolConfiguration {
	private static final String MODE = "tweebyte.sql.sslMode";
	private static final String CA = "tweebyte.sql.sslRootCertificate";
	private static final String PG_SCHEMA = "tweebyte.sql.pgSchema";

	private String mode;
	private String rootCertificate;
	private String username;
	private String password;
	private String pgSchema;

	static void configureConnection(Map<String, Object> properties, SqlSettings settings) {
		URI uri = Objects.requireNonNull(settings.uri(), "database URI is required");
		if (uri.getHost() == null || uri.getRawUserInfo() != null
				|| uri.getRawQuery() != null || uri.getRawFragment() != null) {
			throw new IllegalArgumentException("Expected a database host URI with credentials and options supplied separately");
		}
		Class<?> dialect = switch (uri.getScheme()) {
			case "postgresql" -> TweebytePostgreSQLDialect.class;
			case "mysql" -> MySQLDialect.class;
			case "mariadb" -> MariaDBDialect.class;
			case "oracle" -> OracleDialect.class;
			case "sqlserver" -> SQLServerDialect.class;
			default -> throw new IllegalArgumentException("Unsupported native SQL client: " + uri.getScheme());
		};
		String name = settings.sslMode() == null || settings.sslMode().isBlank() ? "DISABLE"
				: settings.sslMode().toUpperCase(Locale.ROOT).replace('-', '_');
		String mode = switch (name) {
			case "DISABLE", "DISABLED" -> "DISABLE";
			case "REQUIRE", "REQUIRED" -> "REQUIRE";
			case "VERIFY_IDENTITY", "VERIFY_FULL" -> "VERIFY_FULL";
			case "VERIFY_CA" -> name;
			default -> throw new IllegalArgumentException("Unsupported SQL client TLS mode: " + name);
		};
		if (mode.startsWith("VERIFY_")) {
			String certificate = settings.sslRootCertificate();
			if (certificate == null || certificate.isBlank()) {
				throw new IllegalArgumentException("sslRootCertificate is required for " + name);
			}
			properties.put(CA, certificate);
		}
		String jdbc = "oracle".equals(uri.getScheme()) ? "jdbc:oracle:thin:@" + uri.getRawAuthority() + uri.getRawPath()
				: "jdbc:" + uri;
		properties.put("jakarta.persistence.jdbc.url", jdbc);
		properties.put("hibernate.dialect", dialect.getName());
		if (dialect == MySQLDialect.class || dialect == MariaDBDialect.class || dialect == OracleDialect.class) {
			properties.put("hibernate.type.preferred_uuid_jdbc_type", "BINARY");
		}
		properties.put(Settings.SQL_CLIENT_POOL_CONFIG, NativePoolConfiguration.class.getName());
		if (settings.isolation() != null) {
			properties.put(Settings.SQL_CLIENT_POOL, SessionIsolationPool.class.getName());
			properties.put(SessionIsolationPool.SETTING, SessionIsolationPool.statement(uri.getScheme(), settings.isolation()));
		}
		if (settings.schema() != null) {
			String schema = settings.schema();
			switch (uri.getScheme()) {
				case "postgresql" -> properties.put(PG_SCHEMA, schema);
				case "mysql", "mariadb" -> {
					if (!uri.getPath().equals("/" + schema)) throw new IllegalArgumentException("The selected schema must be the URL database");
				}
				case "oracle", "sqlserver" -> {
					String schemaSql = "oracle".equals(uri.getScheme())
						? "ALTER SESSION SET CURRENT_SCHEMA = " + schema
						: "IF SCHEMA_NAME() <> N'" + schema + "' THROW 50001, 'Workload user default schema differs from selected schema', 1";
					properties.put(Settings.SQL_CLIENT_POOL, SessionIsolationPool.class.getName());
					properties.put(SessionIsolationPool.SCHEMA, schemaSql);
				}
			}
		}
		properties.put(MODE, mode);
	}

	@Override
	@SuppressWarnings("rawtypes")
	public void configure(Map configuration) {
		super.configure(configuration);
		this.mode = (String) configuration.get(MODE);
		this.rootCertificate = (String) configuration.get(CA);
		this.username = (String) configuration.get("jakarta.persistence.jdbc.user");
		this.password = (String) configuration.get("jakarta.persistence.jdbc.password");
		this.pgSchema = (String) configuration.get(PG_SCHEMA);
	}

	@Override
	public SqlConnectOptions connectOptions(URI uri) {
		if ("oracle".equals(uri.getScheme())) {
			OracleConnectOptions oracle = new OracleConnectOptions(super.connectOptions(uri)).setSsl(!"DISABLE".equals(this.mode));
			if (this.rootCertificate != null) {
				oracle.addProperty("oracle.net.wallet_location", Path.of(this.rootCertificate).toUri().toString());
				oracle.addProperty("oracle.net.ssl_server_dn_match", Boolean.toString("VERIFY_FULL".equals(this.mode)));
			}
			return oracle;
		}
		SqlConnectOptions options = switch (uri.getScheme()) {
			case "postgresql" -> new PgConnectOptions(super.connectOptions(uri)).setSslMode(io.vertx.pgclient.SslMode.valueOf(this.mode));
			case "mysql", "mariadb" -> new MySQLConnectOptions(super.connectOptions(uri)).setSslMode(switch (this.mode) {
				case "DISABLE" -> io.vertx.mysqlclient.SslMode.DISABLED;
				case "REQUIRE" -> io.vertx.mysqlclient.SslMode.REQUIRED;
				case "VERIFY_CA" -> io.vertx.mysqlclient.SslMode.VERIFY_CA;
				default -> io.vertx.mysqlclient.SslMode.VERIFY_IDENTITY;
			});
			case "sqlserver" -> sqlServerOptions(uri);
			default -> throw new IllegalArgumentException("Unsupported native SQL client: " + uri.getScheme());
		};
		if (this.rootCertificate != null) {
			options.setSslOptions(new ClientSSLOptions()
					.setTrustOptions(new PemTrustOptions().addCertPath(this.rootCertificate))
					.setHostnameVerificationAlgorithm("VERIFY_FULL".equals(this.mode) ? "HTTPS" : ""));
		}
		if (this.pgSchema != null && options instanceof PgConnectOptions postgres) {
			postgres.addProperty("search_path", "\"" + this.pgSchema + "\"");
		}
		return options;
	}

	private MSSQLConnectOptions sqlServerOptions(URI uri) {
		String path = uri.getPath();
		if (path == null || path.length() < 2 || path.indexOf('/', 1) >= 0) {
			throw new IllegalArgumentException("SQL Server requires a single database name in the URI path");
		}
		// Hibernate's SQL Server URL parser expects semicolon properties. Tweebyte supplies a service URI.
		MSSQLConnectOptions options = new MSSQLConnectOptions().setHost(uri.getHost()).setDatabase(path.substring(1))
				.setUser(this.username).setPassword(this.password)
				.setEncryptionMode("DISABLE".equals(this.mode) ? EncryptionMode.OFF : EncryptionMode.ON);
		if (uri.getPort() != -1) {
			options.setPort(uri.getPort());
		}
		return options;
	}
}
