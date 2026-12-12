/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.verification;

import java.nio.file.Path;
import java.time.Duration;

import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactoryOptions;
import jdk.jfr.Recording;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/** Execute one read on the comparison driver outside the provider for the trace rejection check. */
public class R2dbcBypassControl {
    public static void main(String[] args) throws Exception {
        var options = ConnectionFactoryOptions.parse(System.getenv("TWEEBYTE_CONTROL_URL")).mutate()
            .option(ConnectionFactoryOptions.USER, System.getenv("TWEEBYTE_CONTROL_USER"))
            .option(ConnectionFactoryOptions.PASSWORD, System.getenv("TWEEBYTE_CONTROL_PASSWORD")).build();
        var timeout = Duration.ofSeconds(15);
        var connection = Mono.from(ConnectionFactories.get(options).create()).blockOptional(timeout).orElseThrow();
        try (var recording = new Recording()) {
            recording.enable("ro.tweebyte.PhaseBCall").withStackTrace();
            recording.start();
            var value = Flux.from(connection.createStatement("SELECT 1").execute())
                .concatMap(result -> result.map((row, metadata) -> row.get(0, Integer.class)))
                .single().blockOptional(timeout).orElseThrow();
            if (value != 1) {
                throw new IllegalStateException("the control did not read its expected result");
            }
            recording.stop();
            recording.dump(Path.of(args[0]));
        }
        finally {
            Mono.from(connection.close()).block(timeout);
        }
    }
}
