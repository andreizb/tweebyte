package ro.tweebyte.persistence.spring;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;

import io.r2dbc.spi.IsolationLevel;
import io.r2dbc.spi.Option;
import io.r2dbc.spi.Parameters;
import io.r2dbc.spi.R2dbcDataIntegrityViolationException;
import io.r2dbc.spi.Result;
import io.r2dbc.spi.TransactionDefinition;
import io.r2dbc.spi.ValidationDepth;
import org.junit.jupiter.api.Test;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;
import ro.tweebyte.persistence.spi.SqlFailure;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class ProviderConnectionTest {
    @Test
    void reportsTheConfiguredPhysicalIsolationWithoutResettingItAfterBegin() {
        var session = new RecordingSession();
        var snapshot = IsolationLevel.valueOf("SNAPSHOT");
        var connection = new ProviderConnection(session, ProviderDatabase.SQL_SERVER, snapshot);
        assertThat(connection.getTransactionIsolationLevel()).isEqualTo(snapshot);
        Mono.from(connection.beginTransaction()).block();
        Mono.from(connection.rollbackTransaction()).block();
        assertThat(session.operations).containsExactly("begin", "rollback");
    }

    @Test
    void forwardsDialectMarkersInBindingOrderAndPreservesQuotedSql() {
        var mysql = ProviderSql.parse("SELECT '?' AS label FROM t WHERE id=? AND tag=? /* ? */", ProviderDatabase.MYSQL);
        assertThat(mysql.text()).isEqualTo("SELECT '?' AS label FROM t WHERE id=$1 AND tag=$2 /* ? */");
        var sqlServer = ProviderSql.parse("SELECT @@SPID, [@quoted] FROM t WHERE a=@P1 AND b=@P0 OR c=@P1",
                ProviderDatabase.SQL_SERVER);
        assertThat(sqlServer.text()).isEqualTo("SELECT @@SPID, [@quoted] FROM t WHERE a=$1 AND b=$2 OR c=$1");
        assertThat(sqlServer.indexOf("P0")).isOne();
        assertThat(sqlServer.indexOf("@P1")).isZero();
        var oracle = ProviderSql.parse("SELECT ':P0', id FROM t WHERE id=:P0_id", ProviderDatabase.ORACLE);
        assertThat(oracle.text()).isEqualTo("SELECT ':P0', id FROM t WHERE id=$1");
        assertThat(oracle.indexOf("P0_id")).isZero();
    }

    @Test
    void usesServerOutputAndQuotesMariaDbGeneratedColumns() {
        var sql = "INSERT INTO posts (id, body) VALUES ($1, $2)";
        assertThat(GeneratedValues.plan(sql, List.of("id"), ProviderDatabase.SQL_SERVER).readback())
                .isEqualTo("SELECT [id] FROM posts WHERE id=$1");
        assertThat(GeneratedValues.plan("INSERT INTO posts (body) VALUES ($1)", List.of("id"), ProviderDatabase.SQL_SERVER).statement())
                .isEqualTo("INSERT INTO posts (body) OUTPUT INSERTED.[id] VALUES ($1)");
        assertThat(GeneratedValues.plan(sql, List.of("id"), ProviderDatabase.MARIADB).statement())
                .endsWith(" RETURNING `id`");
        assertThatThrownBy(() -> GeneratedValues.plan("INSERT INTO posts (body) VALUES ($1)", List.of("id"), ProviderDatabase.ORACLE))
                .isInstanceOf(UnsupportedOperationException.class);
    }

    @Test
    void readsTheInsertedRowOnItsOwningTransactionAndRollsBackMissingResults() {
        for (var engine : List.of(ProviderDatabase.ORACLE, ProviderDatabase.MYSQL, ProviderDatabase.SQL_SERVER)) {
            var session = new RecordingSession();
            session.result = new QueryResult(List.of("id"), List.of(List.of(23L)), 1);
            var connection = new ProviderConnection(session, engine);
            var plan = GeneratedValues.plan("INSERT INTO posts (body,id) VALUES ($2,$1)", List.of("id"), engine);
            var parameters = List.of(new Parameter(23L, Long.class), new Parameter("post", String.class));
            assertThat(plan.execute(connection, parameters).block().rows()).isEqualTo(List.of(List.of(23L)));
            assertThat(session.operations).containsExactly("begin", plan.statement(), plan.readback(), "commit");
            assertThat(session.binds.getLast()).isEqualTo(List.of(parameters.getFirst()));
            session.operations.clear();
            session.result = new QueryResult(List.of("id"), List.of(), 1);
            assertThatThrownBy(() -> plan.execute(connection, parameters).block()).hasMessageContaining("readback");
            assertThat(session.operations).containsExactly("begin", plan.statement(), plan.readback(), "rollback");
            session.operations.clear();
            Mono.from(connection.beginTransaction()).block();
            assertThatThrownBy(() -> plan.execute(connection, parameters).block()).hasMessageContaining("readback");
            assertThat(session.operations).containsExactly("begin", plan.statement(), plan.readback());
            Mono.from(connection.rollbackTransaction()).block();
        }
    }

    @Test
    void requestsAllGeneratedColumnsWhenNoColumnNamesAreProvided() {
        var session = new RecordingSession();
        session.result = new QueryResult(List.of("id"), List.of(List.of(42L)), 1);
        var connection = new ProviderConnection(session, ProviderDatabase.POSTGRESQL);

        var id = Flux.from(connection.createStatement("INSERT INTO fixture DEFAULT VALUES;")
                .returnGeneratedValues().execute())
                .concatMap(result -> result.map((row, metadata) -> row.get("id", Long.class)))
                .blockFirst();

        assertThat(id).isEqualTo(42L);
        assertThat(session.operations).containsExactly("INSERT INTO fixture DEFAULT VALUES RETURNING *");
    }

    @Test
    void snapshotsBoundArgumentsWhenReusingAStatementBatch() {
        var session = new RecordingSession();
        var connection = new ProviderConnection(session, ProviderDatabase.POSTGRESQL);
        var statement = connection.createStatement("INSERT INTO fixture (id) VALUES ($1)");
        statement.bind(0, 11).add();
        statement.bind("$1", 22).add();
        statement.bind(0, 33);

        assertThat(Flux.from(statement.execute()).count().block()).isEqualTo(3L);
        assertThat(session.operations).containsExactly("INSERT INTO fixture (id) VALUES ($1)",
                "INSERT INTO fixture (id) VALUES ($1)", "INSERT INTO fixture (id) VALUES ($1)");
        assertThat(session.binds).containsExactly(List.of(new Parameter(11, Integer.class)),
                List.of(new Parameter(22, Integer.class)), List.of(new Parameter(33, Integer.class)));
    }

    @Test
    void transfersGeneratedColumnsAndNullsWithResultMetadata() {
        var session = new RecordingSession();
        session.result = new QueryResult(List.of("Id", "optional"),
                List.of(Arrays.asList(42L, null)), 1);
        var statement = new ProviderConnection(session, ProviderDatabase.POSTGRESQL)
                .createStatement("INSERT INTO fixture (optional) VALUES ($1);")
                .bindNull("$1", String.class).returnGeneratedValues("\"Id\"", "optional");

        var row = Flux.from(statement.execute()).concatMap(result -> result.map((data, metadata) -> {
            assertThat(metadata.getColumnMetadata("id").getName()).isEqualTo("Id");
            assertThat(metadata.getColumnMetadata("optional").getJavaType()).isEqualTo(Object.class);
            assertThat(metadata.getColumnMetadatas()).hasSize(2);
            assertThat(data.get("optional", String.class)).isNull();
            return data.get("ID", Integer.class);
        })).blockFirst();

        assertThat(row).isEqualTo(42);
        assertThat(session.operations).containsExactly("INSERT INTO fixture (optional) VALUES ($1) RETURNING \"Id\", \"optional\"");
        assertThat(session.binds).hasSize(1).first().isEqualTo(List.of(new Parameter(null, String.class)));
    }

    @Test
    void serializesTransactionOperationsAndPreservesUpdateCounts() {
        var session = new RecordingSession();
        session.result = new QueryResult(List.of(), List.of(), 2);
        var connection = new ProviderConnection(session, ProviderDatabase.POSTGRESQL);
        Mono.from(connection.setTransactionIsolationLevel(IsolationLevel.SERIALIZABLE)).block();
        Mono.from(connection.beginTransaction()).block();
        assertThat(connection.isAutoCommit()).isFalse();
        Mono.from(connection.createSavepoint("a\"b")).block();
        var stmt = connection.createStatement("UPDATE fixture SET id = $1")
                .bind(0, 1).add().bind("$1", 2);
        var updates = Flux.from(stmt.execute()).concatMap(result -> result.getRowsUpdated()).collectList().block();
        Mono.from(connection.rollbackTransactionToSavepoint("a\"b")).block();
        Mono.from(connection.releaseSavepoint("a\"b")).block();
        Mono.from(connection.setStatementTimeout(Duration.ofSeconds(1))).block();
        Mono.from(connection.commitTransaction()).block();
        assertThat(connection.isAutoCommit()).isTrue();
        assertThat(Mono.from(connection.validate(ValidationDepth.LOCAL)).block()).isTrue();
        Mono.from(connection.close()).block();
        assertThat(Mono.from(connection.validate(ValidationDepth.LOCAL)).block()).isFalse();
        assertThat(updates).containsExactly(2L, 2L);
        assertThat(session.operations).containsExactly("begin", "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE",
                "SAVEPOINT \"a\"\"b\"", "UPDATE fixture SET id = $1", "UPDATE fixture SET id = $1",
                "ROLLBACK TO SAVEPOINT \"a\"\"b\"", "RELEASE SAVEPOINT \"a\"\"b\"",
                "SET LOCAL statement_timeout = 1000", "commit", "close");
    }

    @Test
    void closeWaitsForCancelledInFlightStatement() {
        var session = new RecordingSession();
        var pending = new CompletableFuture<QueryResult>();
        session.pending = pending;
        var connection = new ProviderConnection(session, ProviderDatabase.POSTGRESQL);
        var statement = Mono.from(connection.createStatement("SELECT 1").execute()).subscribe();
        statement.dispose();
        var closed = Mono.from(connection.close()).toFuture();

        assertThat(closed).isNotDone();
        assertThat(session.operations).containsExactly("SELECT 1");
        assertThat(pending).isNotCancelled();
        pending.complete(session.result);
        assertThat(closed).isCompleted();
        assertThat(session.operations).containsExactly("SELECT 1", "close");
    }

    @Test
    void closesProviderSessionAcquiredAfterCancellation() {
        var session = new RecordingSession();
        var pending = new CompletableFuture<AsyncSqlProvider.Session>();
        var factory = new ProviderConnectionFactory(new AsyncSqlProvider() {
            @Override
            public CompletionStage<Session> acquire() {
                return pending;
            }

            @Override
            public void close() {
            }
        }, ProviderDatabase.POSTGRESQL);
        var subscriber = factory.create().subscribe();
        subscriber.dispose();
        pending.complete(session);
        assertThat(session.operations).containsExactly("close");
    }

    @Test
    void propagatesSqlstateAndAllowsRollbackAfterFailure() {
        var session = new RecordingSession();
        var connection = new ProviderConnection(session, ProviderDatabase.POSTGRESQL);
        Mono.from(connection.setAutoCommit(false)).block();
        session.pending = CompletableFuture.failedFuture(new SqlFailure("23505", "duplicate", null));
        assertThatThrownBy(() -> Mono.from(connection.createStatement("INSERT INTO fixture DEFAULT VALUES")
                .execute()).block()).isInstanceOfSatisfying(R2dbcDataIntegrityViolationException.class,
                        error -> assertThat(error.getSqlState()).isEqualTo("23505"));
        Mono.from(connection.rollbackTransaction()).block();
        Mono.from(connection.close()).block();
        assertThat(session.operations).containsExactly("begin", "INSERT INTO fixture DEFAULT VALUES", "rollback", "close");
    }

    @Test
    void keepsMaterializedReadOptionsAndSupportsValidationAndBatching() {
        var session = new RecordingSession();
        var connection = new ProviderConnection(session, ProviderDatabase.POSTGRESQL);
        var options = new TransactionDefinition() {
            @Override
            @SuppressWarnings("unchecked")
            public <T> T getAttribute(Option<T> option) {
                if (option.equals(ISOLATION_LEVEL)) return (T) IsolationLevel.SERIALIZABLE;
                if (option.equals(READ_ONLY)) return (T) Boolean.TRUE;
                if (option.equals(LOCK_WAIT_TIMEOUT)) return (T) Duration.ofMillis(120);
                return null;
            }
        };

        assertThat(connection.getMetadata().getDatabaseProductName()).isEqualTo("PostgreSQL");
        Mono.from(connection.setAutoCommit(true)).block();
        assertThat(Mono.from(connection.validate(ValidationDepth.REMOTE)).block()).isTrue();
        Mono.from(connection.beginTransaction(options)).block();
        Mono.from(connection.setAutoCommit(false)).block();
        Mono.from(connection.setLockWaitTimeout(Duration.ofMillis(300))).block();
        assertThatThrownBy(() -> Mono.from(connection.setStatementTimeout(Duration.ofMillis(-1))).block())
                .isInstanceOf(IllegalArgumentException.class);
        var result = Flux.from(connection.createBatch().add("SELECT 1").add("SELECT 2").execute())
                .concatMap(query -> query.filter(Result.RowSegment.class::isInstance).flatMap(segment ->
                        Mono.just(((Result.RowSegment) segment).row().get(0, Integer.class))))
                .collectList().block();
        Mono.from(connection.setAutoCommit(true)).block();

        assertThat(result).containsExactly(1, 1);
        assertThat(session.operations).containsExactly("SELECT 1", "begin",
                "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE READ ONLY", "SET LOCAL lock_timeout = 120",
                "SET LOCAL lock_timeout = 300", "SELECT 1", "SELECT 2", "commit");
    }

    @Test
    void rejectsIncompleteBindingsAndOperationsAfterClose() {
        var connection = new ProviderConnection(new RecordingSession(), ProviderDatabase.POSTGRESQL);
        var statement = connection.createStatement("SELECT $1").fetchSize(3);
        assertThatThrownBy(() -> statement.bind("wrong", 1)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> statement.bind(-1, 1)).isInstanceOf(IndexOutOfBoundsException.class);
        assertThatThrownBy(() -> statement.fetchSize(-1)).isInstanceOf(IllegalArgumentException.class);
        statement.bind(1, Parameters.in(5));
        assertThatThrownBy(statement::execute).hasMessageContaining("unbound parameter");
        assertThatThrownBy(() -> Mono.from(connection.setStatementTimeout(Duration.ZERO)).block())
                .isInstanceOf(UnsupportedOperationException.class);
        Mono.from(connection.close()).block();
        assertThatThrownBy(() -> Mono.from(connection.createStatement("SELECT 1").execute()).block())
                .hasMessage("SQL connection is closed");
        assertThat(Mono.from(connection.validate(ValidationDepth.REMOTE)).block()).isFalse();
    }

    private static final class RecordingSession implements AsyncSqlProvider.Session {
        final List<String> operations = new ArrayList<>();
        final List<List<Parameter>> binds = new ArrayList<>();
        QueryResult result = new QueryResult(List.of("n"), List.of(List.of(1)), 0);
        CompletableFuture<QueryResult> pending;

        @Override
        public CompletionStage<Void> begin() {
            return add("begin");
        }

        @Override
        public CompletionStage<Void> commit() {
            return add("commit");
        }

        @Override
        public CompletionStage<Void> rollback() {
            return add("rollback");
        }

        @Override
        public CompletionStage<Void> close() {
            return add("close");
        }

        @Override
        public CompletionStage<QueryResult> execute(String sql, List<Parameter> parameters) {
            operations.add(sql);
            binds.add(parameters);
            return pending == null ? CompletableFuture.completedFuture(result) : pending;
        }

        private CompletionStage<Void> add(String event) {
            operations.add(event);
            return CompletableFuture.completedFuture(null);
        }
    }
}
