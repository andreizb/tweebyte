package ro.tweebyte.persistence.hibernate;

import java.io.StringReader;
import java.sql.Blob;
import java.sql.Clob;
import java.sql.SQLException;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Function;
import java.util.function.Supplier;

import io.smallrye.mutiny.Uni;
import jakarta.persistence.EntityManagerFactory;
import jakarta.persistence.Tuple;
import jakarta.persistence.TupleElement;
import org.hibernate.JDBCException;
import org.hibernate.engine.jdbc.BlobImplementer;
import org.hibernate.engine.jdbc.ClobImplementer;
import org.hibernate.engine.jdbc.internal.ArrayBackedBinaryStream;
import org.hibernate.engine.jdbc.proxy.WrappedBlob;
import org.hibernate.engine.jdbc.proxy.WrappedClob;
import org.hibernate.engine.spi.SessionFactoryImplementor;
import org.hibernate.reactive.mutiny.Mutiny;
import org.hibernate.reactive.provider.ReactivePersistenceProvider;
import org.hibernate.reactive.stage.Stage;
import org.hibernate.reactive.vertx.VertxInstance;
import io.vertx.core.Context;
import io.vertx.core.json.JsonArray;
import io.vertx.core.json.JsonObject;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlFailure;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Hibernate Reactive native-SQL provider. The Stage and Mutiny profiles have separate session paths. */
public final class HibernateProvider implements AsyncSqlProvider {
	private final boolean stage;
	private final boolean postgres;
	private final String isolation;
	private final EntityManagerFactory entityManagerFactory;
	private final Stage.SessionFactory stageFactory;
	private final Mutiny.SessionFactory mutinyFactory;
	private final Context context;
	private final AtomicBoolean closed = new AtomicBoolean();

	public static AsyncSqlProvider open(SqlSettings settings, boolean stage) {
		return new HibernateProvider(settings, stage);
	}

	private HibernateProvider(SqlSettings settings, boolean stage) {
		this.stage = stage;
		this.isolation = settings.isolation();
		this.postgres = "postgresql".equals(settings.uri().getScheme());
		Map<String, Object> properties = new HashMap<>();
		NativePoolConfiguration.configureConnection(properties, settings);
		properties.put("jakarta.persistence.jdbc.user", settings.username());
		properties.put("jakarta.persistence.jdbc.password", settings.password());
		properties.put("hibernate.connection.pool_size", settings.maxPoolSize());
		properties.put("hibernate.show_sql", false);
		EntityManagerFactory factory = Objects.requireNonNull(new ReactivePersistenceProvider()
			.createEntityManagerFactory("tweebyte-hibernate-reactive", properties),
			"Hibernate Reactive persistence unit is unavailable");
		try {
			this.context = factory.unwrap(SessionFactoryImplementor.class).getServiceRegistry()
				.requireService(VertxInstance.class).getVertx().getOrCreateContext();
			this.stageFactory = stage ? factory.unwrap(Stage.SessionFactory.class) : null;
			this.mutinyFactory = stage ? null : factory.unwrap(Mutiny.SessionFactory.class);
			this.entityManagerFactory = factory;
		}
		catch (RuntimeException | Error failure) {
			try {
				factory.close();
			}
			catch (RuntimeException cleanupFailure) {
				failure.addSuppressed(cleanupFailure);
			}
			throw failure;
		}
	}

	@Override
	public String configuredIsolation() {
		return this.isolation;
	}

	@Override
	public CompletionStage<AsyncSqlProvider.Session> acquire() {
		if (this.closed.get()) {
			return CompletableFuture.failedFuture(new IllegalStateException("Hibernate Reactive provider is closed"));
		}
		return onContext(() -> this.stage
			? this.stageFactory.openSession().thenApply(session -> (AsyncSqlProvider.Session) new StageSession(session, this.context))
			: this.mutinyFactory.openSession().subscribeAsCompletionStage()
				.thenApply(session -> (AsyncSqlProvider.Session) new MutinySession(session, this.context)));
	}

