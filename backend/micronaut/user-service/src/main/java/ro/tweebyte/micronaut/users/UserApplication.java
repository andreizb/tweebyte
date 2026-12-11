/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.micronaut.users;

import java.util.Map;

import io.micronaut.runtime.Micronaut;

public final class UserApplication {
    private UserApplication() {}

    public static void main(String[] args) {
        Micronaut.build(args).mainClass(UserApplication.class).properties(configuration()).start();
    }

    static Map<String, Object> configuration() {
        String engine = java.util.Objects.requireNonNull(System.getenv("TWEEBYTE_DATABASE_ENGINE"), "Missing TWEEBYTE_DATABASE_ENGINE");
        String dialect = switch (engine) {
            case "postgresql" -> "POSTGRES";
            case "mysql", "mariadb" -> "MYSQL";
            case "sqlserver" -> "SQL_SERVER";
            case "oracle" -> "ORACLE";
            default -> throw new IllegalArgumentException("Unknown service database engine");
        };
        return Map.of("tweebyte.repository-dialect", dialect, "r2dbc.datasources.default.dialect", dialect);
    }
}
