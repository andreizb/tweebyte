package ro.tweebyte.persistence.spring;

import java.net.URI;
import java.net.URISyntaxException;

enum ProviderDatabase {
    POSTGRESQL("postgresql", "PostgreSQL"), MYSQL("mysql", "MySQL"), MARIADB("mariadb", "MariaDB"),
    SQL_SERVER("sqlserver", "Microsoft SQL Server"), ORACLE("oracle", "Oracle");

    final String scheme;
    final String product;

    ProviderDatabase(String scheme, String product) {
        this.scheme = scheme;
        this.product = product;
    }

    record Endpoint(ProviderDatabase database, URI uri) {}

    static Endpoint endpoint(String url) {
        if (url == null || !url.startsWith("r2dbc:")) {
            throw new IllegalStateException("Expected a service R2DBC URL");
        }
        try {
            URI source = new URI(url.substring("r2dbc:".length()));
            ProviderDatabase database = switch (String.valueOf(source.getScheme())) {
                case "postgresql" -> POSTGRESQL;
                case "mysql" -> MYSQL;
                case "mariadb" -> MARIADB;
                case "mssql" -> SQL_SERVER;
                case "oracle" -> ORACLE;
                default -> throw new IllegalStateException("Unsupported service R2DBC driver");
            };
            if (source.getRawUserInfo() != null || source.getRawQuery() != null || source.getRawFragment() != null) {
                throw new IllegalStateException("Set service credentials and driver options as separate properties");
            }
            if (source.getHost() == null || source.getPath() == null || source.getPath().length() < 2) {
                throw new IllegalStateException("Expected a service database host and database name");
            }
            return new Endpoint(database, new URI(database.scheme, null, source.getHost(), source.getPort(),
                    source.getPath(), null, null));
        } catch (URISyntaxException invalid) {
            throw new IllegalStateException("Invalid service R2DBC URL at character " + invalid.getIndex());
        }
    }
}
