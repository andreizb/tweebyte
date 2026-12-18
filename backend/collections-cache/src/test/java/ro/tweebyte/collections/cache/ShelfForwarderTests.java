package ro.tweebyte.collections.cache;

import com.sun.net.httpserver.HttpServer;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.HashMap;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.ReactiveValueOperations;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import reactor.core.publisher.Mono;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ShelfForwarderTests {
    @ParameterizedTest
    @ValueSource(strings = {"pass", "local", "redis"})
    void readsObserveCommittedWritesAndKeepThePriorValueOnConflict(String mode) throws Exception {
        var reads = new AtomicInteger();
        var title = new AtomicReference<>("first");
        var upstream = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        upstream.createContext("/collections/shelves/one", exchange -> {
            int code = 200;
            if ("GET".equals(exchange.getRequestMethod())) {
                reads.incrementAndGet();
            } else {
                String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
                if ("conflict".equals(body)) code = 409;
                else title.set(body);
            }
            byte[] bytes = title.get().getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(code, bytes.length);
            try (var response = exchange.getResponseBody()) { response.write(bytes); }
        });
        upstream.start();
        var metrics = new SimpleMeterRegistry();
        try {
            var forwarder = new ShelfForwarder(redis(), metrics,
                    URI.create("http://127.0.0.1:" + upstream.getAddress().getPort()), mode, 60000);
            var read = MockServerHttpRequest.get("/collections/shelves/one?page=0").build();
            var write = MockServerHttpRequest.put("/collections/shelves/one").build();
            assertEquals("first", forwarder.read(read).block().getBody());
            assertEquals("first", forwarder.read(read).block().getBody());
            assertEquals(409, forwarder.write(write, Mono.just("conflict")).block().getStatusCode().value());
            assertEquals("first", forwarder.read(read).block().getBody());
            assertEquals(200, forwarder.write(write, Mono.just("second")).block().getStatusCode().value());
            assertEquals("second", forwarder.read(read).block().getBody());
            assertEquals("pass".equals(mode) ? 4 : 2, reads.get());
        } finally {
            metrics.close();
            upstream.stop(0);
        }
    }

    private static ReactiveStringRedisTemplate redis() {
        var template = mock(ReactiveStringRedisTemplate.class);
        var entries = new HashMap<String, String>();
        @SuppressWarnings("unchecked")
        ReactiveValueOperations<String, String> values = mock(ReactiveValueOperations.class);
        when(template.opsForValue()).thenReturn(values);
        when(values.get(anyString())).thenAnswer(call -> Mono.justOrEmpty(entries.get(call.getArgument(0))));
        when(values.set(anyString(), anyString(), any(Duration.class))).thenAnswer(call -> {
            entries.put(call.getArgument(0), call.getArgument(1));
            return Mono.just(true);
        });
        return template;
    }
}
