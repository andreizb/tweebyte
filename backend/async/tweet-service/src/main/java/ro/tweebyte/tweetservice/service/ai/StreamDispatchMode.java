/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.service.ai;

import java.util.Locale;

/**
 * Execution mode for async MVC SSE streaming endpoints ({@code W0}, {@code W1},
 * {@code W2}).
 *
 * <ul>
 * <li>{@link #PINNED} (default): holds one {@code streamExecutor} platform worker for the
 * entire stream lifetime while blocking on {@code Thread.sleep}, {@code Flux.toStream()},
 * and W2's {@code CompletableFuture.join()}.</li>
 * <li>{@link #HANDOFF} (opt-in): releases {@code streamExecutor} workers while awaiting
 * W0 inter-chunk timers, W1/W2 upstream tokens, and W2's tool future, dispatching only
 * serialized blocking {@code SseEmitter.send()} / completion bursts onto
 * {@code streamExecutor}.</li>
 * </ul>
 *
 * @author Andrei Zbarcea
 */
public enum StreamDispatchMode {

	/** Default baseline: one platform worker pinned per open stream. */
	PINNED("pinned"),

	/** Opt-in comparator: release stream workers between events and tool waits. */
	HANDOFF("handoff");

	private final String propertyValue;

	StreamDispatchMode(String propertyValue) {
		this.propertyValue = propertyValue;
	}

	/**
	 * Returns the lowercase configuration property value for this mode.
	 * @return {@code "pinned"} or {@code "handoff"}
	 */
	public String propertyValue() {
		return this.propertyValue;
	}

	/**
	 * Parses {@code app.concurrency.stream.dispatch-mode} strictly so typos fail fast
	 * instead of silently falling back to the baseline mode.
	 * @param raw configured property value
	 * @return the parsed {@link StreamDispatchMode}
	 * @throws IllegalArgumentException if {@code raw} is not {@code pinned} or
	 * {@code handoff}
	 */
	public static StreamDispatchMode fromProperty(String raw) {
		if ("pinned".equals(raw)) {
			return PINNED;
		}
		if ("handoff".equals(raw)) {
			return HANDOFF;
		}
		if (raw != null) {
			String normalized = raw.trim().toLowerCase(Locale.ROOT);
			if ("pinned".equals(normalized)) {
				return PINNED;
			}
			if ("handoff".equals(normalized)) {
				return HANDOFF;
			}
		}
		throw new IllegalArgumentException(
				"Unsupported app.concurrency.stream.dispatch-mode='" + raw + "'; expected 'pinned' or 'handoff'");
	}

}
