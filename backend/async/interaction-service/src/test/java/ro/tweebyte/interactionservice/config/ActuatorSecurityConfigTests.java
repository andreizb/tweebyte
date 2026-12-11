/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.config;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.mock.web.MockHttpServletRequest;

import static org.assertj.core.api.Assertions.assertThat;

class ActuatorSecurityConfigTests {

	@Test
	void distinguishesStatelessApiCallsFromBrowserCredentials() {
		MockHttpServletRequest request = new MockHttpServletRequest("POST", "/likes");
		assertThat(ActuatorSecurityConfig.statelessApiRequest(request)).isTrue();
		request.addHeader(HttpHeaders.ORIGIN, "https://ui.example.test");
		assertThat(ActuatorSecurityConfig.statelessApiRequest(request)).isFalse();
		request.removeHeader(HttpHeaders.ORIGIN);
		request.addHeader(HttpHeaders.COOKIE, "session=fixture");
		assertThat(ActuatorSecurityConfig.statelessApiRequest(request)).isFalse();
		request.addHeader(HttpHeaders.AUTHORIZATION, "Basic fixture");
		assertThat(ActuatorSecurityConfig.statelessApiRequest(request)).isFalse();
		request.removeHeader(HttpHeaders.AUTHORIZATION);
		request.addHeader(HttpHeaders.AUTHORIZATION, "Bearer example");
		assertThat(ActuatorSecurityConfig.statelessApiRequest(request)).isTrue();
		request.addHeader("Sec-Fetch-Site", "cross-site");
		assertThat(ActuatorSecurityConfig.statelessApiRequest(request)).isFalse();
	}

}
