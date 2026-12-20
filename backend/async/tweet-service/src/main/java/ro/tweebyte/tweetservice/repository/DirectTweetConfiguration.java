/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import org.springframework.boot.autoconfigure.condition.ConditionalOnExpression;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;

@Configuration(proxyBeanMethods = false)
@ConditionalOnExpression(DirectTweetConfiguration.ENABLED)
class DirectTweetConfiguration {

	static final String ENABLED = "'${tweebyte.persistence.api:spring-jpa}' matches 'entity-manager|hibernate-session'";

	@Bean
	@Primary
	OrmTweetStore directTweets(EntityManagerTweetAccess database) {
		return new OrmTweetStore(database);
	}

	@Bean
	@Primary
	OrmTweetRelations directRelations(EntityManagerTweetAccess database) {
		return new OrmTweetRelations(database);
	}

	@Bean
	@Primary
	@ConditionalOnProperty(name = "tweebyte.database.engine", havingValue = "postgresql", matchIfMissing = true)
	TweetSearch directPostgresSearch(OrmTweetStore store) {
		return store::findBySimilarity;
	}

}