	/** Each mapped request owns a new session from the same native pool as service SQL. */
	public <T> Uni<T> mappedSession(boolean write, Function<Stage.Session, CompletionStage<T>> stageWork,
			Function<Mutiny.Session, Uni<T>> mutinyWork) {
		java.util.concurrent.Executor loop = task -> this.context.runOnContext(ignored -> task.run());
		return Uni.createFrom().deferred(() -> {
			if (this.stage) {
				return Uni.createFrom().completionStage(this.stageFactory::openSession).flatMap(session ->
					Uni.createFrom().completionStage(() -> write ? session.withTransaction(tx -> stageWork.apply(session))
						: stageWork.apply(session))
						.onTermination().call(() -> Uni.createFrom().completionStage(session::close).runSubscriptionOn(loop)));
			}
			return this.mutinyFactory.openSession().flatMap(session -> Uni.createFrom().deferred(() ->
				write ? session.withTransaction(tx -> mutinyWork.apply(session)) : mutinyWork.apply(session))
				.onTermination().call(() -> Uni.createFrom().deferred(session::close).runSubscriptionOn(loop)));
		}).runSubscriptionOn(loop);
	}

	@Override
	public void close() {
		if (this.closed.compareAndSet(false, true)) {
			this.entityManagerFactory.close();
		}
	}

	private <T> CompletionStage<T> onContext(Supplier<CompletionStage<T>> operation) {
		return onContext(this.context, operation);
	}

	private static <T> CompletionStage<T> onContext(Context context, Supplier<CompletionStage<T>> operation) {
		CompletableFuture<T> result = new CompletableFuture<>();
		context.runOnContext(ignored -> {
			try {
				operation.get().whenComplete((value, failure) -> {
					if (failure == null) result.complete(value);
					else result.completeExceptionally(sqlFailure(failure));
				});
			}
			catch (Throwable failure) {
				result.completeExceptionally(sqlFailure(failure));
			}
		});
		return result;
	}

	private final class StageSession implements AsyncSqlProvider.Session {
		private final Stage.Session session;
		private final Context context;
		private Mailbox mailbox;
		private CompletionStage<Void> transactionCompletion;
		private boolean transactionStarted;
		private boolean sessionClosed;

		private StageSession(Stage.Session session, Context context) {
			this.session = session;
			this.context = context;
			this.mailbox = new Mailbox(context);
		}

		@Override public CompletionStage<Void> begin() {
			CompletableFuture<Void> begun = new CompletableFuture<>();
			return onContext(this.context, () -> {
				if (this.transactionStarted) return CompletableFuture.failedFuture(new IllegalStateException("Transaction already started"));
				this.transactionStarted = true;
				this.transactionCompletion = this.session.withTransaction(tx -> {
					this.mailbox.rollback = tx::markForRollback;
					begun.complete(null);
					return this.mailbox.drain();
				}).whenComplete((ignored, failure) -> {
					if (failure != null) {
						Throwable mapped = sqlFailure(failure);
						begun.completeExceptionally(mapped);
						this.mailbox.fail(mapped);
					}
				});
				return begun;
			});
		}

		@Override public CompletionStage<Void> commit() { return finish(false); }
		@Override public CompletionStage<Void> rollback() { return finish(true); }
		private CompletionStage<Void> finish(boolean rollback) {
			if (!this.transactionStarted) return CompletableFuture.failedFuture(new IllegalStateException("No transaction is active"));
			return this.mailbox.finish(rollback).thenCompose(ignored -> this.transactionCompletion)
				.thenRun(() -> {
					this.transactionStarted = false;
					this.mailbox = new Mailbox(this.context);
				})
				.exceptionallyCompose(failure -> CompletableFuture.failedFuture(sqlFailure(failure)));
		}

