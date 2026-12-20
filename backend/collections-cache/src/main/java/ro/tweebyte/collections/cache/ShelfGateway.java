package ro.tweebyte.collections.cache;

import java.net.URI;
import java.time.Duration;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

@SpringBootApplication
public class ShelfGateway {
    public static void main(String[] args) {
        SpringApplication.run(ShelfGateway.class, args);
    }
}

/** A single private fixture instance owns the write epoch for all cacheable requests. */
@RestController
class ShelfForwarder {
    private enum Mode { PASS, LOCAL, REDIS }
    private record Reply(int status, String body) {}
    private record Entry(String body, long expiresAt) {}
    private final WebClient client;
    private final URI upstream;
    private final Mode mode;
    private final long ttlNanos;
    private final Cache<String,Entry> local;
    private final ReactiveStringRedisTemplate redis;
    private final MeterRegistry metrics;
    private final AtomicLong epoch = new AtomicLong();
    private final String prefix = "shelves:" + UUID.randomUUID() + ":";

    ShelfForwarder(ReactiveStringRedisTemplate redis, MeterRegistry metrics,
                   @Value("${COLLECTION_UPSTREAM}") URI upstream, @Value("${COLLECTION_CACHE_MODE}") String mode,
                   @Value("${COLLECTION_TTL_MS:100}") int ttlMs) {
        if (ttlMs < 1 || ttlMs > 60000) throw new IllegalArgumentException("Invalid cache lifetime");
        this.upstream = upstream;
        this.mode = Mode.valueOf(mode.toUpperCase(Locale.ROOT));
        this.ttlNanos = TimeUnit.MILLISECONDS.toNanos(ttlMs);
        this.local = Caffeine.newBuilder().maximumWeight(32L * 1024 * 1024)
                .weigher((String key, Entry value) -> 2 * (key.length() + value.body().length()) + 96)
                .expireAfterWrite(Duration.ofMillis(ttlMs)).build();
        this.client = WebClient.builder().codecs(c -> c.defaultCodecs().maxInMemorySize(8 * 1024 * 1024)).build();
        this.redis = redis;
        this.metrics = metrics;
    }

    @GetMapping(value="/collections/**", produces=MediaType.APPLICATION_JSON_VALUE)
    Mono<ResponseEntity<String>> read(ServerHttpRequest request) {
        return forward(request, Mono.empty());
    }

    @RequestMapping(value="/collections/**", method={RequestMethod.POST, RequestMethod.PUT},
            produces=MediaType.APPLICATION_JSON_VALUE)
    Mono<ResponseEntity<String>> write(ServerHttpRequest request, @RequestBody(required=false) Mono<String> body) {
        return forward(request, body);
    }

    private Mono<ResponseEntity<String>> forward(ServerHttpRequest request, Mono<String> body) {
        URI uri = request.getURI();
        // Build the target from a fixed service origin and the application's already matched path.
        URI target = URI.create(this.upstream.toASCIIString() + uri.getRawPath()
                + (uri.getRawQuery() == null ? "" : "?" + uri.getRawQuery()));
        HttpMethod method = request.getMethod();
        Mono<Reply> work;
        if (method == HttpMethod.GET && this.mode != Mode.PASS) {
            work = Mono.defer(() -> cached(target));
        } else {
            work = request(method,target,body).doOnNext(reply -> {
                if (method != HttpMethod.GET && reply.status() >= 200 && reply.status() < 300) epoch.incrementAndGet();
            });
        }
        return work.map(reply -> ResponseEntity.status(reply.status()).contentType(MediaType.APPLICATION_JSON).body(reply.body()));
    }

    private Mono<Reply> request(HttpMethod method, URI target, Mono<String> body) {
        WebClient.RequestBodySpec spec = this.client.method(method).uri(target);
        WebClient.RequestHeadersSpec<?> outbound = method == HttpMethod.GET ? spec :
                spec.contentType(MediaType.APPLICATION_JSON).body(body == null ? Mono.empty() : body, String.class);
        return outbound.exchangeToMono(response -> response.bodyToMono(String.class).defaultIfEmpty("")
                .map(text -> new Reply(response.statusCode().value(), text)));
    }

    private Mono<Reply> cached(URI target) {
        String key = this.prefix + this.epoch.get() + ":" + target;
        Mono<String> found;
        if (this.mode == Mode.LOCAL) {
            Entry item = this.local.getIfPresent(key);
            found = Mono.justOrEmpty(item != null && item.expiresAt() > System.nanoTime() ? item.body() : null);
        } else {
            found = this.redis.opsForValue().get(key).flatMap(encoded -> {
                int newline = encoded.indexOf('\n');
                if (newline < 0 || Long.parseLong(encoded.substring(0,newline)) <= System.nanoTime()) return Mono.empty();
                return Mono.just(encoded.substring(newline+1));
            });
        }
        return found.map(hit -> {
            this.metrics.counter("shelf.cache.requests","outcome","hit").increment();
            return new Reply(200, hit);
        }).switchIfEmpty(Mono.defer(() -> {
            this.metrics.counter("shelf.cache.requests","outcome","miss").increment();
            long deadline = System.nanoTime() + this.ttlNanos;
            return request(HttpMethod.GET,target,Mono.empty()).flatMap(reply -> {
                long remaining = deadline - System.nanoTime();
                if (reply.status() != 200 || remaining < 1000000L) return Mono.just(reply);
                if (this.mode == Mode.LOCAL) {
                    this.local.put(key,new Entry(reply.body(),deadline));
                    return Mono.just(reply);
                }
                return this.redis.opsForValue().set(key,deadline+"\n"+reply.body(),Duration.ofNanos(remaining)).thenReturn(reply);
            });
        }));
    }
}
