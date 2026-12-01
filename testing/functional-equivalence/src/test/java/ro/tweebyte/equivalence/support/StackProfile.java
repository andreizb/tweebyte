/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.equivalence.support;

import java.util.Locale;

/**
 * Which stack the current Maven profile selected.
 *
 * Read from the `fe.stack` system property set by the failsafe configuration in pom.xml.
 * Defaults to async if absent (mirrors the POM default).
 */
public enum StackProfile {

	ASYNC, REACTIVE, JOOQ, QUARKUS, MICRONAUT, HIBERNATE_STAGE, HIBERNATE_MUTINY;

	public static StackProfile current() {
		String s = System.getProperty("fe.stack", "async").trim().toLowerCase(Locale.ROOT);
		return switch (s) {
			case "reactive" -> REACTIVE;
			case "jooq" -> JOOQ;
			case "quarkus" -> QUARKUS;
			case "micronaut" -> MICRONAUT;
			case "hibernate-stage" -> HIBERNATE_STAGE;
			case "hibernate-mutiny" -> HIBERNATE_MUTINY;
			case "async" -> ASYNC;
			default -> throw new IllegalArgumentException("Unsupported functional-equivalence profile: " + s
					+ ". Expected async, reactive, jooq, quarkus, micronaut, hibernate-stage, or hibernate-mutiny.");
		};
	}

	public String composeName() {
		return name().toLowerCase(Locale.ROOT).replace('_', '-');
	}

}
