package ro.tweebyte.persistence.spi;

import java.util.Set;

/** ServiceLoader entry supplied by a packaged persistence engine. */
public interface SqlProviderFactory {
    Set<String> profiles();

    AsyncSqlProvider open(String profile, SqlSettings settings);
}
