package ro.tweebyte.persistence.spring;

import java.util.Arrays;
import java.util.List;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;

/** Native returned columns or transactional readback for the application's assigned-key inserts. */
record GeneratedValues(String statement, String readback, int keyIndex) {
    private static final String NAME = "(?:[A-Za-z_][A-Za-z0-9_$#]*|\"[A-Za-z_][A-Za-z0-9_$#]*\"|`[A-Za-z_][A-Za-z0-9_$#]*`|\\[[A-Za-z_][A-Za-z0-9_$#]*\\])";
    private static final Pattern INSERT = Pattern.compile("(?is)^\\s*INSERT\\s+INTO\\s+(" + NAME
            + "(?:\\." + NAME + ")?)\\s*\\(([^()]*)\\)\\s*(VALUES)\\s*\\(([^()]*)\\)\\s*$");
    private static final Pattern FIELD = Pattern.compile(NAME);
    private static final Pattern PARAMETER = Pattern.compile("\\$[1-9][0-9]*");

    static GeneratedValues plan(String sql, List<String> columns, ProviderDatabase engine) {
        if (columns.isEmpty()) return new GeneratedValues(sql, null, -1);
        String statement = sql.stripTrailing().replaceFirst(";$", "");
        var names = columns.stream().map(name -> column(name, engine)).toList();
        if (engine == ProviderDatabase.POSTGRESQL || engine == ProviderDatabase.MARIADB) {
            return new GeneratedValues(statement + " RETURNING " + String.join(", ", names), null, -1);
        }
        var insert = INSERT.matcher(statement);
        if (!insert.matches()) throw new UnsupportedOperationException("Generated values require a single bound INSERT");
        // SQL Server rejects direct OUTPUT for tables with an enabled trigger, including tweets.
        // Reading the assigned key on the same transaction also observes values produced by the trigger.
        List<String> fields = Arrays.stream(insert.group(2).split(",", -1)).map(String::strip).toList();
        String[] parameters = Arrays.stream(insert.group(4).split(",", -1)).map(String::strip).toArray(String[]::new);
        if (fields.size() != parameters.length || !fields.stream().allMatch(FIELD.asMatchPredicate())
                || !Arrays.stream(parameters).allMatch(PARAMETER.asMatchPredicate())) {
            throw new UnsupportedOperationException("Generated values require a single bound INSERT");
        }
        for (int i = 0; i < fields.size(); i++) {
            String key = fields.get(i);
            if (unquote(key).equalsIgnoreCase("id")) {
                String readback = "SELECT " + String.join(", ", names) + " FROM " + insert.group(1) + " WHERE " + key + "=$1";
                return new GeneratedValues(statement, readback, Integer.parseInt(parameters[i].substring(1)) - 1);
            }
        }
        if (engine == ProviderDatabase.SQL_SERVER) {
            String output = names.stream().map(name -> "INSERTED." + name).collect(Collectors.joining(", "));
            int beforeValues = insert.start(3);
            return new GeneratedValues(statement.substring(0, beforeValues) + "OUTPUT " + output + " "
                    + statement.substring(beforeValues), null, -1);
        }
        throw new UnsupportedOperationException("Generated values on " + engine.product + " require an assigned id");
    }

    private static String column(String name, ProviderDatabase engine) {
        if (name.equals("*")) return name;
        if (engine == ProviderDatabase.POSTGRESQL) return ProviderConnection.identifier(name);
        if (!name.matches(NAME)) throw new IllegalArgumentException("Expected a single generated column identifier");
        String raw = unquote(name);
        return switch (engine) {
            case MARIADB, MYSQL -> "`" + raw + "`";
            case SQL_SERVER -> "[" + raw + "]";
            case ORACLE -> name.startsWith("\"") ? name : raw;
            default -> throw new IllegalArgumentException("Unknown generated-column dialect");
        };
    }

    private static String unquote(String token) {
        char first = token.charAt(0);
        return first == '"' || first == '`' || first == '[' ? token.substring(1, token.length() - 1) : token;
    }

    Mono<QueryResult> execute(ProviderConnection connection, List<Parameter> parameters) {
        if (readback == null) return connection.execute(statement, parameters);
        Parameter key = parameters.get(keyIndex);
        if (key.value() == null) return Mono.error(new IllegalArgumentException("Assigned id must be present for readback"));
        return connection.insertAndRead(statement, parameters, readback, key);
    }
}
