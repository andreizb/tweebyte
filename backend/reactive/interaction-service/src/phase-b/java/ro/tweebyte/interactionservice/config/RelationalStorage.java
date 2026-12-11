/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.config;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;

import ro.tweebyte.storage.RelationalConfiguration;

/** Maps ordered media references and identifiers for the selected service schema. */
@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(name = "tweebyte.database.json-media", havingValue = "true")
@Import(RelationalConfiguration.class)
public class RelationalStorage {
}