		@Override public CompletionStage<Void> close() {
			CompletionStage<Void> settle = this.transactionStarted && this.transactionCompletion != null && !this.transactionCompletion.toCompletableFuture().isDone()
				? finish(true) : CompletableFuture.completedFuture(null);
			return settle.handle((ignored, failure) -> null).thenCompose(ignored -> onContext(this.context, () -> {
				if (this.sessionClosed) return CompletableFuture.completedFuture(null);
				this.sessionClosed = true;
				return this.session.close();
			}));
		}

		@Override public CompletionStage<AsyncSqlProvider.QueryResult> execute(String sql, List<AsyncSqlProvider.Parameter> parameters) {
			if (!this.transactionStarted) return onContext(this.context, () -> executeStage(this.session, sql, parameters));
			return this.mailbox.execute(() -> executeStage(this.session, sql, parameters));
		}
	}

	private final class MutinySession implements AsyncSqlProvider.Session {
		private final Mutiny.Session session;
		private final Context context;
		private Mailbox mailbox;
		private CompletionStage<Void> transactionCompletion;
		private boolean transactionStarted;
		private boolean sessionClosed;

		private MutinySession(Mutiny.Session session, Context context) {
			this.session = session;
			this.context = context;
			this.mailbox = new Mailbox(context);
		}

		@Override public CompletionStage<Void> begin() {
			CompletableFuture<Void> begun = new CompletableFuture<>();
			return onContext(this.context, () -> {
				if (this.transactionStarted) return CompletableFuture.failedFuture(new IllegalStateException("Transaction already started"));
				this.transactionStarted = true;
				this.transactionCompletion = this.session.withTransaction(tx -> {
					this.mailbox.rollback = tx::markForRollback;
					begun.complete(null);
					return io.smallrye.mutiny.Uni.createFrom().completionStage(this.mailbox.drain());
				}).subscribeAsCompletionStage();
				this.transactionCompletion.whenComplete((ignored, failure) -> {
					if (failure != null) {
						Throwable mapped = sqlFailure(failure);
						begun.completeExceptionally(mapped);
						this.mailbox.fail(mapped);
					}
				});
				return begun;
			});
		}

		@Override public CompletionStage<Void> commit() { return finish(false); }
		@Override public CompletionStage<Void> rollback() { return finish(true); }
		private CompletionStage<Void> finish(boolean rollback) {
			if (!this.transactionStarted) return CompletableFuture.failedFuture(new IllegalStateException("No transaction is active"));
			return this.mailbox.finish(rollback).thenCompose(ignored -> this.transactionCompletion)
				.thenRun(() -> {
					this.transactionStarted = false;
					this.mailbox = new Mailbox(this.context);
				})
				.exceptionallyCompose(failure -> CompletableFuture.failedFuture(sqlFailure(failure)));
		}

		@Override public CompletionStage<Void> close() {
			CompletionStage<Void> settle = this.transactionStarted && this.transactionCompletion != null && !this.transactionCompletion.toCompletableFuture().isDone()
				? finish(true) : CompletableFuture.completedFuture(null);
			return settle.handle((ignored, failure) -> null).thenCompose(ignored -> onContext(this.context, () -> {
				if (this.sessionClosed) return CompletableFuture.completedFuture(null);
				this.sessionClosed = true;
				return this.session.close().subscribeAsCompletionStage();
			}));
		}

		@Override public CompletionStage<AsyncSqlProvider.QueryResult> execute(String sql, List<AsyncSqlProvider.Parameter> parameters) {
			if (!this.transactionStarted) return onContext(this.context, () -> executeMutiny(this.session, sql, parameters));
			return this.mailbox.execute(() -> executeMutiny(this.session, sql, parameters));
		}
	}

	/** The active withTransaction callback owns and serially drains all statements for one SPI session. */
	private final class Mailbox {
		private final Context context;
		private final ConcurrentLinkedQueue<Command> commands = new ConcurrentLinkedQueue<>();
		private CompletableFuture<Command> waiter;
		private Runnable rollback = () -> {};
		private Mailbox(Context context) { this.context = context; }

