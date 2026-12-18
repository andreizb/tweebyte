/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.controller;

import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.security.autoconfigure.ReactiveUserDetailsServiceAutoConfiguration;
import org.springframework.boot.security.autoconfigure.web.reactive.ReactiveWebSecurityAutoConfiguration;
import org.springframework.boot.webflux.test.autoconfigure.WebFluxTest;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.context.junit.jupiter.SpringExtension;
import org.springframework.test.web.reactive.server.WebTestClient;
import reactor.core.publisher.Mono;

import ro.tweebyte.userservice.service.MediaService;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.BDDMockito.given;

@ExtendWith(SpringExtension.class)
@WebFluxTest(controllers = MediaController.class,
		excludeAutoConfiguration = { ReactiveWebSecurityAutoConfiguration.class,
				ReactiveUserDetailsServiceAutoConfiguration.class })
class MediaControllerTests {

	@Autowired
	private WebTestClient webTestClient;

	@MockitoBean
	private MediaService mediaService;

	@Test
	void downloadReturnsPartialContentWhenServiceCompletes() {
		given(this.mediaService.download(any(), any())).willReturn(Mono.empty());

		this.webTestClient.get().uri("/media/{id}", UUID.randomUUID()).exchange().expectStatus().isEqualTo(206);
	}

	@Test
	void downloadPropagatesServiceFailureAs500() {
		given(this.mediaService.download(any(), any())).willReturn(Mono.error(new RuntimeException("io fail")));

		this.webTestClient.get().uri("/media/{id}", UUID.randomUUID()).exchange().expectStatus().is5xxServerError();
	}

}
