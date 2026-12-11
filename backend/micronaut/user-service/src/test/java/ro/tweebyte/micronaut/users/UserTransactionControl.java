/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.micronaut.users;

import java.time.Duration;
import java.util.UUID;

import io.micronaut.context.ApplicationContext;
import io.micronaut.data.r2dbc.transaction.R2dbcReactorTransactionOperations;
import io.r2dbc.pool.ConnectionPool;
import io.r2dbc.spi.ConnectionFactory;
import reactor.core.publisher.Mono;

/** Separate functional process. No control routes are installed in the HTTP application. */
public final class UserTransactionControl {
    private UserTransactionControl() {}

    public static void main(String[] args) {
        UUID id = UUID.fromString(args[0]);
        Duration timeout = Duration.ofSeconds(30);
        try (var context = ApplicationContext.run(UserApplication.configuration())) {
            var directory = context.getBean(UserDirectory.class);
            var transactions = context.getBean(R2dbcReactorTransactionOperations.class);
            var factory = context.getBean(ConnectionFactory.class);
            if (!(factory instanceof ConnectionPool pool) || pool.getMetrics().orElseThrow().getMaxAllocatedSize()
                    != Integer.parseInt(System.getenv().getOrDefault("DB_POOL_SIZE", "8"))) {
                throw new IllegalStateException("The selected R2DBC pool or its connection budget differs");
            }
            transactions.withTransactionMono(status -> directory.rows().update(id, "nativecommitted")
                    .flatMap(UserTransactionControl::oneRow)).block(timeout);
            String rolledBack = transactions.withTransactionMono(status -> directory.rows().update(id, "nativeaborted")
                    .flatMap(UserTransactionControl::oneRow)
                    .then(directory.one(id)).flatMap(inside -> {
                        if (!inside.userName().equals("nativeaborted")) return Mono.error(new IllegalStateException("missing in-transaction edit"));
                        return Mono.<String>error(new RollbackProbe());
                    })).onErrorReturn(RollbackProbe.class, "rolled-back").block(timeout);
            var committed = directory.one(id).blockOptional(timeout).orElseThrow();
            if (!"rolled-back".equals(rolledBack) || !committed.userName().equals("nativecommitted")) {
                throw new IllegalStateException("Micronaut transaction outcome differed");
            }
            System.out.println("Generated repository commit and rollback verified");
        }
    }

    private static Mono<Void> oneRow(long count) {
        return count == 1 ? Mono.empty() : Mono.error(new IllegalStateException("expected one affected user, got " + count));
    }

    private static final class RollbackProbe extends RuntimeException {}
}
