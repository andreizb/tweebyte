/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.config;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.TimeUnit;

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

		MvcAsyncConfig mvc = new MvcAsyncConfig();
		ReflectionTestUtils.setField(mvc, "virtualThreads", enabled);
		ReflectionTestUtils.setField(mvc, "poolSize", 1);
		ReflectionTestUtils.setField(mvc, "queueCapacity", 1);
		var stream = mvc.streamExecutor();
		try {
			assertThat(stream.submit(() -> Thread.currentThread().isVirtual()).get(5, TimeUnit.SECONDS))
				.isEqualTo(enabled);
		}
		finally {
			stream.shutdown();
		}
	}

}
