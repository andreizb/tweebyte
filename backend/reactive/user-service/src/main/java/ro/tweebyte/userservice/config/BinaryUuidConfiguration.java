/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.config;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;

import ro.tweebyte.storage.RelationalConfiguration;

/**
 * Enables RAW(16) and BINARY(16) UUIDs for the user store.
 *
 * @author Tweebyte contributors
 */
@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(name = "tweebyte.database.binary-uuid", havingValue = "true")
@Import(RelationalConfiguration.class)
public class BinaryUuidConfiguration {
}
