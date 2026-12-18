/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.config;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.List;

import jakarta.servlet.http.Cookie;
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
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;

@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT)
class ActuatorSecurityConfigTests {

	private static final String NONCE = "70937e85-eac1-4ad9-905c-a5d41d1f6c41";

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
		assertThat(rawStatus(jsonLookup().header(HttpHeaders.AUTHORIZATION, "Bearer fixture")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(rawStatus(jsonLookup().cookie(new Cookie("XSRF-TOKEN", NONCE)).param("_csrf", NONCE)))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(rawStatus(jsonLookup().cookie(new Cookie("XSRF-TOKEN", NONCE)).header("X-XSRF-TOKEN", "other")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().header("X-XSRF-TOKEN", NONCE))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup())).isEqualTo(HttpServletResponse.SC_NO_CONTENT);
		assertThat(status(post("/likes/counts").header(HttpHeaders.AUTHORIZATION, "Bearer fixture")
			.header("Sec-Fetch-Site", "same-origin"))).isEqualTo(HttpServletResponse.SC_NO_CONTENT);
	}

	@Test
	void allowsOnlyRegisteredStatelessOperations() throws Exception {
		String id = "11d5895a-377c-4284-b9d6-1dec03451475";
		String pair = "/" + id + "/" + id;
		for (var request : List.of(post("/follows" + pair), delete("/follows" + pair),
				put("/follows" + pair + "/ACCEPTED"),
				post("/likes/" + id + "/tweets/" + id), delete("/likes/" + id + "/tweets/" + id),
				post("/likes/" + id + "/replies/" + id), delete("/likes/" + id + "/replies/" + id),
				post("/replies/" + id), put("/replies" + pair), delete("/replies" + pair),
				post("/retweets/" + id), put("/retweets" + pair), delete("/retweets" + pair))) {
			assertThat(status(request.contentType("application/json"))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
			assertThat(status(request.header(HttpHeaders.AUTHORIZATION, "Bearer fixture")))
				.isEqualTo(HttpServletResponse.SC_NO_CONTENT);
			assertThat(status(request.cookie(new Cookie("session", "fixture"))))
				.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		}
		for (var request : List.of(post("/follows/" + id + "/profile-interactions"),
				post("/replies/tweet/counts"), post("/replies/tweet/top"), post("/retweets/tweet/counts"),
				post("/tweets/interactions"), post("/likes/counts"))) {
			assertThat(status(request.contentType("application/json;charset=UTF-8")))
				.isEqualTo(HttpServletResponse.SC_NO_CONTENT);
			assertThat(status(request.cookie(new Cookie("session", "fixture"))))
				.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		}
	}

	@Test
	void keepsDefaultProtectionForUnknownOperationsAndAmbiguousCredentials() throws Exception {
		for (var request : List.of(post("/likes/counts"), post("/likes/counts").contentType("text/plain"),
				post("/likes/counts").header(HttpHeaders.CONTENT_TYPE, "application/json", "text/plain"),
				post("/likes"), post("/admin"), delete("/likes/counts"),
				post("/replies/new-action"), post("/likes/counts").header(HttpHeaders.AUTHORIZATION,
						"Bearer fixture", "Basic fixture"),
				post("/likes/counts").header(HttpHeaders.AUTHORIZATION, "Bearer invalid value"),
				post("/likes/counts").header("Sec-Fetch-Site", "same-origin", "cross-site")
					.header(HttpHeaders.AUTHORIZATION, "Bearer fixture"),
				post("/likes/counts").header("Sec-Fetch-Site", "cross-site").header(HttpHeaders.AUTHORIZATION,
						"Bearer fixture"))) {
			assertThat(status(request)).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		}
	}

	@Test
	void servesTheStatelessCountsRouteAndRejectsAnUnprotectedCookieRequest() throws Exception {
		var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + this.port + "/likes/counts"))
			.header(HttpHeaders.CONTENT_TYPE, "application/json")
			.POST(HttpRequest.BodyPublishers.ofString("[]"));
		try (var client = HttpClient.newHttpClient()) {
			var mutation = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + this.port
					+ "/replies/11d5895a-377c-4284-b9d6-1dec03451475"))
				.header(HttpHeaders.CONTENT_TYPE, "application/json")
				.POST(HttpRequest.BodyPublishers.ofString("{}")).build();
			assertThat(client.send(mutation, HttpResponse.BodyHandlers.discarding()).statusCode())
				.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
			assertThat(client.send(request.build(), HttpResponse.BodyHandlers.discarding()).statusCode())
				.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
			request.header(HttpHeaders.COOKIE, "XSRF-TOKEN=" + NONCE).header("X-XSRF-TOKEN", NONCE);
			var forwarded = HttpRequest.newBuilder(request.build(), (name, value) -> true)
				.header(HttpHeaders.AUTHORIZATION, "Bearer fixture").build();
			assertThat(client.send(forwarded, HttpResponse.BodyHandlers.discarding()).statusCode())
				.isEqualTo(HttpServletResponse.SC_OK);
			var accepted = client.send(request.build(), HttpResponse.BodyHandlers.ofString());
			assertThat(accepted.statusCode()).isEqualTo(HttpServletResponse.SC_OK);
			assertThat(accepted.body()).isEqualTo("{}");
			var browser = client.send(HttpRequest.newBuilder(request.build(), (name, value) -> true)
				.header("Sec-Fetch-Site", "cross-site").header(HttpHeaders.AUTHORIZATION, "Bearer fixture").build(),
					HttpResponse.BodyHandlers.ofString());
			assertThat(browser.statusCode()).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
			var rejected = client.send(request.header(HttpHeaders.COOKIE, "session=fixture").build(),
					HttpResponse.BodyHandlers.discarding());
			assertThat(rejected.statusCode()).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		}
	}

	@Test
	void requiresTokensForBrowserAndAmbientCredentials() throws Exception {
		assertThat(status(jsonLookup().header(HttpHeaders.ORIGIN, "https://ui.example.test")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().header("Sec-Fetch-Site", "same-site")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().cookie(new Cookie("session", "fixture"))
			.header(HttpHeaders.AUTHORIZATION, "Bearer fixture"))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().header(HttpHeaders.AUTHORIZATION, "Basic fixture")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().header(HttpHeaders.AUTHORIZATION, "Bearer ")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().header("Sec-Fetch-Site", "cross-site")
			.header(HttpHeaders.AUTHORIZATION, "Bearer fixture"))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().header(HttpHeaders.REFERER, "https://ui.example.test/")))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().principal(() -> "fixture"))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(status(jsonLookup().session(new MockHttpSession()))).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		MockHttpServletRequest sessionWrite = jsonLookup().buildRequest(new MockServletContext());
		sessionWrite.setRequestedSessionIdFromURL(true);
		assertThat(filter(this.csrf, sessionWrite)).isEqualTo(HttpServletResponse.SC_FORBIDDEN);
	}

	@Test
	void defaultSessionProtectionRejectsBothStatelessServiceCallers() throws Exception {
		var defaultFilter = new CsrfFilter(new HttpSessionCsrfTokenRepository());
		var servlet = new MockServletContext();
		assertThat(filter(defaultFilter, post("/likes/counts").buildRequest(servlet)))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
		assertThat(filter(defaultFilter,
				post("/likes/counts").header(HttpHeaders.AUTHORIZATION, "Bearer fixture").buildRequest(servlet)))
			.isEqualTo(HttpServletResponse.SC_FORBIDDEN);
	}

	@Test
	void acceptsAValidSpringTokenForTheSameSession() throws Exception {
		MockHttpServletRequest read = get("/likes").header(HttpHeaders.COOKIE, "session=fixture")
			.buildRequest(new MockServletContext());
		assertThat(filter(this.csrf, read)).isEqualTo(HttpServletResponse.SC_NO_CONTENT);
		CsrfToken token = (CsrfToken) read.getAttribute(CsrfToken.class.getName());
		String value = token.getToken();
		assertThat(rawStatus(post("/likes/counts").session((MockHttpSession) read.getSession(false))
			.header(HttpHeaders.COOKIE, "session=fixture").header(token.getHeaderName(), value)))
			.isEqualTo(HttpServletResponse.SC_NO_CONTENT);
	}

	private static MockHttpServletRequestBuilder jsonLookup() {
		return post("/likes/counts").contentType("application/json");
	}

	private int status(MockHttpServletRequestBuilder request) throws Exception {
		var built = request.buildRequest(new MockServletContext());
		var existing = built.getCookies();
		var cookies = (existing != null) ? java.util.Arrays.copyOf(existing, existing.length + 1) : new Cookie[1];
		cookies[cookies.length - 1] = new Cookie("XSRF-TOKEN", NONCE);
		built.setCookies(cookies);
		built.addHeader("X-XSRF-TOKEN", NONCE);
		return filter(this.csrf, built);
	}

	private int rawStatus(MockHttpServletRequestBuilder request) throws Exception {
		return filter(this.csrf, request.buildRequest(new MockServletContext()));
	}

	private int filter(CsrfFilter filter, MockHttpServletRequest request) throws Exception {
		var response = new MockHttpServletResponse();
		filter.doFilter(request, response,
				(req, res) -> ((HttpServletResponse) res).setStatus(HttpServletResponse.SC_NO_CONTENT));
		return response.getStatus();
	}

}
