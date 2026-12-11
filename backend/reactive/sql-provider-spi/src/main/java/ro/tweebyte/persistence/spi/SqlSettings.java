package ro.tweebyte.persistence.spi;

import java.net.URI;
import java.util.Locale;

/** Service connection details resolved from existing deployment configuration. */
public record SqlSettings(URI uri, String username, String password, int maxPoolSize,
                          String sslMode, String sslRootCertificate, String isolation, String schema) {
    public SqlSettings {
        isolation = isolation == null || isolation.isBlank() ? null : isolation.strip().toUpperCase(Locale.ROOT);
        if (schema != null && !schema.matches("[A-Za-z][A-Za-z0-9_]*")) {
            throw new IllegalArgumentException("Expected a simple service schema identifier");
        }
    }

    public SqlSettings(URI uri, String username, String password, int maxPoolSize,
                       String sslMode, String sslRootCertificate) {
        this(uri, username, password, maxPoolSize, sslMode, sslRootCertificate, null, null);
    }

    public SqlSettings(URI uri, String username, String password, int maxPoolSize,
                       String sslMode, String sslRootCertificate, String isolation) {
        this(uri, username, password, maxPoolSize, sslMode, sslRootCertificate, isolation, null);
    }

    @Override
    public String toString() {
        return "SqlSettings[maxPoolSize=" + maxPoolSize + ", sslMode=" + sslMode + "]";
    }
}
