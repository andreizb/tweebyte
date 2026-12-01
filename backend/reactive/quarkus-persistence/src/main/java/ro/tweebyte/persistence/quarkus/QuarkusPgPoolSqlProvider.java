/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.atomic.AtomicBoolean;

import io.quarkus.arc.Unremovable;
import io.vertx.core.buffer.Buffer;
import io.vertx.core.net.PemTrustOptions;
import io.vertx.pgclient.PgConnectOptions;
import io.vertx.sqlclient.PoolOptions;
import io.vertx.mutiny.core.Vertx;
import io.smallrye.mutiny.Uni;
import io.vertx.mutiny.pgclient.PgPool;
import io.vertx.mutiny.sqlclient.Row;
import io.vertx.mutiny.sqlclient.RowSet;
import io.vertx.mutiny.sqlclient.SqlConnection;
import io.vertx.mutiny.sqlclient.Transaction;
import io.vertx.mutiny.sqlclient.Tuple;
import io.vertx.pgclient.PgException;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.annotation.PreDestroy;
import jakarta.inject.Inject;
import ro.tweebyte.persistence.spi.SqlSettings;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Session;
import ro.tweebyte.persistence.spi.SqlFailure;

/**
 * In-process SQL provider backed by the Quarkus-managed reactive PostgreSQL pool.
 * It owns no credentials or connections itself; Quarkus datasource configuration,
 * TLS, pool sizing, and lifecycle remain authoritative.
 */
@ApplicationScoped
@Unremovable
public class QuarkusPgPoolSqlProvider implements AsyncSqlProvider {

    private final Vertx vertx;
    private volatile PgPool pool;

    @Inject
    public QuarkusPgPoolSqlProvider(Vertx vertx) {
        this.vertx = vertx;
    }

    /**
     * Initializes after the existing Spring configuration has resolved Vault-backed
     * credentials. This avoids asking Quarkus to resolve or duplicate application secrets
     * during its earlier bootstrap phase.
     */
    public synchronized void configure(SqlSettings settings) {
        if (this.pool != null) {
            throw new IllegalStateException("Quarkus PostgreSQL provider is already configured");
        }
        if (settings == null || settings.uri() == null || settings.username() == null
                || settings.username().isBlank() || settings.password() == null
                || settings.password().isBlank()) {
            throw new IllegalArgumentException("Resolved PostgreSQL settings are incomplete");
        }
        if (settings.maxPoolSize() < 1) {
            throw new IllegalArgumentException("PostgreSQL pool size must be positive");
        }
        PgConnectOptions connect = PgConnectOptions.fromUri(settings.uri().toString())
                .setUser(settings.username())
                .setPassword(settings.password());
        configureTls(connect, settings);
        this.pool = PgPool.pool(this.vertx, connect,
                new PoolOptions().setMaxSize(settings.maxPoolSize()));
    }

    @Override
    public CompletionStage<Session> acquire() {
        PgPool configuredPool = this.pool;
        if (configuredPool == null) {
            return java.util.concurrent.CompletableFuture.failedFuture(
                    new IllegalStateException("Quarkus PostgreSQL provider has not been configured"));
        }
        return configuredPool.getConnection().subscribeAsCompletionStage()
                .thenApply(connection -> (Session) new QuarkusSession(connection))
                .exceptionallyCompose(QuarkusPgPoolSqlProvider::failed);
    }

    /** Called by CDI at shutdown; the Vert.x instance remains Quarkus-owned. */
    @Override
    @PreDestroy
    public void close() {
        PgPool configuredPool = this.pool;
        if (configuredPool != null) {
            configuredPool.close();
            this.pool = null;
        }
    }

    private static void configureTls(PgConnectOptions connect, SqlSettings settings) {
        String mode = settings.sslMode() == null ? "DISABLE" : settings.sslMode().trim().toUpperCase();
        if (mode.isEmpty() || "DISABLE".equals(mode)) {
            connect.setSsl(false);
            return;
        }
        if (!List.of("VERIFY_FULL", "VERIFY_CA").contains(mode)) {
            throw new IllegalArgumentException("Unsupported PostgreSQL sslMode; use DISABLE, VERIFY_CA, or VERIFY_FULL");
        }
        if (settings.sslRootCertificate() == null || settings.sslRootCertificate().isBlank()) {
            throw new IllegalArgumentException("TLS PostgreSQL requires an explicit trusted root certificate");
        }
        connect.setSsl(true).setPemTrustOptions(new PemTrustOptions().addCertPath(settings.sslRootCertificate()));
        if ("VERIFY_FULL".equals(mode)) {
            connect.setHostnameVerificationAlgorithm("HTTPS");
        } else {
            connect.setHostnameVerificationAlgorithm("");
        }
    }

    private static <T> CompletionStage<T> failed(Throwable failure) {
        Throwable root = unwrap(failure);
        if (root instanceof PgException postgres) {
            return java.util.concurrent.CompletableFuture.failedFuture(
                    new SqlFailure(postgres.getCode(), safeMessage(postgres), postgres));
        }
        return java.util.concurrent.CompletableFuture.failedFuture(root);
    }

