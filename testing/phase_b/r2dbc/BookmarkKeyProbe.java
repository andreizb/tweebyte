/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.verification;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

import org.springframework.boot.WebApplicationType;
import org.springframework.boot.autoconfigure.ImportAutoConfiguration;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.data.r2dbc.autoconfigure.DataR2dbcAutoConfiguration;
import org.springframework.boot.r2dbc.autoconfigure.R2dbcAutoConfiguration;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.annotation.Id;
import org.springframework.data.r2dbc.core.R2dbcEntityOperations;
import org.springframework.data.r2dbc.repository.support.R2dbcRepositoryFactory;
import org.springframework.data.relational.core.mapping.Table;
import org.springframework.data.repository.reactive.ReactiveCrudRepository;
import org.springframework.r2dbc.connection.R2dbcTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.netty.resources.LoopResources;
import ro.tweebyte.storage.RelationalConfiguration;

public final class BookmarkKeyProbe {
    public record Key(UUID shelfId, UUID tweetId) {}
    @Table("shelf_entry")
    public record Bookmark(@Id Key id, int slot) {}
    public interface Bookmarks extends ReactiveCrudRepository<Bookmark, Key> {}

    @Configuration(proxyBeanMethods = false)
    @ImportAutoConfiguration({R2dbcAutoConfiguration.class, DataR2dbcAutoConfiguration.class})
    @Import(RelationalConfiguration.class)
    static class Setup {}

    public static void main(String[] args) {
        UUID left = UUID.fromString(args[0]), right = UUID.fromString(args[1]);
        UUID first = UUID.fromString(args[2]), second = UUID.fromString(args[3]);
        Key leftFirst = new Key(left, first), leftSecond = new Key(left, second);
        Key rightFirst = new Key(right, first), rightSecond = new Key(right, second);
        try (var context = new SpringApplicationBuilder(Setup.class).web(WebApplicationType.NONE).run()) {
            var template = context.getBean(R2dbcEntityOperations.class);
            var repository = new R2dbcRepositoryFactory(template).getRepository(Bookmarks.class);
            var tx = TransactionalOperator.create(new R2dbcTransactionManager(template.getDatabaseClient().getConnectionFactory()));
            var loops = LoopResources.create("bookmark-key", 1, true);
            var caller = Schedulers.fromExecutor(loops.onServer(false).next());
            try {
                var check = Mono.defer(() -> repository.findAllById(List.of(leftSecond, rightFirst)).collectList())
                    .doOnNext(rows -> require(rows.size() == 2 && rows.contains(new Bookmark(leftSecond, 1))
                            && rows.contains(new Bookmark(rightFirst, 0)), "batch did not match complete key pairs"))
                    .then(Mono.defer(() -> repository.existsById(rightSecond)))
                    .doOnNext(found -> require(!found, "nonexistent cross-pair matched"))
                    .then(Mono.defer(() -> template.insert(new Bookmark(rightSecond, 1))
                            .then(repository.save(new Bookmark(leftSecond, 2))).as(tx::transactional)))
                    .then(Mono.defer(() -> template.insert(new Bookmark(rightSecond, 4))
                            .then(Mono.<Void>error(new IllegalStateException("duplicate composite key accepted")))
                            .onErrorResume(DataIntegrityViolationException.class, failure -> Mono.empty())))
                    .then(Mono.defer(() -> repository.deleteById(leftFirst)
                            .then(repository.existsById(leftFirst)).doOnNext(found -> require(!found, "delete invisible in transaction"))
                            .then(repository.save(new Bookmark(rightSecond, 3)))
                            .then(Mono.<Void>error(new Abort())).as(tx::transactional)
                            .onErrorResume(Abort.class, failure -> Mono.empty())))
                    .then(Mono.defer(() -> repository.findById(leftFirst).switchIfEmpty(Mono.error(new IllegalStateException("rollback lost bookmark")))))
                    .doOnNext(row -> require(row.slot() == 0, "rolled-back delete changed original slot"))
                    .then(Mono.defer(() -> repository.deleteById(rightFirst).as(tx::transactional)));
                check.subscribeOn(caller).block(Duration.ofSeconds(45));
                System.out.println("Composite bookmark operations passed");
                System.out.println("JDK " + System.getProperty("java.vendor") + " " + System.getProperty("java.runtime.version"));
            } finally {
                caller.dispose();
                loops.disposeLater().block(Duration.ofSeconds(10));
            }
        }
    }

    private static void require(boolean valid, String reason) {
        if (!valid) throw new IllegalStateException(reason);
    }

    private static final class Abort extends RuntimeException {}
}
