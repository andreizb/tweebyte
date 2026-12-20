/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import io.vertx.core.net.ClientSSLOptions;
import io.vertx.core.net.PemTrustOptions;
import io.vertx.pgclient.PgConnectOptions;

final class PgTransport {
    private PgTransport() {}

    static void trust(PgConnectOptions connect, String certificate, boolean hostname) {
        connect.setSslOptions(new ClientSSLOptions().setTrustOptions(new PemTrustOptions().addCertPath(certificate))
                .setHostnameVerificationAlgorithm(hostname ? "HTTPS" : ""));
    }
}
