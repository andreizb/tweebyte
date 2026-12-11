/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.metrics;

import java.util.function.LongSupplier;

import ro.tweebyte.tweetservice.service.ai.StreamDispatchMode;

/**
 * Coordinates terminal outcomes and worker occupancy for one SSE stream.
 * <ol>
 * <li>Each SSE stream claims at most one {@link StreamTerminalOutcome}, even under
 * competing emitter, upstream, timer, tool, or rejection callbacks.</li>
 * <li>Actual occupied time on {@code streamExecutor} is summed across all of the stream's
 * worker task slices (excluding executor queue wait, off-worker waits, and W2's separate
 * {@code httpClientExecutor} thread) and published together with the terminal counter
 * strictly <em>after</em> the final active slice finishes — including when external
 * termination races with an in-flight blocking write.</li>
 * </ol>
 *
 * @author Andrei Zbarcea
 */
public final class StreamExecutionTracker {

	/** Sentinel returned by {@link #onSliceStart()} when the stream already terminated. */
	public static final long SLICE_SKIPPED = -1L;

	private final StreamWorkload workload;

	private final StreamDispatchMode arm;

	private final AiLatencyMetrics metrics;

	private final LongSupplier clock;

	private long occupiedNanos;

	private int activeSlices;

	private StreamTerminalOutcome terminalOutcome;

	private volatile boolean terminated;

	StreamExecutionTracker(StreamWorkload workload, StreamDispatchMode arm, AiLatencyMetrics metrics) {
		this(workload, arm, metrics, System::nanoTime);
	}

	StreamExecutionTracker(StreamWorkload workload, StreamDispatchMode arm, AiLatencyMetrics metrics,
			LongSupplier clock) {
		this.workload = workload;
		this.arm = arm;
		this.metrics = metrics;
		this.clock = clock;
	}

	/**
	 * Returns whether a terminal outcome has already been claimed for this stream.
	 * @return {@code true} after the first {@link #markTerminal(StreamTerminalOutcome)}
	 */
	public boolean isTerminated() {
		return this.terminated;
	}

	/**
	 * Marks entry into a {@code streamExecutor} worker task slice.
	 * @return slice start timestamp in nanoseconds, or {@link #SLICE_SKIPPED} if a
	 * terminal outcome was already claimed before this slice began
	 */
	public synchronized long onSliceStart() {
		if (this.terminalOutcome != null) {
			return SLICE_SKIPPED;
		}
		this.activeSlices++;
		return this.clock.getAsLong();
	}

	/**
	 * Marks exit from a {@code streamExecutor} worker task slice, adding the slice's
	 * elapsed duration to this stream's occupied total. If a terminal outcome was claimed
	 * before or during this slice and no other slices remain active, publishes both the
	 * terminal counter and the per-stream worker residency timer.
	 * @param sliceStartNanos timestamp returned by the matching {@link #onSliceStart()}
	 */
	public void onSliceEnd(long sliceStartNanos) {
		long sliceNanos = Math.max(0L, this.clock.getAsLong() - sliceStartNanos);
		StreamTerminalOutcome outcomeToRecord = null;
		long totalOccupiedNanos = 0L;
		synchronized (this) {
			this.occupiedNanos += sliceNanos;
			this.activeSlices--;
			if (this.terminalOutcome != null && this.activeSlices == 0) {
				outcomeToRecord = this.terminalOutcome;
				totalOccupiedNanos = this.occupiedNanos;
			}
		}
		if (outcomeToRecord != null) {
			this.metrics.recordStreamTerminal(this.workload, this.arm, outcomeToRecord, totalOccupiedNanos);
		}
	}

	/**
	 * Attempts to claim the single terminal outcome for this stream. If no worker slice
	 * is currently active, publishes the terminal counter and accumulated per-stream
	 * worker residency immediately; if a slice is active, defers publication until
	 * {@link #onSliceEnd(long)} completes the final slice.
	 * @param outcome terminal outcome to claim
	 * @return {@code true} if this call claimed the stream's sole terminal outcome,
	 * {@code false} if a competing outcome already won
	 */
	public boolean markTerminal(StreamTerminalOutcome outcome) {
		boolean claimed = false;
		StreamTerminalOutcome outcomeToRecord = null;
		long totalOccupiedNanos = 0L;
		synchronized (this) {
			if (this.terminalOutcome == null) {
				this.terminalOutcome = outcome;
				this.terminated = true;
				claimed = true;
				if (this.activeSlices == 0) {
					outcomeToRecord = outcome;
					totalOccupiedNanos = this.occupiedNanos;
				}
			}
		}
		if (outcomeToRecord != null) {
			this.metrics.recordStreamTerminal(this.workload, this.arm, outcomeToRecord, totalOccupiedNanos);
		}
		return claimed;
	}

}
