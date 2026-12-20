/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.data.redis.core.ReactiveRedisTemplate;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

@SpringBootTest(properties = "spring.data.redis.repositories.enabled=false")
class TweetServiceApplicationTests {

	@MockitoBean
	private ReactiveRedisTemplate<String, String> reactiveRedisTemplate;

	@Test
	void contextLoads() {
	}

}
