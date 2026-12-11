/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.config;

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
import org.springframework.security.web.util.matcher.AndRequestMatcher;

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
			var browserWrites = new AndRequestMatcher(CsrfFilter.DEFAULT_CSRF_MATCHER,
					ActuatorSecurityConfig::requiresBrowserToken);
			return http.authorizeHttpRequests(requests -> requests.anyRequest().permitAll())
				.csrf(csrf -> csrf.requireCsrfProtectionMatcher(browserWrites))
				.build();
		}
		catch (Exception ex) {
			throw new IllegalStateException("Failed to configure security filter chain", ex);
		}
	}

	private static boolean requiresBrowserToken(HttpServletRequest request) {
		String site = request.getHeader("Sec-Fetch-Site");
		// Both gateways strip cookies and forward the verified bearer header to the service.
		if (request.getHeader(HttpHeaders.COOKIE) != null || request.isRequestedSessionIdFromURL()
				|| request.getSession(false) != null || request.getUserPrincipal() != null || "cross-site".equals(site)) {
			return true;
		}
		String authorization = request.getHeader(HttpHeaders.AUTHORIZATION);
		if (authorization != null) {
			return !authorization.regionMatches(true, 0, "Bearer ", 0, 7) || authorization.substring(7).isBlank();
		}
		return site != null || request.getHeader(HttpHeaders.ORIGIN) != null
				|| request.getHeader(HttpHeaders.REFERER) != null;
	}

}
