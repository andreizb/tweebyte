package ro.tweebyte.persistence.spring;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.CompletionStage;
import java.util.function.Supplier;

import io.r2dbc.spi.Batch;
import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionMetadata;
import io.r2dbc.spi.IsolationLevel;
import io.r2dbc.spi.R2dbcDataIntegrityViolationException;
import io.r2dbc.spi.R2dbcNonTransientException;
import io.r2dbc.spi.R2dbcNonTransientResourceException;
import io.r2dbc.spi.Result;
import io.r2dbc.spi.Statement;
import io.r2dbc.spi.TransactionDefinition;
import io.r2dbc.spi.ValidationDepth;
import org.reactivestreams.Publisher;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Session;
import ro.tweebyte.persistence.spi.SqlFailure;

final class ProviderConnection implements Connection {
    private final Session session;
    final ProviderDatabase database;
    private CompletableFuture<Void> pending = CompletableFuture.completedFuture(null);
    private CompletableFuture<Void> closing;
    private volatile boolean transaction;
    private final IsolationLevel poolIsolation;
    private volatile IsolationLevel isolation;

    ProviderConnection(Session session, ProviderDatabase database) {
        this(session, database, IsolationLevel.READ_COMMITTED);
    }

    ProviderConnection(Session session, ProviderDatabase database, IsolationLevel poolIsolation) {
        this.session = session;
        this.database = database;
        this.poolIsolation = poolIsolation;
        this.isolation = poolIsolation;
    }

    @Override
    public Publisher<Void> beginTransaction() {
        return begin(null, false, null);
    }

    @Override
    public Publisher<Void> beginTransaction(TransactionDefinition definition) {
        IsolationLevel requested = definition.getAttribute(TransactionDefinition.ISOLATION_LEVEL);
        return begin(requested, Boolean.TRUE.equals(definition.getAttribute(TransactionDefinition.READ_ONLY)),
                definition.getAttribute(TransactionDefinition.LOCK_WAIT_TIMEOUT));
    }

    private Mono<Void> begin(IsolationLevel requested, boolean readOnly, Duration lockTimeout) {
        var level = requested == null ? isolation : requested;
        boolean setOptions = !level.equals(poolIsolation) || readOnly;
        String options = setOptions ? "SET TRANSACTION ISOLATION LEVEL " + isolationSql(level) + (readOnly ? " READ ONLY" : "") : null;
        return operation(() -> session.begin().thenRun(() -> transaction = true)
                .thenCompose(ignored -> setOptions ? session.execute(options, List.of())
                        : CompletableFuture.completedFuture(null))
                .thenCompose(ignored -> lockTimeout == null
                        ? CompletableFuture.completedFuture(null)
                        : session.execute(timeoutSql("lock_timeout", lockTimeout), List.of()))
                .thenAccept(ignored -> {}));
    }

    @Override
    public Publisher<Void> commitTransaction() {
        return operation(() -> session.commit().thenRun(() -> transaction = false));
    }

    @Override
    public Publisher<Void> rollbackTransaction() {
        return operation(() -> session.rollback().thenRun(() -> transaction = false));
    }

    @Override
    public Publisher<Void> close() {
        return Mono.fromFuture(this::requestClose, true).onErrorMap(ProviderConnection::driverError);
    }

    void discard() {
        requestClose();
    }

    private synchronized CompletableFuture<Void> requestClose() {
        if (closing == null) {
            closing = pending.thenCompose(ignored -> session.close());
        }
        return closing;
    }

    @Override
    public Statement createStatement(String sql) {
        return new ProviderStatement(this, sql);
    }

    @Override
    public Batch createBatch() {
        return new Batch() {
            private final List<String> queries = new ArrayList<>();

            @Override
            public Batch add(String sql) {
                queries.add(sql);
                return this;
            }

            @Override
            public Publisher<? extends Result> execute() {
                return Flux.fromIterable(List.copyOf(queries))
                        .concatMap(sql -> ProviderConnection.this.execute(sql, List.of()))
                        .map(ProviderResult::of);
            }
        };
    }

    @Override
    public boolean isAutoCommit() {
        return !transaction;
    }

    @Override
    public Publisher<Void> setAutoCommit(boolean autoCommit) {
        return Mono.defer(() -> {
            if (autoCommit == isAutoCommit()) {
                return Mono.empty();
            }
            return Mono.from(autoCommit ? commitTransaction() : beginTransaction());
        });
    }

    @Override
    public ConnectionMetadata getMetadata() {
        return new ConnectionMetadata() {
            @Override
            public String getDatabaseProductName() {
                return database.product;
            }

            @Override
            public String getDatabaseVersion() {
                return "";
            }
        };
    }

    @Override
    public IsolationLevel getTransactionIsolationLevel() {
        return isolation;
    }

    @Override
    public Publisher<Void> setTransactionIsolationLevel(IsolationLevel level) {
        String sql = "SET TRANSACTION ISOLATION LEVEL " + isolationSql(level);
        return Mono.defer(() -> {
            if (!transaction) {
                isolation = level;
                return Mono.empty();
            }
            return execute(sql, List.of()).doOnNext(ignored -> isolation = level).then();
        });
    }

