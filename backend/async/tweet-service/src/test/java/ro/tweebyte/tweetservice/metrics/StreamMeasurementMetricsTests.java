/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.metrics;

import java.io.IOException;
import java.util.ArrayDeque;
import java.util.List;
import java.util.Map;
import java.util.Queue;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.Consumer;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.FunctionCounter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import io.micrometer.prometheusmetrics.PrometheusConfig;
import io.micrometer.prometheusmetrics.PrometheusMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.ai.chat.client.ChatClient;
import org.springframework.ai.chat.messages.AssistantMessage;
import org.springframework.ai.chat.metadata.ChatGenerationMetadata;
import org.springframework.ai.chat.model.ChatModel;
import org.springframework.ai.chat.model.ChatResponse;
import org.springframework.ai.chat.model.Generation;
import org.springframework.ai.chat.prompt.Prompt;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import reactor.core.Disposable;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Sinks;
import reactor.core.scheduler.Scheduler;

import ro.tweebyte.tweetservice.client.UserClient;
import ro.tweebyte.tweetservice.config.ThreadConfiguration;
import ro.tweebyte.tweetservice.controller.AiController;
import ro.tweebyte.tweetservice.model.UserDto;
import ro.tweebyte.tweetservice.service.ai.StreamDispatchMode;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.mock;

/**
 * Deterministic tests for symmetric {@code pinned}/{@code handoff} stream measurement
 * instrumentation across {@code W0}, {@code W1}, and {@code W2}: low-cardinality terminal
 * counters, per-stream multi-slice {@code streamExecutor} worker residency, racing
 * termination during blocking writes, pre-first-event and mid-stream rejections, and
 * cumulative pool busy seconds.
 */
class StreamMeasurementMetricsTests {

	@Test
	void prometheusExpositionMatchesLowCardinalityContractAndTracksBusyTime() throws Exception {
		PrometheusMeterRegistry promRegistry = new PrometheusMeterRegistry(PrometheusConfig.DEFAULT);
		AiLatencyMetrics aiMetrics = new AiLatencyMetrics(promRegistry);

		ThreadConfiguration threadConfig = new ThreadConfiguration();
		ReflectionTestUtils.setField(threadConfig, "streamPoolSize", 1);
		ReflectionTestUtils.setField(threadConfig, "streamQueueCapacity", 4);
		ReflectionTestUtils.setField(threadConfig, "streamRejectPolicy", "abort");
		ExecutorService streamExecutor = threadConfig.streamExecutor(promRegistry);
		PoolOccupancyMetrics poolMetrics = new PoolOccupancyMetrics(streamExecutor, promRegistry);
		ReflectionTestUtils.setField(poolMetrics, "streamRejectPolicy", "abort");
		ReflectionTestUtils.setField(poolMetrics, "streamDispatchMode", "handoff");
		poolMetrics.register();

		try {
			assertThat(streamExecutor).isInstanceOf(ThreadPoolExecutor.class);

			// All 3 x 2 x 4 = 24 low-cardinality terminal and residency series exist upfront.
			assertThat(promRegistry.find("tweebyte.stream.terminal").counters()).hasSize(24);
			assertThat(promRegistry.find("tweebyte.stream.worker.residency").timers()).hasSize(24);

			// Run two 35ms tasks back-to-back on the 1-thread executor; task 2 queues
			// for ~35ms behind task 1. Cumulative busy time must reflect ~70ms executed
			// across both tasks, excluding queue wait.
			CountDownLatch bothDone = new CountDownLatch(2);
			Runnable busyTask = () -> {
				sleepMillis(35L);
				bothDone.countDown();
			};
			streamExecutor.execute(busyTask);
			streamExecutor.execute(busyTask);
			assertThat(bothDone.await(5, TimeUnit.SECONDS)).isTrue();
			streamExecutor.submit(() -> null).get(5, TimeUnit.SECONDS);

			FunctionCounter busyCounter = promRegistry.find("tweebyte.pool.worker.busy").functionCounter();
			assertThat(busyCounter).isNotNull();
			assertThat(busyCounter.count()).isGreaterThanOrEqualTo(0.060);

			// Record one stream outcome so summary quantiles/count/sum render in Prometheus text.
			StreamExecutionTracker sample = aiMetrics.newStreamTracker(StreamWorkload.W0, StreamDispatchMode.HANDOFF);
			long start = sample.onSliceStart();
			sample.markTerminal(StreamTerminalOutcome.COMPLETED);
			sample.onSliceEnd(start);

			String scrape = promRegistry.scrape();
			assertThat(scrape)
				.contains("# TYPE tweebyte_stream_terminal_total counter")
				.contains("tweebyte_stream_terminal_total{arm=\"handoff\",outcome=\"completed\",workload=\"w0\"} 1.0")
				.contains("tweebyte_stream_terminal_total{arm=\"pinned\",outcome=\"rejected\",workload=\"w2\"} 0.0")
				.contains("# TYPE tweebyte_stream_worker_residency_seconds summary")
				.contains("tweebyte_stream_worker_residency_seconds_count{arm=\"handoff\",outcome=\"completed\",workload=\"w0\"} 1")
				.contains("tweebyte_stream_worker_residency_seconds_sum{arm=\"handoff\",outcome=\"completed\",workload=\"w0\"}")
				.contains("# TYPE tweebyte_stream_worker_residency_seconds_max gauge")
				.contains("tweebyte_stream_worker_residency_seconds_max{arm=\"handoff\",outcome=\"completed\",workload=\"w0\"}")
				.contains("tweebyte_stream_worker_residency_seconds{arm=\"handoff\",outcome=\"completed\",workload=\"w0\",quantile=\"0.99\"}")
				.contains("# TYPE tweebyte_pool_worker_busy_seconds_total counter")
				.contains("tweebyte_pool_worker_busy_seconds_total ")
				.contains("# TYPE tweebyte_pool_dispatch_mode_info gauge")
				.contains("tweebyte_pool_dispatch_mode_info{mode=\"handoff\"} 1");
		}
		finally {
			streamExecutor.shutdownNow();
		}
	}

