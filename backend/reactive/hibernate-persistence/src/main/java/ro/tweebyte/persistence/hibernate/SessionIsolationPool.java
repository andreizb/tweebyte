package ro.tweebyte.persistence.hibernate;

import java.sql.ResultSet;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.CompletionStage;

import org.hibernate.engine.jdbc.spi.SqlExceptionHelper;
import org.hibernate.reactive.pool.ReactiveConnection;
import org.hibernate.reactive.pool.impl.DefaultSqlClientPool;

/** Initializes the physical session before Hibernate starts a transaction or hands it to a caller. */
public final class SessionIsolationPool extends DefaultSqlClientPool {
	static final String SETTING = "tweebyte.sql.sessionIsolation";
	static final String SCHEMA = "tweebyte.sql.sessionSchema";
	private String initialization;
	private String schema;

	static String statement(String engine, String level) {
		boolean supported = switch (level) {
			case "READ COMMITTED", "SERIALIZABLE" -> true;
			case "READ UNCOMMITTED", "REPEATABLE READ" -> !"oracle".equals(engine);
			case "SNAPSHOT" -> "sqlserver".equals(engine);
			default -> false;
		};
		if (!supported) throw new IllegalArgumentException("Unsupported " + engine + " isolation: " + level);
		return switch (engine) {
			case "postgresql" -> "SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL " + level;
			case "mysql", "mariadb" -> "SET SESSION TRANSACTION ISOLATION LEVEL " + level;
			case "oracle" -> "ALTER SESSION SET ISOLATION_LEVEL = " + level;
			case "sqlserver" -> "SET TRANSACTION ISOLATION LEVEL " + level;
			default -> throw new IllegalArgumentException("Unsupported database: " + engine);
		};
	}

	@Override
	public void configure(Map<String, Object> settings) {
		super.configure(settings);
		this.initialization = (String) settings.get(SETTING);
		this.schema = (String) settings.get(SCHEMA);
	}

	@Override
	public CompletionStage<ReactiveConnection> getConnection() {
		return super.getConnection().thenCompose(this::initialize);
	}

	@Override
	public CompletionStage<ReactiveConnection> getConnection(SqlExceptionHelper helper) {
		return super.getConnection(helper).thenCompose(this::initialize);
	}

	private CompletionStage<ReactiveConnection> initialize(ReactiveConnection connection) {
		CompletionStage<Void> setup = this.schema == null ? CompletableFuture.completedFuture(null) : connection.executeUnprepared(this.schema);
		if (this.initialization != null) {
			setup = setup.thenCompose(ignored -> connection.executeUnprepared(this.initialization));
		}
		return setup.thenApply(ignored -> connection)
			.exceptionallyCompose(failure -> closeFailed(connection, failure));
	}

	@Override
	public CompletionStage<ResultSet> selectJdbcOutsideTransaction(String sql, Object[] parameters) {
		return getConnection().thenCompose(connection -> connection.selectJdbc(sql, parameters)
			.exceptionallyCompose(failure -> closeFailed(connection, failure))
			.thenCompose(rows -> connection.close().thenApply(ignored -> rows)));
	}

	private static <T> CompletionStage<T> closeFailed(ReactiveConnection connection, Throwable failure) {
		return connection.close().handle((ignored, closeFailure) -> {
			if (closeFailure != null && closeFailure != failure) failure.addSuppressed(closeFailure);
			throw new CompletionException(failure);
		});
	}
}
