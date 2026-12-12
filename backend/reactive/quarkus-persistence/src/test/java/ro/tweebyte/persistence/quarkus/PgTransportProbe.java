/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import java.net.URI;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CompletionException;
import javax.net.ssl.SSLException;

import io.vertx.mutiny.core.Vertx;
import ro.tweebyte.persistence.spi.SqlFailure;
import ro.tweebyte.persistence.spi.SqlSettings;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** Real transport qualification, independent of Quarkus extension augmentation. */
public class PgTransportProbe {

    public static void main(String[] args) {
        Vertx vertx = Vertx.vertx();
        try {
            verify(vertx, "database", "VERIFY_FULL", "/db-ca.crt", true);
            verify(vertx, "other-database-name", "VERIFY_FULL", "/db-ca.crt", false);
            verify(vertx, "other-database-name", "VERIFY_CA", "/db-ca.crt", true);
            verify(vertx, "database", "VERIFY_CA", "/other-ca.crt", false);
            verify(vertx, "database", "VERIFY_FULL", "/other-ca.crt", false);
        }
        finally {
            vertx.closeAndAwait();
        }
    }

    private static void verify(Vertx vertx, String host, String mode, String ca, boolean accepted) {
        var provider = new QuarkusPgPoolSqlProvider(vertx);
        try {
            provider.configure(new SqlSettings(URI.create("postgresql://" + host + ":5432/qualification"), "postgres",
                    System.getenv("TWEEBYTE_QUARKUS_IT_PASSWORD"), 1, mode, ca));
            if (!accepted) {
                var failure = assertThrows(CompletionException.class, () -> provider.acquire().toCompletableFuture().join());
                Set<Throwable> seen = new HashSet<>();
                boolean tls = false;
                for (Throwable t = failure; t != null && seen.add(t); t = t.getCause()) {
                    tls |= t instanceof SSLException || t instanceof java.security.cert.CertificateException
                            || (t instanceof io.vertx.core.VertxException && "SSL handshake failed".equals(t.getMessage()));
                }
                assertTrue(tls, "Connection must fail specifically during certificate verification: " + failure);
                System.out.println(mode + " " + host + " " + ca + " TLS rejection verified");
                return;
            }
            var db = provider.acquire().toCompletableFuture().join();
            try {
                var encrypted = db.execute("SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()", List.of()).toCompletableFuture().join();
                assertEquals(Boolean.TRUE, encrypted.rows().getFirst().getFirst());
                db.execute("CREATE TEMP TABLE client_probe(id integer primary key)", List.of()).toCompletableFuture().join();
                db.begin().toCompletableFuture().join();
                db.execute("INSERT INTO client_probe VALUES (1)", List.of()).toCompletableFuture().join();
                db.commit().toCompletableFuture().join();
                db.begin().toCompletableFuture().join();
                db.execute("INSERT INTO client_probe VALUES (2)", List.of()).toCompletableFuture().join();
                var failed = assertThrows(CompletionException.class, () -> db.execute("INSERT INTO client_probe VALUES (1)", List.of()).toCompletableFuture().join());
                assertTrue(failed.getCause() instanceof SqlFailure);
                assertEquals("23505", ((SqlFailure) failed.getCause()).sqlState());
                db.rollback().toCompletableFuture().join();
                assertEquals(List.of(List.of(1)), db.execute("SELECT id FROM client_probe ORDER BY id", List.of()).toCompletableFuture().join().rows());
                System.out.println(mode + " " + host + " " + ca + " TLS, read, commit, SQLSTATE 23505 and rollback verified");
            }
            finally {
                db.close().toCompletableFuture().join();
            }
        }
        finally {
            provider.close();
        }
    }
}
