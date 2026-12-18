/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.persistence.micronaut;

import java.net.URI;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;

import io.micronaut.context.ApplicationContext;
import io.r2dbc.spi.ConnectionFactory;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.persistence.spi.SqlSettings;

/**
 * Micronaut-owned R2DBC runtime used by the reactive Spring services' SQL provider.
 * The Micronaut Data repositories and SPI sessions resolve the same Micronaut-managed
 * {@link ConnectionFactory}; Spring transaction annotations do not cross this boundary.
 */
public final class MicronautDataSqlProvider implements AsyncSqlProvider {

	private final ApplicationContext context;
	private final ConnectionFactory connectionFactory;
	private final MicronautDataRepositories repositories;

	private MicronautDataSqlProvider(ApplicationContext context) {
		this.context = context;
		this.connectionFactory = context.getBean(ConnectionFactory.class);
		this.repositories = new MicronautDataRepositories(context);
	}

	/** Opens a Micronaut context and its pooled PostgreSQL R2DBC datasource. */
	public static MicronautDataSqlProvider open(SqlSettings settings) {
		Objects.requireNonNull(settings, "settings");
		Map<String, Object> properties = configuration(settings);
		ApplicationContext context = ApplicationContext.builder()
			.packages("ro.tweebyte.persistence.micronaut")
			.properties(properties)
			.start();
		try {
			return new MicronautDataSqlProvider(context);
		}
		catch (RuntimeException failure) {
			context.close();
			throw failure;
		}
	}

	/** Compile-time generated repositories sharing this provider's connection pool. */
	public MicronautDataRepositories repositories() {
		return this.repositories;
	}

	/** Metadata supplied by the single Micronaut-managed pool shared with Data repositories. */
	public String connectionFactoryMetadataName() {
		return this.connectionFactory.getMetadata().getName();
	}

	@Override
	public CompletionStage<Session> acquire() {
		return CompletableFuture.completedFuture(new MicronautDataSession(this.connectionFactory, this.repositories));
	}

	@Override
	public void close() {
		this.context.close();
	}

	private static Map<String, Object> configuration(SqlSettings settings) {
		URI uri = settings.uri();
		if (!"postgresql".equalsIgnoreCase(uri.getScheme()) && !"postgres".equalsIgnoreCase(uri.getScheme())) {
			throw new IllegalArgumentException("Micronaut Data provider requires a postgresql:// URI");
		}
		if (settings.maxPoolSize() < 1) {
			throw new IllegalArgumentException("maxPoolSize must be positive");
		}
		Map<String, Object> properties = new LinkedHashMap<>();
		properties.put("r2dbc.datasources.default.driver", "postgresql");
		properties.put("r2dbc.datasources.default.protocol", "postgresql");
		properties.put("r2dbc.datasources.default.host", uri.getHost());
		if (uri.getPort() >= 0) {
			properties.put("r2dbc.datasources.default.port", uri.getPort());
		}
		properties.put("r2dbc.datasources.default.database", database(uri));
		properties.put("r2dbc.datasources.default.username", settings.username());
		properties.put("r2dbc.datasources.default.password", settings.password());
		properties.put("r2dbc.datasources.default.dialect", "POSTGRES");
		properties.put("tweebyte.micronaut.pool.max-size", settings.maxPoolSize());
		if (settings.sslMode() != null && !settings.sslMode().isBlank()) {
			String mode = settings.sslMode().trim().toLowerCase(java.util.Locale.ROOT).replace('_', '-');
			if (!mode.equals("disable") && !mode.equals("allow") && !mode.equals("prefer")
					&& !mode.equals("require") && !mode.equals("verify-ca") && !mode.equals("verify-full")) {
				throw new IllegalArgumentException("Unsupported PostgreSQL SSL mode: " + settings.sslMode());
			}
			if (!mode.equals("disable")) {
				properties.put("r2dbc.datasources.default.options.sslMode", mode);
				properties.put("r2dbc.datasources.default.ssl", true);
			}
			if (settings.sslRootCertificate() != null && !settings.sslRootCertificate().isBlank()) {
				if (!mode.equals("verify-ca") && !mode.equals("verify-full")) {
					throw new IllegalArgumentException("sslRootCertificate requires verify-ca or verify-full mode");
				}
				properties.put("r2dbc.datasources.default.options.sslRootCert", settings.sslRootCertificate());
			}
		}
		else if (settings.sslRootCertificate() != null && !settings.sslRootCertificate().isBlank()) {
			throw new IllegalArgumentException("SSL root certificate requires an explicit sslMode");
		}
		return properties;
	}

	private static String database(URI uri) {
		if (uri.getHost() == null) {
			throw new IllegalArgumentException("PostgreSQL URI must include a host");
		}
		String path = uri.getPath();
		if (path == null || path.length() < 2) {
			throw new IllegalArgumentException("PostgreSQL URI must include a database name");
		}
		return path.substring(1);
	}
}
