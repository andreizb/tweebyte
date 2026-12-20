/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.micronaut.users;

import java.util.Collection;
import java.util.List;
import java.util.UUID;

import jakarta.inject.Singleton;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Singleton
record UserDirectory(UserRows<?> rows) {
    Mono<UserRows.Summary> one(UUID id) {
        return rows.findById(id).map(UserRows.View::summary);
    }

    Mono<UserRows.Summary> named(String name) {
        return rows.findByUserName(name).map(UserRows.View::summary);
    }

    Flux<UserRows.Summary> batch(Collection<UUID> ids) {
        if (ids.isEmpty()) return Flux.empty();
        List<UUID> keys = ids.stream().distinct().toList();
        return rows.findByIdIn(keys).map(UserRows.View::summary);
    }

    Flux<UserRows.Summary> search(String term, int page, int size) {
        int limit = Math.clamp(size, 1, 10_000);
        long start = (long) Math.max(0, page) * limit;
        return rows.search("%" + term + "%", start, start + limit).map(UserRows.View::summary);
    }
}
