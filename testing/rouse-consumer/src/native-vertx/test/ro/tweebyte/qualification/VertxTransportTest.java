/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.qualification;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;

import io.vertx.core.Context;
import io.vertx.core.json.JsonObject;
import io.vertx.pgclient.PgException;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class VertxTransportTest {
    @Test
    void ownsMutationsAndUsesNativePostgresOnEventLoop() throws Exception {
        String alice = UUID.randomUUID().toString();
        String bob = UUID.randomUUID().toString();
        try (PostgresVertxReferenceAdapter adapter = new PostgresVertxReferenceAdapter();
                HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build()) {
            await(adapter.bootstrap());
            await(adapter.reset());
            int port = await(adapter.listen(Map.of(alice, "alice", bob, "bob")).toCompletionStage()).actualPort();
            assertEquals(200, send(client, port, "GET", "/actuator/health", null, null).statusCode());
            String payload = "{\"text\":\"hello\",\"idempotencyKey\":\"native-transport\"}";
            var missing = send(client, port, "POST", "/tweets/alice", null, payload);
            assertEquals(401, missing.statusCode());
            assertEquals("Bearer", missing.headers().firstValue("WWW-Authenticate").orElseThrow());
            var mismatched = send(client, port, "POST", "/tweets/alice", bob, payload);
            assertEquals(403, mismatched.statusCode());
            assertTrue(mismatched.headers().firstValue("WWW-Authenticate").isEmpty());
            var created = send(client, port, "POST", "/tweets/alice", alice, payload);
            assertEquals(201, created.statusCode());
            long id = new JsonObject(created.body()).getLong("id");
            assertEquals(404, send(client, port, "DELETE", "/tweets/bob/" + id, bob, null).statusCode());
            assertEquals(200, send(client, port, "PUT", "/tweets/alice/" + id, alice,
                    "{\"text\":\"updated\"}").statusCode());
            assertEquals("updated", new JsonObject(send(client, port, "GET", "/tweets/" + id, null, null).body())
                    .getString("text"));
            boolean onEventLoop = await(adapter.inTransaction(tx -> tx.findById(id).thenApply(post ->
                    Context.isOnEventLoopThread() && post.isPresent())));
            assertTrue(onEventLoop);
            assertEquals(204, send(client, port, "DELETE", "/tweets/alice/" + id, alice, null).statusCode());
            assertEquals(404, send(client, port, "GET", "/tweets/" + id, null, null).statusCode());
        }
    }

    @Test
    void cancelsServerQueryAndReleasesConnectionWithoutStallingHttp() throws Exception {
        try (PostgresVertxReferenceAdapter adapter = new PostgresVertxReferenceAdapter();
                HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build()) {
            await(adapter.bootstrap());
            var server = await(adapter.listen(Map.of()).toCompletionStage());
            int port = server.actualPort();
            var connection = await(adapter.fixtureConnection().toCompletionStage());
            try {
                var pending = connection.query("SELECT pg_sleep(30)").execute().toCompletionStage();
                long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
                while (!await(adapter.fixtureQueryIsRunning(connection.processId()).toCompletionStage())) {
                    assertTrue(System.nanoTime() < deadline, "PostgreSQL did not start the fixture query");
                    Thread.sleep(20);
                }
                assertEquals(200, send(client, port, "GET", "/actuator/health", null, null).statusCode());
                assertFalse(pending.toCompletableFuture().isDone(), "Health returned only after the query ended");
                await(connection.cancelRequest().toCompletionStage());
                var error = assertThrows(ExecutionException.class, () -> await(pending));
                assertEquals("57014", assertInstanceOf(PgException.class, error.getCause()).getSqlState());
                assertEquals(1, await(connection.query("SELECT 1").execute().toCompletionStage()).size());
            }
            finally {
                await(connection.close().toCompletionStage());
                await(server.close().toCompletionStage());
            }
            assertThrows(java.io.IOException.class, () -> send(client, port, "GET", "/actuator/health", null, null));
        }
    }

    private static HttpResponse<String> send(HttpClient client, int port, String method, String path, String token,
            String body) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .timeout(Duration.ofSeconds(10));
        if (token != null) {
            request.header("Authorization", "Bearer " + token);
        }
        if (body != null) {
            request.header("Content-Type", "application/json");
        }
        return client.send(request.method(method, body == null ? HttpRequest.BodyPublishers.noBody()
                : HttpRequest.BodyPublishers.ofString(body)).build(), HttpResponse.BodyHandlers.ofString());
    }

    private static <T> T await(CompletionStage<T> result) throws Exception {
        return result.toCompletableFuture().get(20, TimeUnit.SECONDS);
    }
}
