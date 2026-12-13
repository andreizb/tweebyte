/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.config;

import java.util.regex.Pattern;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.security.autoconfigure.actuate.web.servlet.EndpointRequest;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpHeaders;
import org.springframework.security.authentication.ProviderManager;
import org.springframework.security.authentication.dao.DaoAuthenticationProvider;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.userdetails.User;
import org.springframework.security.core.userdetails.UserDetails;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.provisioning.InMemoryUserDetailsManager;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.csrf.CsrfFilter;

/**
 * Locks the actuator management plane behind HTTP Basic in prod / functional-equivalence
 * (empty active profile). Only the metrics-bearing endpoints are gated; {@code health}
 * and {@code info} stay open so container and load-driver readiness probes keep working.
 * Application routes are left open at the service — they are gateway/JWT-gated at the
 * edge, and the direct benchmark path carries no auth.
 *
 * <p>
 * The benchmark profile excludes Spring Security auto-configuration entirely (see
 * {@code application-benchmark.properties}), so no security filter sits on the measured
 * request path and the credential below is never consulted. Bench impact: 0.
 *
 * @author Andrei Zbarcea
 */
@Configuration
@EnableWebSecurity
@Profile("!benchmark")
public class ActuatorSecurityConfig {

	private static final String ID = "[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}";

	private static final String PAIR = "/" + ID + "/" + ID;

	private static final String LIKE = "/likes/" + ID + "/(?:tweets|replies)/" + ID;

	private static final Pattern LOOKUP = Pattern.compile("/follows/" + ID + "/profile-interactions"
			+ "|/likes/counts|/(?:replies|retweets)/tweet/counts|/replies/tweet/top|/tweets/interactions");

	private static final Pattern CREATE = Pattern.compile("/follows" + PAIR + "|" + LIKE + "|/(?:replies|retweets)/" + ID);

	private static final Pattern UPDATE = Pattern.compile("/follows" + PAIR + "/(?:PENDING|ACCEPTED|REJECTED)"
			+ "|/(?:replies|retweets)" + PAIR);

	private static final Pattern REMOVE = Pattern.compile("/(?:follows|replies|retweets)" + PAIR + "|" + LIKE);

	private static final Pattern BEARER = Pattern.compile("(?i:Bearer) [a-zA-Z0-9._~+/-]+=*");

	@Bean
	@Order(1)
	public SecurityFilterChain actuatorSecurityFilterChain(HttpSecurity http,
			@Value("${app.actuator.username}") String username,
			@Value("${app.actuator.password}") String password) {
		BCryptPasswordEncoder encoder = new BCryptPasswordEncoder();
		UserDetails actuator = User.withUsername(username)
			.password(encoder.encode(password))
			.roles("ACTUATOR")
			.build();
		DaoAuthenticationProvider provider = new DaoAuthenticationProvider(new InMemoryUserDetailsManager(actuator));
		provider.setPasswordEncoder(encoder);
		try {
			return http.securityMatcher(EndpointRequest.toAnyEndpoint().excluding("health", "info"))
				.authorizeHttpRequests(requests -> requests.anyRequest().hasRole("ACTUATOR"))
				.httpBasic(Customizer.withDefaults())
				.authenticationManager(new ProviderManager(provider))
				.sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
				.build();
		}
		catch (Exception ex) {
			throw new IllegalStateException("Failed to configure security filter chain", ex);
		}
	}

	@Bean
	@Order(2)
	public SecurityFilterChain appSecurityFilterChain(HttpSecurity http) {
		try {
			return http.authorizeHttpRequests(requests -> requests.anyRequest().permitAll())
				.csrf(csrf -> csrf.requireCsrfProtectionMatcher(ActuatorSecurityConfig::requiresToken))
				.build();
		}
		catch (Exception ex) {
			throw new IllegalStateException("Failed to configure security filter chain", ex);
		}
	}

	// Start with Spring's unsafe methods. Browser sessions and unknown operations always need a token.
	private static boolean requiresToken(HttpServletRequest request) {
		if (!CsrfFilter.DEFAULT_CSRF_MATCHER.matches(request)) {
			return false;
		}
		String path = request.getRequestURI().substring(request.getContextPath().length());
		boolean lookup = "POST".equals(request.getMethod()) && LOOKUP.matcher(path).matches();
		boolean mutation = switch (request.getMethod()) {
			case "POST" -> CREATE.matcher(path).matches();
			case "PUT" -> UPDATE.matcher(path).matches();
			case "DELETE" -> REMOVE.matcher(path).matches();
			default -> false;
		};
		return !(lookup || mutation) || !statelessCaller(request, lookup);
	}

	// Only read-only batch lookups accept internal JSON without a gateway-validated bearer.
	private static boolean statelessCaller(HttpServletRequest request, boolean lookup) {
		if (request.getHeader(HttpHeaders.COOKIE) != null || request.isRequestedSessionIdFromURL()
				|| request.getSession(false) != null || request.getUserPrincipal() != null) {
			return false;
		}
		var sites = request.getHeaders("Sec-Fetch-Site");
		String site = sites.hasMoreElements() ? sites.nextElement() : null;
		if (sites.hasMoreElements() || "cross-site".equalsIgnoreCase(site)) {
			return false;
		}
		var credentials = request.getHeaders(HttpHeaders.AUTHORIZATION);
		if (credentials.hasMoreElements()) {
			String value = credentials.nextElement();
			return !credentials.hasMoreElements() && BEARER.matcher(value).matches();
		}
		if (!lookup || site != null || request.getHeader(HttpHeaders.ORIGIN) != null
				|| request.getHeader(HttpHeaders.REFERER) != null) {
			return false;
		}
		var types = request.getHeaders(HttpHeaders.CONTENT_TYPE);
		return types.hasMoreElements() && "application/json".equalsIgnoreCase(types.nextElement().split(";", 2)[0].trim())
				&& !types.hasMoreElements();
	}

}
