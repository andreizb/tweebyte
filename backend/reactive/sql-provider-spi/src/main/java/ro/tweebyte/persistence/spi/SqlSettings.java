package ro.tweebyte.persistence.spi;

import java.net.URI;

/** Service connection details resolved from existing deployment configuration. */
public record SqlSettings(URI uri, String username, String password, int maxPoolSize,
                          String sslMode, String sslRootCertificate) {
    @Override
    public String toString() {
        return "SqlSettings[maxPoolSize=" + maxPoolSize + ", sslMode=" + sslMode + "]";
    }
}
