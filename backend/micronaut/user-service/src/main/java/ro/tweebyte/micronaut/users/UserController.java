/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.micronaut.users;

import java.time.ZonedDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import io.micronaut.http.HttpRequest;
import io.micronaut.http.HttpResponse;
import io.micronaut.http.annotation.Body;
import io.micronaut.http.annotation.Controller;
import io.micronaut.http.annotation.Get;
import io.micronaut.http.annotation.Post;
import io.micronaut.http.annotation.QueryValue;
import reactor.core.publisher.Mono;

@Controller("/users")
class UserController {
    private final UserDirectory users;

    UserController(UserDirectory users) { this.users = users; }

    @Get("/summary/{id}")
    Mono<HttpResponse<?>> summary(UUID id, HttpRequest<?> request) {
        return response(users.one(id), request, "User not found for id: " + id);
    }

    @Get("/summary/name/{name}")
    Mono<HttpResponse<?>> named(String name, HttpRequest<?> request) {
        return response(users.named(name), request, "User not found for name: " + name);
    }

    @Post("/summaries")
    Mono<List<UserRows.Summary>> batch(@Body List<UUID> ids) {
        return users.batch(ids).collectList();
    }

    @Get("/search/{term}")
    Mono<List<UserRows.Summary>> search(String term, @QueryValue(defaultValue = "0") int page,
                                        @QueryValue(defaultValue = "10") int size) {
        return users.search(term, page, size).collectList();
    }

    private static Mono<HttpResponse<?>> response(Mono<UserRows.Summary> found, HttpRequest<?> request, String error) {
        return found.<HttpResponse<?>>map(HttpResponse::ok).switchIfEmpty(Mono.fromSupplier(() ->
                HttpResponse.notFound(Map.of("path", request.getPath(), "status", 404,
                        "timestamp", ZonedDateTime.now().toString(), "errors", List.of(error)))));
    }
}
