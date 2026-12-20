/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.storage;

import java.util.ArrayList;

import io.r2dbc.spi.ConnectionFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.data.r2dbc.convert.R2dbcCustomConversions;
import org.springframework.data.r2dbc.dialect.DialectResolver;
import org.springframework.data.r2dbc.mapping.R2dbcMappingContext;
import org.springframework.data.relational.RelationalManagedTypes;
import org.springframework.data.relational.core.mapping.DefaultNamingStrategy;
import org.springframework.data.relational.core.mapping.NamingStrategy;

@Configuration(proxyBeanMethods = false)
public class RelationalConfiguration {
	@Bean
	R2dbcCustomConversions r2dbcCustomConversions(@Qualifier("connectionFactory") ConnectionFactory factory,
			@Value("${tweebyte.database.binary-uuid:false}") boolean binary,
			@Value("${tweebyte.database.json-media:false}") boolean jsonMedia) {
		var codecs = new ArrayList<>();
		codecs.add(RelationalValues.UuidFromRow.INSTANCE);
		if (binary) {
			codecs.addAll(RelationalValues.binaryConverters());
		}
		if (jsonMedia) {
			codecs.add(JsonMediaIds.Writer.INSTANCE);
			codecs.add(JsonMediaIds.Reader.INSTANCE);
		}
		return R2dbcCustomConversions.of(DialectResolver.getDialect(factory), codecs);
	}

	@Bean
	@ConditionalOnProperty(name = "tweebyte.database.engine", havingValue = "oracle")
	R2dbcMappingContext r2dbcMappingContext(ObjectProvider<NamingStrategy> naming, R2dbcCustomConversions conversions,
			RelationalManagedTypes types) {
		var mapping = new R2dbcMappingContext(naming.getIfAvailable(() -> DefaultNamingStrategy.INSTANCE));
		mapping.setForceQuote(false);
		mapping.setSimpleTypeHolder(conversions.getSimpleTypeHolder());
		mapping.setManagedTypes(types);
		return mapping;
	}
}
