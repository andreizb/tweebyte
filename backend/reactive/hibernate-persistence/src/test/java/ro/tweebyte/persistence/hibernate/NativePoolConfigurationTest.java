package ro.tweebyte.persistence.hibernate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertThrows;

import io.vertx.core.net.PemTrustOptions;
import io.vertx.mssqlclient.EncryptionMode;
import io.vertx.mssqlclient.MSSQLConnectOptions;
import io.vertx.mysqlclient.MySQLConnectOptions;
import io.vertx.oracleclient.OracleConnectOptions;
import io.vertx.pgclient.PgConnectOptions;
import io.vertx.sqlclient.SqlConnectOptions;
import java.net.URI;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import ro.tweebyte.persistence.spi.SqlSettings;

class NativePoolConfigurationTest {
    private static final String CERTIFICATE = "/fixture/service-ca.pem";

    @ParameterizedTest
    @ValueSource(strings = {"postgresql", "mysql", "mariadb", "oracle", "sqlserver"})
    void selectsTheNativeClientTrustAndServiceSchema(String engine) {
        URI uri = URI.create(engine + "://db.example:2345/tweets");
        for (String mode : List.of("verify-full", "verify-ca", "required", "disabled")) {
            boolean verifies = mode.startsWith("verify");
            var settings = new SqlSettings(uri, "fixture-user", "fixture", 4, mode,
                    verifies ? CERTIFICATE : null, "READ COMMITTED", "tweets");
            Map<String, Object> properties = new HashMap<>();
            properties.put("jakarta.persistence.jdbc.user", settings.username());
            properties.put("jakarta.persistence.jdbc.password", settings.password());
            properties.put("hibernate.connection.username", settings.username());
            properties.put("hibernate.connection.password", settings.password());
            NativePoolConfiguration.configureConnection(properties, settings);
            assertEquals(SessionIsolationPool.statement(engine, "READ COMMITTED"), properties.get(SessionIsolationPool.SETTING));
            var pool = new NativePoolConfiguration();
            pool.configure(properties);
            SqlConnectOptions options = pool.connectOptions(uri);
            assertEquals("db.example", options.getHost());
            assertEquals(2345, options.getPort());
            if ("oracle".equals(engine)) {
                var oracle = assertInstanceOf(OracleConnectOptions.class, options);
                assertEquals(!"disabled".equals(mode), oracle.isSsl());
                if (verifies) {
                    assertEquals(Boolean.toString("verify-full".equals(mode)), oracle.getProperties().get("oracle.net.ssl_server_dn_match"));
                }
            } else if (verifies) {
                var ssl = options.getSslOptions();
                assertEquals("verify-full".equals(mode) ? "HTTPS" : "", ssl.getHostnameVerificationAlgorithm());
                assertEquals(List.of(CERTIFICATE), assertInstanceOf(PemTrustOptions.class, ssl.getTrustOptions()).getCertPaths());
            }
            switch (engine) {
                case "postgresql" -> assertEquals("\"tweets\"", assertInstanceOf(PgConnectOptions.class, options).getProperties().get("search_path"));
                case "mysql", "mariadb" -> assertInstanceOf(MySQLConnectOptions.class, options);
                case "sqlserver" -> assertEquals("disabled".equals(mode) ? EncryptionMode.OFF : EncryptionMode.ON,
                        assertInstanceOf(MSSQLConnectOptions.class, options).getEncryptionMode());
                default -> assertEquals("BINARY", properties.get("hibernate.type.preferred_uuid_jdbc_type"));
            }
        }
    }

    @Test
    void rejectsADifferentMysqlSchemaAndAnAbsentSqlServerDatabase() {
        var settings = new SqlSettings(URI.create("mysql://db.example/tweets"), "reader", "fixture", 2, null, null, null, "users");
        assertThrows(IllegalArgumentException.class, () -> NativePoolConfiguration.configureConnection(new HashMap<>(), settings));
        var pool = new NativePoolConfiguration();
        assertThrows(IllegalArgumentException.class, () -> pool.connectOptions(URI.create("sqlserver://db.example/")));
    }
}
