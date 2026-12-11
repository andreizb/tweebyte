/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.metrics;

/**
 * Low-cardinality server-side terminal outcome for an SSE stream.
 *
 * <p>
 * Note that {@link #COMPLETED} records that the server finished generating and handing
 * all events to {@code SseEmitter.send()} and invoked {@code SseEmitter.complete()}; it
 * is <strong>not</strong> proof that the client received or parsed the entire SSE body
 * (socket buffers, proxies, or client disconnects after {@code complete()} can still
 * truncate delivery).
 *
 * @author Andrei Zbarcea
 */
public enum StreamTerminalOutcome {

	/**
	 * Server finished sending all scheduled SSE events and invoked
	 * {@code SseEmitter.complete()} before any error, cancellation, or rejection.
	 */
	COMPLETED("completed"),

	/**
	 * Stream terminated due to an upstream error, tool failure, write {@code IOException},
	 * servlet emitter error callback, or runtime exception.
	 */
	FAILED("failed"),

	/**
	 * Stream terminated via {@code SseEmitter.onTimeout} or premature
	 * {@code SseEmitter.onCompletion} before server completion, failure, or rejection.
	 */
	CANCELLED("cancelled"),

	/**
	 * {@code streamExecutor.execute(...)} threw {@code RejectedExecutionException},
	 * either before the first event or on a mid-stream write burst in {@code handoff}
	 * mode.
	 */
	REJECTED("rejected");

	private final String tagValue;

	StreamTerminalOutcome(String tagValue) {
		this.tagValue = tagValue;
	}

	/**
	 * Returns the lowercase Prometheus tag value for this terminal outcome.
	 * @return {@code "completed"}, {@code "failed"}, {@code "cancelled"}, or
	 * {@code "rejected"}
	 */
	public String tagValue() {
		return this.tagValue;
	}

}
