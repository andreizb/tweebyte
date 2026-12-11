package ro.tweebyte.persistence.spring;

import java.util.ArrayList;
import java.util.List;
import java.util.NavigableMap;
import java.util.Objects;
import java.util.TreeMap;

import io.r2dbc.spi.Result;
import io.r2dbc.spi.Statement;
import reactor.core.publisher.Flux;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;

final class ProviderStatement implements Statement {
    private final ProviderConnection connection;
    private final String sql;
    private final List<List<Parameter>> batch = new ArrayList<>();
    private final NavigableMap<Integer, Parameter> bindings = new TreeMap<>();
    private List<String> generated = List.of();

    ProviderStatement(ProviderConnection connection, String sql) {
        this.connection = connection;
        this.sql = Objects.requireNonNull(sql);
    }

    @Override
    public Statement bind(int index, Object value) {
        Objects.requireNonNull(value, "Use bindNull for null parameters");
        if (value instanceof io.r2dbc.spi.Parameter parameter) {
            return put(index, new Parameter(parameter.getValue(), parameter.getType().getJavaType()));
        }
        return put(index, new Parameter(value, value.getClass()));
    }

    @Override
    public Statement bind(String name, Object value) {
        return bind(indexOf(name), value);
    }

    @Override
    public Statement bindNull(int index, Class<?> type) {
        return put(index, new Parameter(null, Objects.requireNonNull(type)));
    }

    @Override
    public Statement bindNull(String name, Class<?> type) {
        return bindNull(indexOf(name), type);
    }

    private Statement put(int index, Parameter parameter) {
        if (index < 0) {
            throw new IndexOutOfBoundsException(index);
        }
        bindings.put(index, parameter);
        return this;
    }

    private static int indexOf(String name) {
        if (!name.startsWith("$")) {
            throw new IllegalArgumentException("Expected PostgreSQL positional bind identifier");
        }
        return Integer.parseInt(name.substring(1)) - 1;
    }

    @Override
    public Statement add() {
        batch.add(snapshot());
        bindings.clear();
        return this;
    }

    @Override
    public Statement returnGeneratedValues(String... columns) {
        generated = columns.length == 0 ? List.of("*")
                : java.util.Arrays.stream(columns).map(ProviderConnection::identifier).toList();
        return this;
    }

    @Override
    public Statement fetchSize(int rows) {
        if (rows < 0) {
            throw new IllegalArgumentException("Fetch size must not be negative");
        }
        // Providers expose a materialized query result.
        return this;
    }

    @Override
    public Flux<? extends Result> execute() {
        var parameters = new ArrayList<>(batch);
        if (!bindings.isEmpty() || parameters.isEmpty()) {
            parameters.add(snapshot());
        }
        String query = generated.isEmpty() ? sql : sql.stripTrailing().replaceFirst(";$", "")
                + " RETURNING " + String.join(", ", generated);
        return Flux.fromIterable(parameters)
                .concatMap(values -> connection.execute(query, values))
                .map(ProviderResult::of);
    }

    private List<Parameter> snapshot() {
        if (!bindings.isEmpty() && bindings.lastKey() != bindings.size() - 1) {
            throw new IllegalStateException("PostgreSQL statement has an unbound parameter");
        }
        return List.copyOf(bindings.values());
    }
}
