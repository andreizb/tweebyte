package ro.tweebyte.persistence.spi;

import java.util.List;
import java.util.concurrent.CompletionStage;

/** Application SQL over an asynchronous database provider. */
public interface AsyncSqlProvider extends AutoCloseable {
    CompletionStage<Session> acquire();

    /** Session isolation explicitly applied by the provider on physical connection acquisition. */
    default String configuredIsolation() {
        return null;
    }

    @Override
    void close();

    /**
     * A logical connection. A transaction and all its statements must use
     * the same database session. Closing an open transaction must release it.
     */
    interface Session {
        CompletionStage<Void> begin();
        CompletionStage<Void> commit();
        CompletionStage<Void> rollback();
        CompletionStage<Void> close();
        CompletionStage<QueryResult> execute(String sql, List<Parameter> parameters);
    }

    /** PostgreSQL positional bindings in $1 through $n order. */
    record Parameter(Object value, Class<?> type) {}

    /**
     * Materialized response. Values may be null. Columns are in PostgreSQL
     * projection order and preserve the labels seen by application mapping.
     */
    record QueryResult(List<String> columns, List<List<Object>> rows, long rowsUpdated) {}
}
