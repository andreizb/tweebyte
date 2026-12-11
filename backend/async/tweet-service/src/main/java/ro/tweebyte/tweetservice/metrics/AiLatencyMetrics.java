/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.metrics;

import java.time.Duration;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.TimeUnit;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import org.springframework.stereotype.Component;

import ro.tweebyte.tweetservice.service.ai.StreamDispatchMode;

/**
 * Latency timers for the AI streaming surface plus low-cardinality server-side stream
 * terminal counters and per-stream {@code streamExecutor} worker residency timers across
 * {@code W0}/{@code W1}/{@code W2} and both {@code pinned}/{@code handoff} arms.
 *
 * <p>
 * The end-to-end timer is split by an {@code outcome} tag so success and error
 * distributions can be analysed separately downstream — a fast 5xx from
 * {@code AbortPolicy} would otherwise be averaged into the success p99 and mask the
 * actual successful-request latency cliff. Outcomes use the conventional Micrometer
 * values {@code success}, {@code error}, {@code cancel}.
 *
 * @author Andrei Zbarcea
 */
@Component
public class AiLatencyMetrics {

	/** Outcome tag value for a stream that completed normally. */
	public static final String OUTCOME_SUCCESS = "success";

	/** Outcome tag value for a stream that terminated with an error. */
	public static final String OUTCOME_ERROR = "error";

	/** Outcome tag value for a stream the client cancelled before completion. */
	public static final String OUTCOME_CANCEL = "cancel";

	private final MeterRegistry registry;

	private final Timer ttftTimer;

	private final Timer itlTimer;

	private final Timer toolCallTimer;

	private final Timer serializeTimer;

	// Pre-register the three outcome variants of the e2e timer at startup so they
	// appear in /actuator/prometheus from the first scrape (Micrometer registry
	// also caches lookups, but eager registration avoids a missing-series race
	// for very-short-lived runs that hit only one outcome).
	private final Timer endToEndSuccess;

	private final Timer endToEndError;

	private final Timer endToEndCancel;

	private final Map<StreamSeriesKey, Counter> streamTerminalCounters;

	private final Map<StreamSeriesKey, Timer> streamWorkerResidencyTimers;

	public AiLatencyMetrics(MeterRegistry registry) {
		this.registry = registry;
		this.ttftTimer = Timer.builder("tweebyte.ai.ttft")
			.description("Time to first token on AI streaming responses")
			.publishPercentiles(0.5, 0.95, 0.99, 0.999)
			.publishPercentileHistogram()
			.register(registry);
		this.itlTimer = Timer.builder("tweebyte.ai.itl")
			.description("Inter-token latency on AI streaming responses")
			.publishPercentiles(0.5, 0.95, 0.99, 0.999)
			.publishPercentileHistogram()
			.register(registry);
		this.toolCallTimer = Timer.builder("tweebyte.ai.tool")
			.description("Tool sub-call duration during AI generation")
			.publishPercentiles(0.5, 0.95, 0.99, 0.999)
			.publishPercentileHistogram()
			.register(registry);
		this.serializeTimer = Timer.builder("tweebyte.ai.serialize")
			.description("Per-event SSE serialization + flush duration")
			.publishPercentiles(0.5, 0.95, 0.99, 0.999)
			.publishPercentileHistogram()
			.register(registry);
		this.endToEndSuccess = e2eTimer(OUTCOME_SUCCESS);
		this.endToEndError = e2eTimer(OUTCOME_ERROR);
		this.endToEndCancel = e2eTimer(OUTCOME_CANCEL);
		Map<StreamSeriesKey, Counter> terminalCounters = new HashMap<>();
		Map<StreamSeriesKey, Timer> residencyTimers = new HashMap<>();
		for (StreamWorkload workload : StreamWorkload.values()) {
			for (StreamDispatchMode arm : StreamDispatchMode.values()) {
				for (StreamTerminalOutcome outcome : StreamTerminalOutcome.values()) {
					StreamSeriesKey key = new StreamSeriesKey(workload, arm, outcome);
					terminalCounters.put(key, Counter.builder("tweebyte.stream.terminal")
						.description("Server-side terminal SSE stream count recorded once per stream "
								+ "(completed means the server finished sending events and invoked SseEmitter.complete, "
								+ "not proof of full client receipt)")
						.tag("workload", workload.tagValue())
						.tag("arm", arm.propertyValue())
						.tag("outcome", outcome.tagValue())
						.register(registry));
					residencyTimers.put(key, Timer.builder("tweebyte.stream.worker.residency")
						.description("Actual occupied time on streamExecutor summed across task slices per SSE stream, "
								+ "recorded once after the final slice ends")
						.tag("workload", workload.tagValue())
						.tag("arm", arm.propertyValue())
						.tag("outcome", outcome.tagValue())
						.publishPercentiles(0.5, 0.95, 0.99)
						.register(registry));
				}
			}
		}
		this.streamTerminalCounters = Map.copyOf(terminalCounters);
		this.streamWorkerResidencyTimers = Map.copyOf(residencyTimers);
	}

	private Timer e2eTimer(String outcome) {
		return Timer.builder("tweebyte.ai.e2e")
			.description("End-to-end AI streaming request duration, tagged by outcome")
			.tag("outcome", outcome)
			.publishPercentiles(0.5, 0.95, 0.99, 0.999)
			.publishPercentileHistogram()
			.register(this.registry);
	}

	/**
	 * Creates a per-stream execution tracker for server-side terminal counting and
	 * multi-slice {@code streamExecutor} worker residency measurement.
	 * @param workload the SSE workload ({@code W0}, {@code W1}, or {@code W2})
	 * @param arm dispatch mode ({@code pinned} or {@code handoff})
	 * @return a fresh tracker bound to this metrics instance
	 */
	public StreamExecutionTracker newStreamTracker(StreamWorkload workload, StreamDispatchMode arm) {
		return new StreamExecutionTracker(workload, arm, this);
	}

	void recordStreamTerminal(StreamWorkload workload, StreamDispatchMode arm, StreamTerminalOutcome outcome,
			long occupiedNanos) {
		StreamSeriesKey key = new StreamSeriesKey(workload, arm, outcome);
		this.streamTerminalCounters.get(key).increment();
		this.streamWorkerResidencyTimers.get(key).record(occupiedNanos, TimeUnit.NANOSECONDS);
	}

	public void recordTtft(Duration d) {
		this.ttftTimer.record(d);
	}

	public void recordItl(Duration d) {
		this.itlTimer.record(d);
	}

	public void recordToolCall(Duration d) {
		this.toolCallTimer.record(d);
	}

	public void recordSerialize(Duration d) {
		this.serializeTimer.record(d);
	}

	public void recordEndToEnd(Duration d, String outcome) {
		Timer t = switch (outcome) {
			case OUTCOME_ERROR -> this.endToEndError;
			case OUTCOME_CANCEL -> this.endToEndCancel;
			default -> this.endToEndSuccess;
		};
		t.record(d);
	}

	private record StreamSeriesKey(StreamWorkload workload, StreamDispatchMode arm, StreamTerminalOutcome outcome) {
	}

}
