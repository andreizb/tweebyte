/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.metrics;

/**
 * Low-cardinality SSE workload identifier for server-side stream terminal and worker
 * residency metrics.
 *
 * @author Andrei Zbarcea
 */
public enum StreamWorkload {

	/** Non-AI scripted SSE baseline ({@code /mock-stream}). */
	W0("w0"),

	/** Chat token SSE workload ({@code /summarize}). */
	W1("w1"),

	/** Chat token + mid-stream tool SSE workload ({@code /summarize-with-tool}). */
	W2("w2");

	private final String tagValue;

	StreamWorkload(String tagValue) {
		this.tagValue = tagValue;
	}

	/**
	 * Returns the lowercase Prometheus tag value for this workload.
	 * @return {@code "w0"}, {@code "w1"}, or {@code "w2"}
	 */
	public String tagValue() {
		return this.tagValue;
	}

}