	@Test
	void streamExecutionTrackerSumsSlicesAndDefersObservationUntilFinalSliceEnds() {
		SimpleMeterRegistry registry = new SimpleMeterRegistry();
		AiLatencyMetrics metrics = new AiLatencyMetrics(registry);
		AtomicLong fakeClock = new AtomicLong(10_000_000L);
		StreamExecutionTracker tracker = new StreamExecutionTracker(StreamWorkload.W2, StreamDispatchMode.HANDOFF,
				metrics, fakeClock::get);

		// Slice 1: 7 ms occupied.
		long s1 = tracker.onSliceStart();
		fakeClock.addAndGet(7_000_000L);
		tracker.onSliceEnd(s1);
		assertThat(totalTerminals(registry, StreamWorkload.W2, StreamDispatchMode.HANDOFF)).isEqualTo(0.0);

		// 183 ms off-worker gap (excluded).
		fakeClock.addAndGet(183_000_000L);

		// Overlapping slices 2 (13 ms) and 3 (15 ms) while markTerminal races mid-slice.
		long s2 = tracker.onSliceStart();
		fakeClock.addAndGet(10_000_000L);
		long s3 = tracker.onSliceStart();
		fakeClock.addAndGet(2_000_000L);

		assertThat(tracker.markTerminal(StreamTerminalOutcome.CANCELLED)).isTrue();
		assertThat(tracker.markTerminal(StreamTerminalOutcome.FAILED)).isFalse();
		assertThat(tracker.markTerminal(StreamTerminalOutcome.COMPLETED)).isFalse();
		assertThat(tracker.isTerminated()).isTrue();
		// No late slice may begin once terminal is claimed.
		assertThat(tracker.onSliceStart()).isEqualTo(StreamExecutionTracker.SLICE_SKIPPED);
		// Must NOT observe total while slices 2 and 3 are still active.
		assertThat(totalTerminals(registry, StreamWorkload.W2, StreamDispatchMode.HANDOFF)).isEqualTo(0.0);

		// Ending slice 2 still leaves slice 3 active -> still not observed.
		fakeClock.addAndGet(1_000_000L);
		tracker.onSliceEnd(s2);
		assertThat(totalTerminals(registry, StreamWorkload.W2, StreamDispatchMode.HANDOFF)).isEqualTo(0.0);

		// Ending final slice 3 publishes exact 7 + 13 + 15 = 35 ms once.
		fakeClock.addAndGet(12_000_000L);
		tracker.onSliceEnd(s3);

		assertThat(terminalCount(registry, StreamWorkload.W2, StreamDispatchMode.HANDOFF,
				StreamTerminalOutcome.CANCELLED))
			.isEqualTo(1.0);
		assertThat(totalTerminals(registry, StreamWorkload.W2, StreamDispatchMode.HANDOFF)).isEqualTo(1.0);
		Timer residency = residencyTimer(registry, StreamWorkload.W2, StreamDispatchMode.HANDOFF,
				StreamTerminalOutcome.CANCELLED);
		assertThat(residency.count()).isEqualTo(1L);
		assertThat(residency.totalTime(TimeUnit.NANOSECONDS)).isEqualTo(35_000_000.0);
	}