    @Override
    public Publisher<Void> createSavepoint(String name) {
        return execute("SAVEPOINT " + identifier(name), List.of()).then();
    }

    @Override
    public Publisher<Void> releaseSavepoint(String name) {
        return execute("RELEASE SAVEPOINT " + identifier(name), List.of()).then();
    }

    @Override
    public Publisher<Void> rollbackTransactionToSavepoint(String name) {
        return execute("ROLLBACK TO SAVEPOINT " + identifier(name), List.of()).then();
    }

    @Override
    public Publisher<Void> setLockWaitTimeout(Duration timeout) {
        return setLocalTimeout("lock_timeout", timeout);
    }

    @Override
    public Publisher<Void> setStatementTimeout(Duration timeout) {
        return setLocalTimeout("statement_timeout", timeout);
    }

    @Override
    public Publisher<Boolean> validate(ValidationDepth depth) {
        return Mono.defer(() -> {
            if (depth == ValidationDepth.LOCAL) {
                return Mono.just(!closed());
            }
            return execute("SELECT 1", List.of()).map(result -> !result.rows().isEmpty()).onErrorReturn(false);
        });
    }

    private synchronized boolean closed() {
        return closing != null;
    }

    private Mono<Void> setLocalTimeout(String option, Duration timeout) {
        return Mono.defer(() -> transaction
                ? execute(timeoutSql(option, timeout), List.of()).then()
                : Mono.error(new UnsupportedOperationException("Pool-safe timeout requires a transaction")));
    }

    private static String timeoutSql(String option, Duration timeout) {
        if (timeout.isNegative()) {
            throw new IllegalArgumentException("Timeout must be nonnegative");
        }
        return "SET LOCAL " + option + " = " + timeout.toMillis();
    }

    private String isolationSql(IsolationLevel level) {
        if (database == ProviderDatabase.SQL_SERVER && "SNAPSHOT".equals(level.asSql())) {
            return "SNAPSHOT";
        }
        if (level.equals(IsolationLevel.READ_COMMITTED) || level.equals(IsolationLevel.READ_UNCOMMITTED)
                || level.equals(IsolationLevel.REPEATABLE_READ) || level.equals(IsolationLevel.SERIALIZABLE)) {
            return level.asSql();
        }
        throw new IllegalArgumentException("Unsupported transaction isolation for " + database.product);
    }

    static String identifier(String value) {
        if (value.startsWith("\"") && value.endsWith("\"") && value.length() > 1) {
            value = value.substring(1, value.length() - 1).replace("\"\"", "\"");
        }
        return "\"" + value.replace("\"", "\"\"") + "\"";
    }

    Mono<QueryResult> execute(String sql, List<Parameter> parameters) {
        return operation(() -> session.execute(sql, parameters));
    }

    Mono<QueryResult> insertAndRead(String insert, List<Parameter> values, String readback, Parameter key) {
        return operation(() -> {
            Supplier<CompletionStage<QueryResult>> work = () -> session.execute(insert, values).thenCompose(count -> {
                if (count.rowsUpdated() != 1) throw new IllegalStateException("Expected one inserted row");
                return session.execute(readback, List.of(key)).thenApply(rows -> {
                    if (rows.rows().size() != 1) throw new IllegalStateException("Assigned-key readback did not find one row");
                    return rows;
                });
            });
            if (transaction) return work.get();
            return session.begin().thenCompose(ignored -> work.get()
                    .exceptionallyCompose(error -> session.rollback().<QueryResult>handle((unused, rollbackError) -> {
                        if (rollbackError != null) error.addSuppressed(rollbackError);
                        throw new CompletionException(error);
                    }))
                    .thenCompose(row -> session.commit().thenApply(unused -> row)));
        });
    }

    private <T> Mono<T> operation(Supplier<CompletionStage<T>> work) {
        return Mono.fromFuture(() -> enqueue(work), true).onErrorMap(ProviderConnection::driverError);
    }

    private synchronized <T> CompletableFuture<T> enqueue(Supplier<CompletionStage<T>> work) {
        if (closing != null) {
            return CompletableFuture.failedFuture(new IllegalStateException("SQL connection is closed"));
        }
        CompletableFuture<T> result = pending.thenCompose(ignored -> work.get());
        pending = result.handle((value, failure) -> null);
        return result;
    }

    static Throwable driverError(Throwable error) {
        while (error instanceof CompletionException && error.getCause() != null) {
            error = error.getCause();
        }
        if (error instanceof SqlFailure failure) {
            String state = failure.sqlState();
            if (state == null) {
                return new R2dbcNonTransientResourceException(failure.getMessage(), null, failure);
            }
            if (state.startsWith("23")) {
                return new R2dbcDataIntegrityViolationException(failure.getMessage(), state, failure);
            }
            return new R2dbcNonTransientException(failure.getMessage(), state, failure) {};
        }
        return error;
    }
}
