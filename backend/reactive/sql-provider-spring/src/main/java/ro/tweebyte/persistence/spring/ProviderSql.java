package ro.tweebyte.persistence.spring;

import java.util.LinkedHashMap;
import java.util.Map;

/** Translate the selected R2DBC dialect's bind markers to the provider's numbered parameter contract. */
record ProviderSql(String text, Map<String, Integer> named) {
    static ProviderSql parse(String sql, ProviderDatabase database) {
        if (database == ProviderDatabase.POSTGRESQL) return new ProviderSql(sql, Map.of());
        boolean positional = database == ProviderDatabase.MYSQL || database == ProviderDatabase.MARIADB;
        char prefix = database == ProviderDatabase.SQL_SERVER ? '@' : ':';
        var names = new LinkedHashMap<String, Integer>();
        var output = new StringBuilder(sql.length());
        int count = 0;
        for (int i = 0; i < sql.length();) {
            char c = sql.charAt(i);
            int next = i + 1;
            if (c == '\'' || c == '"' || c == '`' || (database == ProviderDatabase.SQL_SERVER && c == '[')) {
                char close = c == '[' ? ']' : c;
                while (next < sql.length()) {
                    char part = sql.charAt(next++);
                    if (part == close) {
                        if (next >= sql.length() || sql.charAt(next) != close) break;
                        next++;
                    } else if (positional && part == '\\' && next < sql.length()) {
                        next++;
                    }
                }
            } else if (sql.startsWith("--", i) || (positional && c == '#')) {
                int newline = sql.indexOf('\n', next);
                next = newline < 0 ? sql.length() : newline + 1;
            } else if (sql.startsWith("/*", i)) {
                int end = sql.indexOf("*/", i + 2);
                next = end < 0 ? sql.length() : end + 2;
            } else if (positional && c == '?') {
                output.append('$').append(++count);
                i = next;
                continue;
            } else if (!positional && c == prefix && (i == 0 || sql.charAt(i - 1) != prefix)
                    && next < sql.length() && Character.isLetter(sql.charAt(next))) {
                int start = next;
                while (next < sql.length() && (Character.isLetterOrDigit(sql.charAt(next)) || sql.charAt(next) == '_')) next++;
                String name = sql.substring(start, next);
                int number = names.computeIfAbsent(name, unused -> names.size() + 1);
                output.append('$').append(number);
                i = next;
                continue;
            }
            output.append(sql, i, next);
            i = next;
        }
        return new ProviderSql(output.toString(), Map.copyOf(names));
    }

    int indexOf(String identifier) {
        if (identifier.startsWith("$")) return Integer.parseInt(identifier.substring(1)) - 1;
        String name = identifier.startsWith("@") || identifier.startsWith(":") ? identifier.substring(1) : identifier;
        Integer number = named.get(name);
        if (number == null) throw new IllegalArgumentException("Unrecognized SQL bind identifier");
        return number - 1;
    }
}