		private CompletionStage<AsyncSqlProvider.QueryResult> execute(Supplier<CompletionStage<AsyncSqlProvider.QueryResult>> work) {
			CompletableFuture<AsyncSqlProvider.QueryResult> result = new CompletableFuture<>();
			this.offer(new Command(work, result, false, false));
			return result;
		}

		private CompletionStage<Void> finish(boolean rollback) {
			CompletableFuture<Void> result = new CompletableFuture<>();
			this.offer(new Command(null, result, true, rollback));
			return result;
		}

		private void offer(Command command) {
			this.commands.add(command);
			this.context.runOnContext(ignored -> wake());
		}

		private CompletionStage<Void> drain() {
			CompletableFuture<Void> drained = new CompletableFuture<>();
			this.context.runOnContext(ignored -> drainNext(drained));
			return drained;
		}

		/** All queue transitions and native session calls execute on the captured owning Context. */
		private void drainNext(CompletableFuture<Void> drained) {
			Command command = this.commands.poll();
			if (command == null) {
				this.waiter = new CompletableFuture<>();
				this.waiter.whenComplete((nextCommand, failure) -> this.context.runOnContext(ignored -> {
					if (failure != null) drained.completeExceptionally(failure);
					else process(nextCommand, drained);
				}));
				return;
			}
			process(command, drained);
		}

		private void process(Command command, CompletableFuture<Void> drained) {
			if (command.terminal) {
				if (command.rollback) rollback.run();
				command.result.complete(null);
				drained.complete(null);
				return;
			}
			CompletionStage<AsyncSqlProvider.QueryResult> running;
			try { running = command.work.get(); }
			catch (Throwable failure) { running = CompletableFuture.failedFuture(failure); }
			running.whenComplete((value, failure) -> this.context.runOnContext(ignored -> {
				if (failure != null) {
					Throwable mapped = sqlFailure(failure);
					command.result.completeExceptionally(mapped);
					drained.completeExceptionally(mapped);
				}
				else {
					complete(command.result, value);
					drainNext(drained);
				}
			}));
		}

		private void wake() {
			if (this.waiter != null) {
				Command command = this.commands.poll();
				if (command != null) {
					CompletableFuture<Command> current = this.waiter;
					this.waiter = null;
					current.complete(command);
				}
			}
		}

		private void fail(Throwable failure) {
			this.context.runOnContext(ignored -> {
				Command command;
				while ((command = this.commands.poll()) != null) command.result.completeExceptionally(failure);
				if (this.waiter != null) {
					CompletableFuture<Command> current = this.waiter;
					this.waiter = null;
					current.completeExceptionally(failure);
				}
			});
		}
	}

	private record Command(Supplier<CompletionStage<AsyncSqlProvider.QueryResult>> work,
		CompletableFuture<?> result, boolean terminal, boolean rollback) {}
	private CompletionStage<AsyncSqlProvider.QueryResult> executeStage(Stage.Session session, String sql,
		List<AsyncSqlProvider.Parameter> parameters) {
		NativeSql.BoundSql bound = NativeSql.bind(sql, parameters, this.postgres);
		if (NativeSql.returnsRows(sql)) {
			Stage.SelectionQuery<Tuple> query = session.createNativeQuery(bound.sql(), Tuple.class);
			bind(query, bound.parameters());
			return query.getResultList().thenApply(HibernateProvider::queryResult);
		}
		Stage.MutationQuery query = session.createNativeMutationQuery(bound.sql());
		bind(query, bound.parameters());
		return query.executeUpdate().thenApply(count -> new AsyncSqlProvider.QueryResult(List.of(), List.of(), count));
	}

