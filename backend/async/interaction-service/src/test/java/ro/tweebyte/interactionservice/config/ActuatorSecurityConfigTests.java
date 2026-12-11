/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.config;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;

import jakarta.servlet.http.HttpServletResponse;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpHeaders;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.mock.web.MockServletContext;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.csrf.CsrfFilter;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.security.web.csrf.HttpSessionCsrfTokenRepository;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT)
class ActuatorSecurityConfigTests {

	@LocalServerPort
	private int port;

	private CsrfFilter csrf;

	@BeforeEach
	void configure(@Autowired @Qualifier("appSecurityFilterChain") SecurityFilterChain chain) {
		this.csrf = chain.getFilters().stream().filter(CsrfFilter.class::isInstance)
			.map(CsrfFilter.class::cast).findFirst().orElseThrow();
	}

	@Test
	void acceptsGatewayBearerAndInternalWrites() throws Exception {
		assertThat(status(post("/likes"))).isEqualTo(HttpServletResponse.SC_NO_CONTENT);
		assertThat(status(post("/likes").header(HttpHeaders.AUTHORIZATION, "Bearer fixture")
			.header("Sec-Fetch-Site", "same-origin"))).isEqualTo(HttpServletResponse.SC_NO_CONTENT);
	}

	@Test
	void servesTheStatelessCountsRouteAndRejectsAnUnprotectedCookieRequest() throws Exception {
		var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + this.port + "/likes/counts"))
			.header(HttpHeaders.CONTENT_TYPE, "application/json")
			.POST(HttpRequest.BodyPublishers.ofString("[]"));
		try (var client = HttpClient.newHttpClient()) {
			var accepted = client.send(request.build(), HttpResponse.BodyHandlers.ofString());
			assertThat(accepted.statusCode()).isEqualTo(HttpServletResponse.SC_OK);
			assertThat(accepted.body()).isEqualTo("{}");
			var rejected = client.send(request.header(HttpHeaders.COOKIE, "session=fixture").build(),
					HttpResponse.BodyHandlers.discarding());
			assertThat(rejected.statusCode()).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		}
	}

	@Test
	void requiresTokensForBrowserAndAmbientCredentials() throws Exception {
		assertThat(status(post("/likes").header(HttpHeaders.ORIGIN, "https://ui.example.test")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(post("/likes").header("Sec-Fetch-Site", "same-site")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(post("/likes").header(HttpHeaders.COOKIE, "session=fixture")
			.header(HttpHeaders.AUTHORIZATION, "Bearer fixture"))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(post("/likes").header(HttpHeaders.AUTHORIZATION, "Basic fixture")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(post("/likes").header(HttpHeaders.AUTHORIZATION, "Bearer ")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(post("/likes").header("Sec-Fetch-Site", "cross-site")
			.header(HttpHeaders.AUTHORIZATION, "Bearer fixture"))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(post("/likes").header(HttpHeaders.REFERER, "https://ui.example.test/")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(post("/likes").principal(() -> "fixture"))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(post("/likes").session(new MockHttpSession()))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		MockHttpServletRequest sessionWrite = post("/likes").buildRequest(new MockServletContext());
		sessionWrite.setRequestedSessionIdFromURL(true);
		assertThat(filter(this.csrf, sessionWrite)).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
	}

	@Test
	void defaultSessionProtectionRejectsBothStatelessServiceCallers() throws Exception {
		var defaultFilter = new CsrfFilter(new HttpSessionCsrfTokenRepository());
		var servlet = new MockServletContext();
		assertThat(filter(defaultFilter, post("/likes").buildRequest(servlet)))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(filter(defaultFilter,
				post("/likes").header(HttpHeaders.AUTHORIZATION, "Bearer fixture").buildRequest(servlet)))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
	}

	@Test
	void acceptsAValidSpringTokenForTheSameSession() throws Exception {
		MockHttpServletRequest read = get("/likes").header(HttpHeaders.COOKIE, "session=fixture")
			.buildRequest(new MockServletContext());
		assertThat(filter(this.csrf, read)).isEqualTo(HttpServletResponse.SC_NO_CONTENT);
		CsrfToken token = (CsrfToken) read.getAttribute(CsrfToken.class.getName());
		String value = token.getToken();
		assertThat(status(post("/likes").session((MockHttpSession) read.getSession(false))
			.header(HttpHeaders.COOKIE, "session=fixture").header(token.getHeaderName(), value)))
			.isEqualTo(HttpServletResponse.SC_NO_CONTENT);
	}

	private int status(MockHttpServletRequestBuilder request) throws Exception {
		return filter(this.csrf, request.buildRequest(new MockServletContext()));
	}

	private int filter(CsrfFilter filter, MockHttpServletRequest request) throws Exception {
		var response = new MockHttpServletResponse();
		filter.doFilter(request, response,
				(req, res) -> ((HttpServletResponse) res).setStatus(HttpServletResponse.SC_NO_CONTENT));
		return response.getStatus();
	}

}
