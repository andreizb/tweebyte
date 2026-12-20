/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import io.micrometer.core.instrument.binder.MeterBinder;
import jakarta.persistence.EntityManagerFactory;
import org.hibernate.SessionFactory;
import org.hibernate.stat.Statistics;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;

@Configuration
@Profile("shelf-l2")
class ShelfCacheMetrics {

	@Bean
	MeterBinder shelfCacheCounters(EntityManagerFactory factory) {
		Statistics stats = factory.unwrap(SessionFactory.class).getStatistics();
		return registry -> {
			registry.gauge("shelf.orm.cache.hits", stats, Statistics::getSecondLevelCacheHitCount);
			registry.gauge("shelf.orm.cache.misses", stats, Statistics::getSecondLevelCacheMissCount);
			registry.gauge("shelf.orm.cache.puts", stats, Statistics::getSecondLevelCachePutCount);
		};
	}

}
