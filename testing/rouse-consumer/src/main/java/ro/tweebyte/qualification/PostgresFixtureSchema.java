package ro.tweebyte.qualification;

import java.util.List;

/** Shared physical PostgreSQL schema for all public reference providers. */
public final class PostgresFixtureSchema {
    private PostgresFixtureSchema() {
    }

    public static List<String> createStatements() {
        return List.of(
                "CREATE TABLE IF NOT EXISTS rouse_fixture_posts ("
                        + "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
                        + "author TEXT NOT NULL, body TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE, "
                        + "created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())",
                "CREATE INDEX IF NOT EXISTS rouse_fixture_posts_author_created_idx "
                        + "ON rouse_fixture_posts(author, created_at DESC, id DESC)");
    }

    public static String resetStatement() {
        return "TRUNCATE TABLE rouse_fixture_posts RESTART IDENTITY";
    }
}
