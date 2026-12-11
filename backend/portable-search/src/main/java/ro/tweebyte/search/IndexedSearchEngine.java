/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.search;

import java.util.Set;

import org.springframework.context.annotation.Condition;
import org.springframework.context.annotation.ConditionContext;
import org.springframework.core.type.AnnotatedTypeMetadata;

public final class IndexedSearchEngine implements Condition {
	private static final Set<String> ENGINES = Set.of("oracle", "sqlserver", "mysql", "mariadb");

	@Override
	public boolean matches(ConditionContext context, AnnotatedTypeMetadata metadata) {
		return ENGINES.contains(context.getEnvironment().getProperty("tweebyte.database.engine", "postgresql"));
	}
}