    private static String safeMessage(PgException failure) {
        // PostgreSQL messages can include user-controlled values. Keep SQLSTATE and
        // a generic diagnostic; never log SQL, parameters, or server detail here.
        return "PostgreSQL operation failed";
    }

    private static Throwable unwrap(Throwable failure) {
        Throwable cause = failure;
        while ((cause instanceof java.util.concurrent.CompletionException
                || cause instanceof java.util.concurrent.ExecutionException)
                && cause.getCause() != null) {
            cause = cause.getCause();
        }
        return cause;
    }

    private static final class QuarkusSession implements Session {
        private final SqlConnection connection;
        private final AtomicBoolean closed = new AtomicBoolean();
        private volatile Transaction transaction;

        private QuarkusSession(SqlConnection connection) {
            this.connection = connection;
        }

        @Override
        public synchronized CompletionStage<Void> begin() {
            ensureOpen();
            if (this.transaction != null) {
                return java.util.concurrent.CompletableFuture.failedFuture(
                        new IllegalStateException("Transaction already active"));
            }
            return this.connection.begin().subscribeAsCompletionStage().thenAccept(tx -> this.transaction = tx)
                    .exceptionallyCompose(QuarkusPgPoolSqlProvider::failed);
        }

        @Override
        public synchronized CompletionStage<Void> commit() {
            ensureOpen();
            Transaction tx = requireTransaction();
            return tx.commit().subscribeAsCompletionStage().thenRun(() -> this.transaction = null)
                    .exceptionallyCompose(QuarkusPgPoolSqlProvider::failed);
        }

        @Override
        public synchronized CompletionStage<Void> rollback() {
            ensureOpen();
            Transaction tx = requireTransaction();
            return tx.rollback().subscribeAsCompletionStage().thenRun(() -> this.transaction = null)
                    .exceptionallyCompose(QuarkusPgPoolSqlProvider::failed);
        }

        @Override
        public CompletionStage<QueryResult> execute(String sql, List<Parameter> parameters) {
            if (sql == null || sql.isBlank()) {
                return java.util.concurrent.CompletableFuture.failedFuture(
                        new IllegalArgumentException("SQL must not be blank"));
            }
            ensureOpen();
            final Tuple tuple;
            try {
                tuple = toTuple(parameters);
            } catch (RuntimeException failure) {
                return java.util.concurrent.CompletableFuture.failedFuture(failure);
            }
            Uni<RowSet<Row>> query = this.connection.preparedQuery(sql).execute(tuple);
            return query.onItem().transform(QuarkusSession::toResult).subscribeAsCompletionStage()
                    .exceptionallyCompose(QuarkusPgPoolSqlProvider::failed);
        }

        @Override
        public CompletionStage<Void> close() {
            if (!this.closed.compareAndSet(false, true)) {
                return java.util.concurrent.CompletableFuture.completedFuture(null);
            }
            CompletionStage<Void> cleanup;
            synchronized (this) {
                cleanup = this.transaction == null
                        ? java.util.concurrent.CompletableFuture.completedFuture(null)
                        : this.transaction.rollback().subscribeAsCompletionStage().exceptionally(failure -> null);
                this.transaction = null;
            }
            return cleanup.thenCompose(ignored -> this.connection.close().subscribeAsCompletionStage())
                    .exceptionallyCompose(QuarkusPgPoolSqlProvider::failed);
        }

        private synchronized Transaction requireTransaction() {
            if (this.transaction == null) {
                throw new IllegalStateException("No transaction is active");
            }
            return this.transaction;
        }

        private void ensureOpen() {
            if (this.closed.get()) {
                throw new IllegalStateException("SQL session is closed");
            }
        }

        private static Tuple toTuple(List<Parameter> parameters) {
            Tuple tuple = Tuple.tuple();
            if (parameters == null) {
                return tuple;
            }
            for (Parameter parameter : parameters) {
                if (parameter == null) {
                    throw new IllegalArgumentException("SQL parameters must not contain null descriptors");
                }
                tuple.addValue(parameter.value());
            }
            return tuple;
        }

        private static QueryResult toResult(RowSet<Row> rowSet) {
            List<String> columns = new ArrayList<>();
            List<List<Object>> rows = new ArrayList<>(rowSet.size());
            if (rowSet.columnsNames() != null) {
                columns.addAll(rowSet.columnsNames());
            }
            for (Row row : rowSet) {
                List<Object> values = new ArrayList<>(columns.size());
                for (int column = 0; column < columns.size(); column++) {
                    Object value = row.getValue(column);
                    values.add(value instanceof Buffer buffer ? buffer.getBytes() : value);
                }
                // SQL NULL is a first-class value in the persistence contract.
                rows.add(java.util.Collections.unmodifiableList(values));
            }
            return new QueryResult(List.copyOf(columns), java.util.Collections.unmodifiableList(rows),
                    rowSet.rowCount());
        }
    }
}