	private CompletionStage<AsyncSqlProvider.QueryResult> executeMutiny(Mutiny.Session session, String sql,
		List<AsyncSqlProvider.Parameter> parameters) {
		NativeSql.BoundSql bound = NativeSql.bind(sql, parameters, this.postgres);
		if (NativeSql.returnsRows(sql)) {
			Mutiny.SelectionQuery<Tuple> query = session.createNativeQuery(bound.sql(), Tuple.class);
			bind(query, bound.parameters());
			return query.getResultList().subscribeAsCompletionStage()
				.thenApply(HibernateProvider::queryResult);
		}
		Mutiny.MutationQuery query = session.createNativeMutationQuery(bound.sql());
		bind(query, bound.parameters());
		return query.executeUpdate().subscribeAsCompletionStage()
			.thenApply(count -> new AsyncSqlProvider.QueryResult(List.of(), List.of(), count));
	}

	private static void bind(Stage.SelectionQuery<?> query, List<AsyncSqlProvider.Parameter> parameters) {
		for (int index = 0; index < parameters.size(); index++) {
			query.setParameter(index + 1, parameters.get(index).value());
		}
	}

	private static void bind(Mutiny.SelectionQuery<?> query, List<AsyncSqlProvider.Parameter> parameters) {
		for (int index = 0; index < parameters.size(); index++) query.setParameter(index + 1, parameters.get(index).value());
	}

	private static void bind(Stage.MutationQuery query, List<AsyncSqlProvider.Parameter> parameters) {
		for (int index = 0; index < parameters.size(); index++) query.setParameter(index + 1, parameters.get(index).value());
	}

	private static void bind(Mutiny.MutationQuery query, List<AsyncSqlProvider.Parameter> parameters) {
		for (int index = 0; index < parameters.size(); index++) query.setParameter(index + 1, parameters.get(index).value());
	}

	private static AsyncSqlProvider.QueryResult queryResult(List<Tuple> rows) {
		List<String> columns = rows.isEmpty() ? List.of()
			: rows.getFirst().getElements().stream().map(TupleElement::getAlias).toList();
		List<List<Object>> values = rows.stream()
			.map(row -> Arrays.stream(row.toArray()).map(HibernateProvider::columnValue).toList())
			.toList();
		return new AsyncSqlProvider.QueryResult(columns, values, rows.size());
	}

	/** Normalize the native client's materialized JSON and LOB values for the service column codecs. */
	static Object columnValue(Object raw) {
		if (raw instanceof JsonArray array) return array.encode();
		if (raw instanceof JsonObject object) return object.encode();
		Object value = raw;
		if (value instanceof WrappedBlob blob) value = blob.getWrappedBlob();
		if (value instanceof WrappedClob clob) value = clob.getWrappedClob();
		if (value instanceof BlobImplementer blob) {
			try {
				if (blob.getUnderlyingStream() instanceof ArrayBackedBinaryStream bytes) return bytes.getBytes();
			}
			catch (SQLException error) {
				throw new SqlFailure(error.getSQLState(), "Cannot access the materialized binary value", error);
			}
		}
		if (value instanceof ClobImplementer clob) {
			var text = clob.getUnderlyingStream();
			if (text.asReader() instanceof StringReader) return text.asString();
		}
		if (value instanceof Blob || value instanceof Clob) {
			throw new IllegalArgumentException("The native client supplied a streaming JDBC LOB on a reactive session");
		}
		return value;
	}

	@SuppressWarnings("unchecked")
	private static void complete(CompletableFuture<?> future, Object value) {
		((CompletableFuture<Object>) future).complete(value);
	}

	private static SqlFailure sqlFailure(Throwable failure) {
		Throwable cause = failure;
		while (cause instanceof CompletionException && cause.getCause() != null) cause = cause.getCause();
		String sqlState = null;
		for (Throwable current = cause; current != null; current = current.getCause()) {
			if (current instanceof JDBCException jdbc && jdbc.getSQLState() != null) {
				sqlState = jdbc.getSQLState();
				break;
			}
			if (current instanceof SQLException sql && sql.getSQLState() != null) {
				sqlState = sql.getSQLState();
				break;
			}
		}
		return new SqlFailure(sqlState, cause.getMessage(), cause);
	}

}
