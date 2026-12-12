/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.micronaut.users;

import java.io.IOException;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.UUID;

import io.micronaut.context.ApplicationContext;
import io.micronaut.data.r2dbc.transaction.R2dbcReactorTransactionOperations;
import io.r2dbc.spi.Connection;
import jdk.jfr.Recording;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/** Deliberately issues an extra direct read on the generated batch's transaction for the qualification observer. */
public final class UserBatchBypassControl {
    private UserBatchBypassControl() {}

    public static void main(String[] args) throws IOException {
        UUID owner = UUID.fromString(args[0]);
        try (var context = ApplicationContext.run(UserApplication.configuration()); var recording = new Recording()) {
            recording.enable("ro.tweebyte.PhaseBCall").withStackTrace();
            var directory = context.getBean(UserDirectory.class);
            var tx = context.getBean(R2dbcReactorTransactionOperations.class);
            Long count = tx.withTransactionMono(status -> Mono.defer(() -> {
                recording.start();
                return directory.batch(List.of(owner)).single()
                    .flatMap(row -> row.id().equals(owner) ? directCount(status.getConnection())
                            : Mono.error(new IllegalStateException("wrong generated batch member")))
                    .doOnSuccess(ignored -> recording.stop());
            }))
                    .block(Duration.ofSeconds(30));
            if (count == null || count < 1) throw new IllegalStateException("the extra read did not see the seeded users");
            recording.dump(Path.of(args[1]));
        }
    }

    private static Mono<Long> directCount(Connection connection) {
        return Flux.from(connection.createStatement("SELECT COUNT(*) FROM users").execute())
                .concatMap(result -> result.map((row, metadata) -> ((Number) row.get(0)).longValue()))
                .single();
    }
}