	@Test
	void normalCompletionSymmetryAndResidencyIncludesPinnedWaitsAndWritesButExcludesQueueAndOffWorkerWaits()
			throws Exception {
		ExecutorService singleWorker = namedPool(1, "residency-worker-");
		ExecutorService httpWorker = namedPool(1, "w2-http-worker-");
		try {
			// Warm up Spring AI ChatClient and Reactor schedulers once so cold classloading
			// does not skew the timing comparisons below on slower CI runners.
			TestAiController warmupCtrl = newController(fixedTokensModel(List.of("w")), new SimpleMeterRegistry(),
					mock(UserClient.class), singleWorker, "pinned");
			TestSseEmitter warmupEmitter = new TestSseEmitter();
			warmupCtrl.enqueueEmitter(warmupEmitter);
			warmupCtrl.summarize(Map.of("prompt", "warmup"));
			assertThat(warmupEmitter.awaitDone(5)).isTrue();
			drainBarrier(singleWorker);

			// 1) Queue wait exclusion in pinned W1: hog sole worker for 80ms while a fast
			// stream queues behind it. Residency must exclude the 80ms queue wait (e2e - residency >= 60ms).
			SimpleMeterRegistry queueReg = new SimpleMeterRegistry();
			TestAiController queueCtrl = newController(fixedTokensModel(List.of("q0", "q1")), queueReg,
					mock(UserClient.class), singleWorker, "pinned");
			CountDownLatch hogEntered = new CountDownLatch(1);
			CountDownLatch releaseHog = new CountDownLatch(1);
			singleWorker.execute(() -> {
				hogEntered.countDown();
				awaitLatch(releaseHog);
			});
			assertThat(hogEntered.await(5, TimeUnit.SECONDS)).isTrue();

			TestSseEmitter queueEmitter = new TestSseEmitter();
			queueCtrl.enqueueEmitter(queueEmitter);
			queueCtrl.summarize(Map.of("prompt", "queued"));
			sleepMillis(80L);
			releaseHog.countDown();
			assertThat(queueEmitter.awaitDone(5)).isTrue();
			drainBarrier(singleWorker);

			assertThat(terminalCount(queueReg, StreamWorkload.W1, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.COMPLETED))
				.isEqualTo(1.0);
			assertThat(totalTerminals(queueReg, StreamWorkload.W1, StreamDispatchMode.PINNED)).isEqualTo(1.0);
			Timer queueResidency = residencyTimer(queueReg, StreamWorkload.W1, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.COMPLETED);
			assertThat(queueResidency.count()).isEqualTo(1L);
			double queueResMs = queueResidency.totalTime(TimeUnit.MILLISECONDS);
			double queueE2eMs = queueReg.get("tweebyte.ai.e2e")
				.tag("outcome", "success")
				.timer()
				.totalTime(TimeUnit.MILLISECONDS);
			assertThat(queueE2eMs - queueResMs).isGreaterThanOrEqualTo(60.0);

			// 2) W0: pinned includes held Thread.sleep (~75ms); handoff excludes off-worker timer waits.
			SimpleMeterRegistry w0PinnedReg = new SimpleMeterRegistry();
			TestAiController w0Pinned = newController(fixedTokensModel(List.of()), w0PinnedReg, mock(UserClient.class),
					singleWorker, "pinned");
			TestSseEmitter w0PinnedEmitter = new TestSseEmitter();
			w0Pinned.enqueueEmitter(w0PinnedEmitter);
			w0Pinned.mockStream(3, 25L);
			assertThat(w0PinnedEmitter.awaitDone(5)).isTrue();
			drainBarrier(singleWorker);
			assertThat(terminalCount(w0PinnedReg, StreamWorkload.W0, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.COMPLETED))
				.isEqualTo(1.0);
			double w0PinnedResMs = residencyTimer(w0PinnedReg, StreamWorkload.W0, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.COMPLETED)
				.totalTime(TimeUnit.MILLISECONDS);
			assertThat(w0PinnedResMs).isGreaterThanOrEqualTo(60.0);

			SimpleMeterRegistry w0HandoffReg = new SimpleMeterRegistry();
			TestAiController w0Handoff = newController(fixedTokensModel(List.of()), w0HandoffReg,
					mock(UserClient.class), singleWorker, "handoff");
			TestSseEmitter w0HandoffEmitter = new TestSseEmitter();
			w0Handoff.enqueueEmitter(w0HandoffEmitter);
			long w0HandoffStartNanos = System.nanoTime();
			w0Handoff.mockStream(3, 25L);
			assertThat(w0HandoffEmitter.awaitDone(5)).isTrue();
			double w0HandoffWallMs = (System.nanoTime() - w0HandoffStartNanos) / 1_000_000.0;
			drainBarrier(singleWorker);
			assertThat(terminalCount(w0HandoffReg, StreamWorkload.W0, StreamDispatchMode.HANDOFF,
					StreamTerminalOutcome.COMPLETED))
				.isEqualTo(1.0);
			assertThat(totalTerminals(w0HandoffReg, StreamWorkload.W0, StreamDispatchMode.HANDOFF)).isEqualTo(1.0);
			double w0HandoffResMs = residencyTimer(w0HandoffReg, StreamWorkload.W0, StreamDispatchMode.HANDOFF,
					StreamTerminalOutcome.COMPLETED)
				.totalTime(TimeUnit.MILLISECONDS);
			assertThat(w0HandoffWallMs - w0HandoffResMs).isGreaterThanOrEqualTo(50.0);

			// 3) W1 handoff: includes a 35ms blocking SseEmitter.send() write while excluding
			// an 80ms off-worker upstream wait between tokens.
			SimpleMeterRegistry w1HandoffReg = new SimpleMeterRegistry();
			Sinks.Many<String> w1Sink = Sinks.many().unicast().onBackpressureBuffer();
			TestAiController w1Handoff = newController(fluxModel(w1Sink.asFlux()), w1HandoffReg,
					mock(UserClient.class), singleWorker, "handoff");
			TestSseEmitter w1HandoffEmitter = new TestSseEmitter();
			w1HandoffEmitter.sleepInSendOnIndex(0, 35L);
			w1Handoff.enqueueEmitter(w1HandoffEmitter);
			w1Handoff.summarize(Map.of("prompt", "w1"));
			w1Sink.tryEmitNext("tok0");
			assertThat(w1HandoffEmitter.awaitSendCount(1, 5)).isTrue();
			drainBarrier(singleWorker);
			sleepMillis(80L);
			w1Sink.tryEmitNext("tok1");
			w1Sink.tryEmitComplete();
			assertThat(w1HandoffEmitter.awaitDone(5)).isTrue();
			drainBarrier(singleWorker);
			assertThat(terminalCount(w1HandoffReg, StreamWorkload.W1, StreamDispatchMode.HANDOFF,
					StreamTerminalOutcome.COMPLETED))
				.isEqualTo(1.0);
			double w1HandoffResMs = residencyTimer(w1HandoffReg, StreamWorkload.W1, StreamDispatchMode.HANDOFF,
					StreamTerminalOutcome.COMPLETED)
				.totalTime(TimeUnit.MILLISECONDS);
			double w1HandoffE2eMs = w1HandoffReg.get("tweebyte.ai.e2e")
				.tag("outcome", "success")
				.timer()
				.totalTime(TimeUnit.MILLISECONDS);
			assertThat(w1HandoffResMs).isGreaterThanOrEqualTo(30.0);
			assertThat(w1HandoffE2eMs - w1HandoffResMs).isGreaterThanOrEqualTo(60.0);

			// 4) W2: separate httpClientExecutor spends 70ms resolving user summary.
			// Pinned stream worker is held in .join() (>=55ms); handoff excludes the HTTP worker.
			UUID userId = UUID.randomUUID();
			UserDto alice = new UserDto();
			alice.setUserName("alice");
			UserClient slowHttpClient = mock(UserClient.class);
			given(slowHttpClient.getUserSummary(userId)).willAnswer(inv -> CompletableFuture.supplyAsync(() -> {
				sleepMillis(70L);
				return alice;
			}, httpWorker));

			SimpleMeterRegistry w2PinnedReg = new SimpleMeterRegistry();
			TestAiController w2Pinned = newController(fixedTokensModel(List.of("a", "b", "c")), w2PinnedReg,
					slowHttpClient, singleWorker, "pinned");
			ReflectionTestUtils.setField(w2Pinned, "toolCallAfterTokens", 1);
			TestSseEmitter w2PinnedEmitter = new TestSseEmitter();
			w2Pinned.enqueueEmitter(w2PinnedEmitter);
			w2Pinned.summarizeWithTool(userId, Map.of("prompt", "w2-pinned"));
			assertThat(w2PinnedEmitter.awaitDone(5)).isTrue();
			drainBarrier(singleWorker);
			assertThat(terminalCount(w2PinnedReg, StreamWorkload.W2, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.COMPLETED))
				.isEqualTo(1.0);
			assertThat(residencyTimer(w2PinnedReg, StreamWorkload.W2, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.COMPLETED)
				.totalTime(TimeUnit.MILLISECONDS))
				.isGreaterThanOrEqualTo(55.0);

			SimpleMeterRegistry w2HandoffReg = new SimpleMeterRegistry();
			TestAiController w2Handoff = newController(fixedTokensModel(List.of("a", "b", "c")), w2HandoffReg,
					slowHttpClient, singleWorker, "handoff");
			ReflectionTestUtils.setField(w2Handoff, "toolCallAfterTokens", 1);
			TestSseEmitter w2HandoffEmitter = new TestSseEmitter();
			w2Handoff.enqueueEmitter(w2HandoffEmitter);
			w2Handoff.summarizeWithTool(userId, Map.of("prompt", "w2-handoff"));
			assertThat(w2HandoffEmitter.awaitDone(5)).isTrue();
			drainBarrier(singleWorker);
			assertThat(terminalCount(w2HandoffReg, StreamWorkload.W2, StreamDispatchMode.HANDOFF,
					StreamTerminalOutcome.COMPLETED))
				.isEqualTo(1.0);
			assertThat(totalTerminals(w2HandoffReg, StreamWorkload.W2, StreamDispatchMode.HANDOFF)).isEqualTo(1.0);
			double w2HandoffResMs = residencyTimer(w2HandoffReg, StreamWorkload.W2, StreamDispatchMode.HANDOFF,
					StreamTerminalOutcome.COMPLETED)
				.totalTime(TimeUnit.MILLISECONDS);
			double w2HandoffE2eMs = w2HandoffReg.get("tweebyte.ai.e2e")
				.tag("outcome", "success")
				.timer()
				.totalTime(TimeUnit.MILLISECONDS);
			assertThat(w2HandoffE2eMs - w2HandoffResMs).isGreaterThanOrEqualTo(50.0);
		}
		finally {
			singleWorker.shutdownNow();
			httpWorker.shutdownNow();
		}
	}

