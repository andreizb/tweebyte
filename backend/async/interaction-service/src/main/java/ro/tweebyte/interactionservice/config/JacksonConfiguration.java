/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.config;

import com.fasterxml.jackson.databind.Module;
import com.fasterxml.jackson.module.blackbird.BlackbirdModule;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Registers the Jackson 2 Blackbird module for compatibility mappers. Boot 4's HTTP
 * mapper uses Jackson 3; cache and explicit Jackson 2 mappers keep their existing format.
 *
 * @author Andrei Zbarcea
 */
@Configuration
public class JacksonConfiguration {

	@Bean
	public Module blackbirdModule() {
		return new BlackbirdModule();
	}

}
