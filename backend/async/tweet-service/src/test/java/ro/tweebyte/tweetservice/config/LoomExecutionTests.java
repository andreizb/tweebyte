/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.config;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.TimeUnit;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;

class LoomExecutionTests {

	@ParameterizedTest
	@ValueSource(booleans = { false, true })
	void selectsWorkerThreadType(boolean enabled) throws Exception {
		ThreadConfiguration configuration = new ThreadConfiguration();
		ReflectionTestUtils.setField(configuration, "virtualThreads", enabled);
		ReflectionTestUtils.setField(configuration, "ioPoolSize", 1);
		ReflectionTestUtils.setField(configuration, "httpClientPoolSize", 1);
		try (ExecutorService io = configuration.ioExecutor(); ExecutorService http = configuration.httpClientExecutor()) {
			assertThat(io.submit(() -> Thread.currentThread().isVirtual()).get(5, TimeUnit.SECONDS)).isEqualTo(enabled);
			assertThat(http.submit(() -> Thread.currentThread().isVirtual()).get(5, TimeUnit.SECONDS)).isEqualTo(enabled);
		}

		ReflectionTestUtils.setField(configuration, "streamPoolSize", 1);
		ReflectionTestUtils.setField(configuration, "streamRejectPolicy", "abort");
		SimpleMeterRegistry registry = new SimpleMeterRegistry();
		try (ExecutorService stream = configuration.streamExecutor(registry)) {
			assertThat(stream.submit(() -> Thread.currentThread().isVirtual()).get(5, TimeUnit.SECONDS))
				.isEqualTo(enabled);
		}
		finally {
			registry.close();
		}
	}

}