	@Test
	void competingTerminalCallbacksAndTerminationRacingWithBlockingWriteRecordOnceAfterFinalSlice() throws Exception {
		ExecutorService singleWorker = namedPool(1, "race-worker-");
		UUID userId = UUID.randomUUID();
		UserDto bob = new UserDto();
		bob.setUserName("bob");
		UserClient userClient = mock(UserClient.class);
		given(userClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(bob));

		try {
			// Verify racing termination mid-blocking-send across ALL 6 (arm x workload) cells.
			for (StreamDispatchMode arm : StreamDispatchMode.values()) {
				for (StreamWorkload workload : StreamWorkload.values()) {
					SimpleMeterRegistry reg = new SimpleMeterRegistry();
					TestAiController ctrl = newController(fixedTokensModel(List.of("t0", "t1", "t2")), reg, userClient,
							singleWorker, arm.propertyValue());
					ReflectionTestUtils.setField(ctrl, "toolCallAfterTokens", 1);

					CountDownLatch sendEntered = new CountDownLatch(1);
					CountDownLatch releaseSend = new CountDownLatch(1);
					TestSseEmitter emitter = new TestSseEmitter();
					emitter.pauseOnIndex(0, sendEntered, releaseSend);
					ctrl.enqueueEmitter(emitter);

					if (workload == StreamWorkload.W0) {
						ctrl.mockStream(3, 1L);
					}
					else if (workload == StreamWorkload.W1) {
						ctrl.summarize(Map.of("prompt", "race"));
					}
					else {
						ctrl.summarizeWithTool(userId, Map.of("prompt", "race"));
					}

					assertThat(sendEntered.await(5, TimeUnit.SECONDS)).isTrue();
					sleepMillis(35L);
					// Fire competing callbacks WHILE send() is actively occupying streamExecutor.
					emitter.triggerTimeout();
					emitter.triggerCompletion();
					emitter.triggerError(new IOException("competing-error"));

					// Total must NOT be published yet while the blocking write slice is still active.
					assertThat(totalTerminals(reg, workload, arm)).isEqualTo(0.0);

					releaseSend.countDown();
					drainBarrier(singleWorker);

					// Exactly one terminal outcome (first winner: cancelled) + full write slice captured.
					assertThat(terminalCount(reg, workload, arm, StreamTerminalOutcome.CANCELLED)).isEqualTo(1.0);
					assertThat(totalTerminals(reg, workload, arm)).isEqualTo(1.0);
					Timer res = residencyTimer(reg, workload, arm, StreamTerminalOutcome.CANCELLED);
					assertThat(res.count()).isEqualTo(1L);
					assertThat(res.totalTime(TimeUnit.MILLISECONDS)).isGreaterThanOrEqualTo(30.0);
				}
			}

			// Normal completion followed by late competing callbacks stays completed == 1.
			SimpleMeterRegistry completeReg = new SimpleMeterRegistry();
			TestAiController completeCtrl = newController(fixedTokensModel(List.of("ok0")), completeReg, userClient,
					singleWorker, "pinned");
			TestSseEmitter completeEmitter = new TestSseEmitter();
			completeCtrl.enqueueEmitter(completeEmitter);
			completeCtrl.summarize(Map.of("prompt", "ok"));
			assertThat(completeEmitter.awaitDone(5)).isTrue();
			drainBarrier(singleWorker);
			completeEmitter.triggerTimeout();
			completeEmitter.triggerError(new IOException("late-err"));
			assertThat(terminalCount(completeReg, StreamWorkload.W1, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.COMPLETED))
				.isEqualTo(1.0);
			assertThat(totalTerminals(completeReg, StreamWorkload.W1, StreamDispatchMode.PINNED)).isEqualTo(1.0);

			// Pinned queued task skipped cleanly if emitter times out or errors before worker starts.
			CountDownLatch hogEntered = new CountDownLatch(1);
			CountDownLatch releaseHog = new CountDownLatch(1);
			singleWorker.execute(() -> {
				hogEntered.countDown();
				awaitLatch(releaseHog);
			});
			assertThat(hogEntered.await(5, TimeUnit.SECONDS)).isTrue();

			SimpleMeterRegistry skipReg = new SimpleMeterRegistry();
			TestAiController skipCtrl = newController(fixedTokensModel(List.of("never")), skipReg, userClient,
					singleWorker, "pinned");
			TestSseEmitter skippedTimeout = new TestSseEmitter();
			skipCtrl.enqueueEmitter(skippedTimeout);
			skipCtrl.summarize(Map.of("prompt", "skip-timeout"));
			skippedTimeout.triggerTimeout();

			TestSseEmitter skippedError = new TestSseEmitter();
			skipCtrl.enqueueEmitter(skippedError);
			skipCtrl.mockStream(2, 10L);
			skippedError.triggerError(new IOException("pre-start-err"));

			releaseHog.countDown();
			drainBarrier(singleWorker);
			assertThat(skippedTimeout.sendCount()).isEqualTo(0);
			assertThat(terminalCount(skipReg, StreamWorkload.W1, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.CANCELLED))
				.isEqualTo(1.0);
			assertThat(residencyTimer(skipReg, StreamWorkload.W1, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.CANCELLED)
				.totalTime(TimeUnit.NANOSECONDS))
				.isEqualTo(0.0);
			assertThat(terminalCount(skipReg, StreamWorkload.W0, StreamDispatchMode.PINNED,
					StreamTerminalOutcome.FAILED))
				.isEqualTo(1.0);
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void executorRejectionBeforeFirstEventAndMidStreamDistinguishedFromFailure() throws Exception {
		ThreadPoolExecutor abortPool = new ThreadPoolExecutor(1, 1, 60L, TimeUnit.SECONDS, new SynchronousQueue<>(),
				namedFactory("abort-pre-"), new ThreadPoolExecutor.AbortPolicy());
		ThreadPoolExecutor midPool = new ThreadPoolExecutor(1, 1, 60L, TimeUnit.SECONDS, new ArrayBlockingQueue<>(1),
				namedFactory("abort-mid-"), new ThreadPoolExecutor.AbortPolicy());
		CountDownLatch hogEntered = new CountDownLatch(1);
		CountDownLatch releaseHog = new CountDownLatch(1);
		UUID userId = UUID.randomUUID();
		UserDto dana = new UserDto();
		dana.setUserName("dana");

		try {
			// Occupy the sole worker on abortPool so every pre-first-event submission rejects.
			abortPool.execute(() -> {
				hogEntered.countDown();
				awaitLatch(releaseHog);
			});
			assertThat(hogEntered.await(5, TimeUnit.SECONDS)).isTrue();

			// 1) Pinned W0/W1/W2 pre-first-event rejection: rethrows RejectedExecutionException
			// and records outcome="rejected" with 0s residency.
			SimpleMeterRegistry pinnedReg = new SimpleMeterRegistry();
			TestAiController pinnedCtrl = newController(fixedTokensModel(List.of("t0", "t1")), pinnedReg,
					mock(UserClient.class), abortPool, "pinned");
			assertThatThrownBy(() -> pinnedCtrl.mockStream(2, 10L)).isInstanceOf(RejectedExecutionException.class);
			assertThatThrownBy(() -> pinnedCtrl.summarize(Map.of("prompt", "p")))
				.isInstanceOf(RejectedExecutionException.class);
			assertThatThrownBy(() -> pinnedCtrl.summarizeWithTool(userId, Map.of("prompt", "p")))
				.isInstanceOf(RejectedExecutionException.class);

			for (StreamWorkload workload : StreamWorkload.values()) {
				assertThat(terminalCount(pinnedReg, workload, StreamDispatchMode.PINNED,
						StreamTerminalOutcome.REJECTED))
					.isEqualTo(1.0);
				assertThat(totalTerminals(pinnedReg, workload, StreamDispatchMode.PINNED)).isEqualTo(1.0);
				assertThat(residencyTimer(pinnedReg, workload, StreamDispatchMode.PINNED,
						StreamTerminalOutcome.REJECTED)
					.totalTime(TimeUnit.NANOSECONDS))
					.isEqualTo(0.0);
			}

			// 2) Handoff W0/W1/W2 pre-first-event rejection: records outcome="rejected" (not failed)
			// with 0s residency.
			SimpleMeterRegistry handoffPreReg = new SimpleMeterRegistry();
			ManualTriggerScheduler preSched = new ManualTriggerScheduler();
			TestAiController handoffPreCtrl = newController(fixedTokensModel(List.of("t0", "t1")), handoffPreReg,
					mock(UserClient.class), abortPool, "handoff");
			ReflectionTestUtils.setField(handoffPreCtrl, "mockStreamScheduler", preSched);

			TestSseEmitter preW0 = new TestSseEmitter();
			handoffPreCtrl.enqueueEmitter(preW0);
			handoffPreCtrl.mockStream(2, 10L);
			preSched.fireNext();
			assertThat(preW0.awaitDone(5)).isTrue();

			TestSseEmitter preW1 = new TestSseEmitter();
			handoffPreCtrl.enqueueEmitter(preW1);
			handoffPreCtrl.summarize(Map.of("prompt", "p"));
			assertThat(preW1.awaitDone(5)).isTrue();

			TestSseEmitter preW2 = new TestSseEmitter();
			handoffPreCtrl.enqueueEmitter(preW2);
			handoffPreCtrl.summarizeWithTool(userId, Map.of("prompt", "p"));
			assertThat(preW2.awaitDone(5)).isTrue();

			for (StreamWorkload workload : StreamWorkload.values()) {
				assertThat(terminalCount(handoffPreReg, workload, StreamDispatchMode.HANDOFF,
						StreamTerminalOutcome.REJECTED))
					.isEqualTo(1.0);
				assertThat(totalTerminals(handoffPreReg, workload, StreamDispatchMode.HANDOFF)).isEqualTo(1.0);
				assertThat(residencyTimer(handoffPreReg, workload, StreamDispatchMode.HANDOFF,
						StreamTerminalOutcome.REJECTED)
					.totalTime(TimeUnit.NANOSECONDS))
					.isEqualTo(0.0);
			}

			// 3) Handoff W0/W1/W2 mid-stream rejection: chunk/token 0 runs a 25ms blocking send
			// slice, worker releases, pool saturates, next write burst rejects -> outcome="rejected"
			// with residency >= 20ms capturing the pre-rejection slice.
			SimpleMeterRegistry midReg = new SimpleMeterRegistry();
			ManualTriggerScheduler midSched = new ManualTriggerScheduler();

			// Mid-stream W0
			TestAiController midW0Ctrl = newController(fixedTokensModel(List.of()), midReg, mock(UserClient.class),
					midPool, "handoff");
			ReflectionTestUtils.setField(midW0Ctrl, "mockStreamScheduler", midSched);
			TestSseEmitter midW0Emitter = new TestSseEmitter();
			midW0Emitter.sleepInSendOnIndex(0, 25L);
			midW0Ctrl.enqueueEmitter(midW0Emitter);
			midW0Ctrl.mockStream(3, 10L);
			midSched.fireNext();
			assertThat(midW0Emitter.awaitSendCount(1, 5)).isTrue();
			assertThat(midSched.awaitPendingCount(1, 5)).isTrue();
			drainBarrier(midPool);
			PoolSaturation midW0Sat = saturateOneSlotPool(midPool);
			try {
				midSched.fireNext();
				assertThat(midW0Emitter.awaitDone(5)).isTrue();
			}
			finally {
				midW0Sat.releaseAndDrain();
			}

			// Mid-stream W1
			Sinks.Many<String> midW1Sink = Sinks.many().unicast().onBackpressureBuffer();
			TestAiController midW1Ctrl = newController(fluxModel(midW1Sink.asFlux()), midReg, mock(UserClient.class),
					midPool, "handoff");
			TestSseEmitter midW1Emitter = new TestSseEmitter();
			midW1Emitter.sleepInSendOnIndex(0, 25L);
			midW1Ctrl.enqueueEmitter(midW1Emitter);
			midW1Ctrl.summarize(Map.of("prompt", "mid-w1"));
			midW1Sink.tryEmitNext("t0");
			assertThat(midW1Emitter.awaitSendCount(1, 5)).isTrue();
			drainBarrier(midPool);
			PoolSaturation midW1Sat = saturateOneSlotPool(midPool);
			try {
				midW1Sink.tryEmitNext("t1");
				assertThat(midW1Emitter.awaitDone(5)).isTrue();
			}
			finally {
				midW1Sat.releaseAndDrain();
			}

			// Mid-stream W2
			Sinks.Many<String> midW2Sink = Sinks.many().unicast().onBackpressureBuffer();
			CompletableFuture<UserDto> pendingTool = new CompletableFuture<>();
			CountDownLatch toolInvoked = new CountDownLatch(1);
			UserClient midToolClient = mock(UserClient.class);
			given(midToolClient.getUserSummary(userId)).willAnswer(inv -> {
				toolInvoked.countDown();
				return pendingTool;
			});
			TestAiController midW2Ctrl = newController(fluxModel(midW2Sink.asFlux()), midReg, midToolClient, midPool,
					"handoff");
			ReflectionTestUtils.setField(midW2Ctrl, "toolCallAfterTokens", 1);
			TestSseEmitter midW2Emitter = new TestSseEmitter();
			midW2Emitter.sleepInSendOnIndex(0, 25L);
			midW2Ctrl.enqueueEmitter(midW2Emitter);
			midW2Ctrl.summarizeWithTool(userId, Map.of("prompt", "mid-w2"));
			midW2Sink.tryEmitNext("t0");
			midW2Sink.tryEmitNext("t1");
			assertThat(toolInvoked.await(5, TimeUnit.SECONDS)).isTrue();
			assertThat(midW2Emitter.awaitSendCount(1, 5)).isTrue();
			drainBarrier(midPool);
			PoolSaturation midW2Sat = saturateOneSlotPool(midPool);
			try {
				pendingTool.complete(dana);
				assertThat(midW2Emitter.awaitDone(5)).isTrue();
			}
			finally {
				midW2Sat.releaseAndDrain();
			}

			for (StreamWorkload workload : StreamWorkload.values()) {
				assertThat(terminalCount(midReg, workload, StreamDispatchMode.HANDOFF, StreamTerminalOutcome.REJECTED))
					.isEqualTo(1.0);
				assertThat(totalTerminals(midReg, workload, StreamDispatchMode.HANDOFF)).isEqualTo(1.0);
				Timer res = residencyTimer(midReg, workload, StreamDispatchMode.HANDOFF,
						StreamTerminalOutcome.REJECTED);
				assertThat(res.count()).isEqualTo(1L);
				assertThat(res.totalTime(TimeUnit.MILLISECONDS)).isGreaterThanOrEqualTo(20.0);
			}
		}
		finally {
			releaseHog.countDown();
			abortPool.shutdownNow();
			midPool.shutdownNow();
		}
	}

	private static PoolSaturation saturateOneSlotPool(ThreadPoolExecutor oneSlotPool) throws InterruptedException {
		CountDownLatch entered = new CountDownLatch(1);
		CountDownLatch release = new CountDownLatch(1);
		CountDownLatch queuedDone = new CountDownLatch(1);
		oneSlotPool.execute(() -> {
			entered.countDown();
			awaitLatch(release);
		});
		assertThat(entered.await(5, TimeUnit.SECONDS)).isTrue();
		oneSlotPool.execute(queuedDone::countDown);
		return new PoolSaturation(release, queuedDone);
	}

	private static double terminalCount(MeterRegistry registry, StreamWorkload workload, StreamDispatchMode arm,
			StreamTerminalOutcome outcome) {
		Counter counter = registry.find("tweebyte.stream.terminal")
			.tag("workload", workload.tagValue())
			.tag("arm", arm.propertyValue())
			.tag("outcome", outcome.tagValue())
			.counter();
		assertThat(counter).isNotNull();
		return counter.count();
	}

	private static double totalTerminals(MeterRegistry registry, StreamWorkload workload, StreamDispatchMode arm) {
		double sum = 0.0;
		for (StreamTerminalOutcome outcome : StreamTerminalOutcome.values()) {
			sum += terminalCount(registry, workload, arm, outcome);
		}
		return sum;
	}

	private static Timer residencyTimer(MeterRegistry registry, StreamWorkload workload, StreamDispatchMode arm,
			StreamTerminalOutcome outcome) {
		Timer timer = registry.find("tweebyte.stream.worker.residency")
			.tag("workload", workload.tagValue())
			.tag("arm", arm.propertyValue())
			.tag("outcome", outcome.tagValue())
			.timer();
		assertThat(timer).isNotNull();
		return timer;
	}

	private static void drainBarrier(ExecutorService executor) throws Exception {
		executor.submit(() -> null).get(5, TimeUnit.SECONDS);
	}

	private static void sleepMillis(long millis) {
		try {
			Thread.sleep(millis);
		}
		catch (InterruptedException ex) {
			Thread.currentThread().interrupt();
		}
	}

	private static void awaitLatch(CountDownLatch latch) {
		try {
			latch.await(5, TimeUnit.SECONDS);
		}
		catch (InterruptedException ex) {
			Thread.currentThread().interrupt();
		}
	}

	private static TestAiController newController(ChatModel model, MeterRegistry registry, UserClient userClient,
			ExecutorService executor, String mode) {
		TestAiController ctrl = new TestAiController(ChatClient.create(model), new AiLatencyMetrics(registry),
				userClient, executor);
		ReflectionTestUtils.setField(ctrl, "streamDispatchMode", mode);
		ReflectionTestUtils.setField(ctrl, "streamMailboxCapacity", 32);
		return ctrl;
	}

	private static ExecutorService namedPool(int size, String prefix) {
		return Executors.newFixedThreadPool(size, namedFactory(prefix));
	}

	private static ThreadFactory namedFactory(String prefix) {
		AtomicInteger counter = new AtomicInteger();
		return runnable -> {
			Thread t = new Thread(runnable, prefix + counter.incrementAndGet());
			t.setDaemon(true);
			return t;
		};
	}

	private static ChatModel fixedTokensModel(List<String> tokens) {
		return fluxModel(Flux.fromIterable(tokens));
	}

	private static ChatModel fluxModel(Flux<String> tokens) {
		return new ChatModel() {
			@Override
			public ChatResponse call(Prompt prompt) {
				return new ChatResponse(List.of(new Generation(new AssistantMessage(""), ChatGenerationMetadata.NULL)));
			}

			@Override
			public Flux<ChatResponse> stream(Prompt prompt) {
				return tokens.map(token -> new ChatResponse(
						List.of(new Generation(new AssistantMessage(token), ChatGenerationMetadata.NULL))));
			}
		};
	}

	private static final class TestAiController extends AiController {

		private final Queue<SseEmitter> emitters = new ArrayDeque<>();

		private TestAiController(ChatClient chatClient, AiLatencyMetrics aiMetrics, UserClient userClient,
				ExecutorService executorService) {
			super(chatClient, aiMetrics, userClient, executorService);
		}

		void enqueueEmitter(SseEmitter emitter) {
			this.emitters.offer(emitter);
		}

		@Override
		protected SseEmitter createEmitter() {
			SseEmitter next = this.emitters.poll();
			return (next != null) ? next : super.createEmitter();
		}

	}

	private static final class TestSseEmitter extends SseEmitter {

		private final AtomicInteger sends = new AtomicInteger();

		private final CountDownLatch doneLatch = new CountDownLatch(1);

		private final Queue<Runnable> timeoutCallbacks = new ArrayDeque<>();

		private final Queue<Runnable> completionCallbacks = new ArrayDeque<>();

		private final Queue<Consumer<Throwable>> errorCallbacks = new ArrayDeque<>();

		private volatile int pauseIndex = -1;

		private volatile CountDownLatch pauseEntered;

		private volatile CountDownLatch pauseRelease;

		private volatile int sleepIndex = -1;

		private volatile long sleepMs;

		TestSseEmitter() {
			super(0L);
		}

		void pauseOnIndex(int index, CountDownLatch entered, CountDownLatch release) {
			this.pauseIndex = index;
			this.pauseEntered = entered;
			this.pauseRelease = release;
		}

		void sleepInSendOnIndex(int index, long millis) {
			this.sleepIndex = index;
			this.sleepMs = millis;
		}

		@Override
		public void send(SseEventBuilder builder) throws IOException {
			int idx = this.sends.get();
			if (idx == this.pauseIndex) {
				this.pauseEntered.countDown();
				awaitLatch(this.pauseRelease);
			}
			if (idx == this.sleepIndex) {
				sleepMillis(this.sleepMs);
			}
			this.sends.incrementAndGet();
		}

		@Override
		public synchronized void complete() {
			this.doneLatch.countDown();
			for (Runnable cb : this.completionCallbacks) {
				cb.run();
			}
		}

		@Override
		public synchronized void completeWithError(Throwable ex) {
			this.doneLatch.countDown();
			for (Consumer<Throwable> cb : this.errorCallbacks) {
				cb.accept(ex);
			}
			for (Runnable cb : this.completionCallbacks) {
				cb.run();
			}
		}

		@Override
		public synchronized void onTimeout(Runnable callback) {
			this.timeoutCallbacks.add(callback);
		}

		@Override
		public synchronized void onCompletion(Runnable callback) {
			this.completionCallbacks.add(callback);
		}

		@Override
		public synchronized void onError(Consumer<Throwable> callback) {
			this.errorCallbacks.add(callback);
		}

		synchronized void triggerTimeout() {
			for (Runnable cb : this.timeoutCallbacks) {
				cb.run();
			}
		}

		synchronized void triggerCompletion() {
			for (Runnable cb : this.completionCallbacks) {
				cb.run();
			}
		}

		synchronized void triggerError(Throwable ex) {
			for (Consumer<Throwable> cb : this.errorCallbacks) {
				cb.accept(ex);
			}
		}

		boolean awaitDone(long seconds) throws InterruptedException {
			return this.doneLatch.await(seconds, TimeUnit.SECONDS);
		}

		boolean awaitSendCount(int expected, long seconds) throws InterruptedException {
			long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(seconds);
			while (System.nanoTime() < deadline) {
				if (this.sends.get() >= expected) {
					return true;
				}
				Thread.onSpinWait();
			}
			return this.sends.get() >= expected;
		}

		int sendCount() {
			return this.sends.get();
		}

	}

	private static final class ManualTriggerScheduler implements Scheduler {

		private final Object monitor = new Object();

		private final Queue<Entry> entries = new ArrayDeque<>();

		@Override
		public Disposable schedule(Runnable task) {
			return schedule(task, 0L, TimeUnit.MILLISECONDS);
		}

		@Override
		public Disposable schedule(Runnable task, long delay, TimeUnit unit) {
			Entry entry = new Entry(task);
			synchronized (this.monitor) {
				this.entries.offer(entry);
				this.monitor.notifyAll();
			}
			return entry;
		}

		@Override
		public Worker createWorker() {
			throw new UnsupportedOperationException();
		}

		boolean awaitPendingCount(int expected, long seconds) throws InterruptedException {
			long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(seconds);
			synchronized (this.monitor) {
				while (this.entries.size() < expected) {
					long remMs = TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime());
					if (remMs <= 0L) {
						return false;
					}
					this.monitor.wait(Math.min(remMs, 50L));
				}
				return true;
			}
		}

		void fireNext() {
			Entry entry;
			synchronized (this.monitor) {
				entry = this.entries.poll();
			}
			assertThat(entry).isNotNull();
			if (!entry.disposed.get()) {
				entry.task.run();
			}
		}

		private static final class Entry implements Disposable {

			private final Runnable task;

			private final AtomicBoolean disposed = new AtomicBoolean();

			private Entry(Runnable task) {
				this.task = task;
			}

			@Override
			public void dispose() {
				this.disposed.set(true);
			}

			@Override
			public boolean isDisposed() {
				return this.disposed.get();
			}

		}

	}

	private record PoolSaturation(CountDownLatch release, CountDownLatch queuedDone) {

		void releaseAndDrain() throws InterruptedException {
			this.release.countDown();
			assertThat(this.queuedDone.await(5, TimeUnit.SECONDS)).isTrue();
		}

	}

}
