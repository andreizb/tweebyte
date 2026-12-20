/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.controller;

import java.io.IOException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Queue;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CopyOnWriteArrayList;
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
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Consumer;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.reactivestreams.Publisher;
import org.reactivestreams.Subscriber;
import org.reactivestreams.Subscription;
import org.springframework.ai.chat.client.ChatClient;
import org.springframework.ai.chat.messages.AssistantMessage;
import org.springframework.ai.chat.metadata.ChatGenerationMetadata;
import org.springframework.ai.chat.model.ChatModel;
import org.springframework.ai.chat.model.ChatResponse;
import org.springframework.ai.chat.model.Generation;
import org.springframework.ai.chat.prompt.Prompt;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.servlet.mvc.method.annotation.ResponseBodyEmitter;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import reactor.core.Disposable;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Sinks;
import reactor.core.scheduler.Scheduler;

import ro.tweebyte.tweetservice.client.UserClient;
import ro.tweebyte.tweetservice.metrics.AiLatencyMetrics;
import ro.tweebyte.tweetservice.metrics.PoolOccupancyMetrics;
import ro.tweebyte.tweetservice.model.UserDto;
import ro.tweebyte.tweetservice.service.ai.HandoffSseStreamer;
import ro.tweebyte.tweetservice.service.ai.SemanticChunks;
import ro.tweebyte.tweetservice.service.ai.StreamDispatchMode;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.asyncDispatch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.request;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Deterministic tests for opt-in {@code app.concurrency.stream.dispatch-mode=handoff}
 * across W0, W1, and W2: SSE parity with {@code pinned}, worker release on a one-thread
 * executor, bounded buffering under a slow writer, tool ordering under a fast source, and
 * single-outcome cleanup on timeout/disconnect/errors/rejections.
 */
class AiControllerHandoffTests {

	private static final String STREAM_WORKER_PREFIX = "stream-worker-";

	private static final String TIMER_THREAD_NAME = "w0-timer-thread";

	private static final String HTTP_CALLBACK_THREAD_NAME = "http-client-callback";

	@Test
	void w0_handoffMatchesPinnedPayloadCountAndPostWriteOneShotSpacing() throws Exception {
		ExecutorService pinnedExec = namedPool(1, "pinned-w0-");
		ExecutorService handoffExec = namedPool(1, STREAM_WORKER_PREFIX);
		ManualScheduler scheduler = new ManualScheduler();
		try {
			RecordingAiController pinned = newController(fixedTokensModel(List.of()), new SimpleMeterRegistry(),
					mock(UserClient.class), pinnedExec, "pinned", 32);
			RecordingSseEmitter pinnedEmitter = new RecordingSseEmitter();
			pinned.enqueueEmitter(pinnedEmitter);
			pinned.mockStream(5, 1L);
			assertThat(pinnedEmitter.awaitDone(5)).isTrue();

			RecordingAiController handoff = newController(fixedTokensModel(List.of()), new SimpleMeterRegistry(),
					mock(UserClient.class), handoffExec, "handoff", 32);
			handoff.setMockStreamScheduler(scheduler);

			// Stall chunk 0 write to verify chunk 1 timer is NOT scheduled until after
			// chunk 0's blocking send returns (no periodic catch-up bursts).
			CountDownLatch send0Entered = new CountDownLatch(1);
			CountDownLatch releaseSend0 = new CountDownLatch(1);
			RecordingSseEmitter handoffEmitter = new RecordingSseEmitter();
			handoffEmitter.pauseOnIndex(0, send0Entered, releaseSend0);
			handoff.enqueueEmitter(handoffEmitter);

			handoff.mockStream(5, 11L);
			// First-event wait scheduled once for exact itlMs=11 (no extra leading delay).
			assertThat(scheduler.pendingCount()).isEqualTo(1);
			assertThat(scheduler.delaysMs()).containsExactly(11L);
			assertThat(handoffEmitter.payloads()).isEmpty();

			scheduler.fireNextOnThread(TIMER_THREAD_NAME);
			assertThat(send0Entered.await(5, TimeUnit.SECONDS)).isTrue();
			// While chunk 0 write is stalled, NO next timer is scheduled yet.
			assertThat(scheduler.pendingCount()).isEqualTo(0);

			releaseSend0.countDown();
			assertThat(scheduler.awaitPendingCount(1, 5)).isTrue();
			assertThat(scheduler.delaysMs()).containsExactly(11L, 11L);

			// Fire chunks 1..4 one by one; after chunk 4, emitter completes with no extra wait.
			for (int i = 1; i < 5; i++) {
				scheduler.fireNextOnThread(TIMER_THREAD_NAME);
				if (i < 4) {
					assertThat(scheduler.awaitPendingCount(1, 5)).isTrue();
				}
			}
			assertThat(handoffEmitter.awaitDone(5)).isTrue();
			assertThat(scheduler.pendingCount()).isEqualTo(0);
			assertThat(scheduler.delaysMs()).containsExactly(11L, 11L, 11L, 11L, 11L);
			assertThat(handoffEmitter.payloads()).isEqualTo(pinnedEmitter.payloads())
				.containsExactly(SemanticChunks.word(0), SemanticChunks.word(1), SemanticChunks.word(2),
						SemanticChunks.word(3), SemanticChunks.word(4));
			assertThat(handoffEmitter.completedCount()).isEqualTo(1);
			assertThat(handoffEmitter.errorCount()).isEqualTo(0);
			assertThat(handoffEmitter.senderThreads()).allMatch(name -> name.startsWith(STREAM_WORKER_PREFIX));
			assertThat(handoffEmitter.overlappingSendDetected()).isFalse();

			// Zero-token W0 completes immediately without scheduling a timer.
			RecordingSseEmitter zeroEmitter = new RecordingSseEmitter();
			handoff.enqueueEmitter(zeroEmitter);
			handoff.mockStream(0, 40L);
			assertThat(zeroEmitter.awaitDone(5)).isTrue();
			assertThat(zeroEmitter.payloads()).isEmpty();
			assertThat(zeroEmitter.completedCount()).isEqualTo(1);
			assertThat(scheduler.pendingCount()).isEqualTo(0);

			// Negative ITL with positive tokens matches pinned IllegalArgumentException error.
			RecordingSseEmitter negEmitter = new RecordingSseEmitter();
			handoff.enqueueEmitter(negEmitter);
			handoff.mockStream(2, -1L);
			assertThat(negEmitter.awaitDone(5)).isTrue();
			assertThat(negEmitter.lastError()).isInstanceOf(IllegalArgumentException.class);

			// Immediate/re-entrant scheduler exercises W0 wip loop-back serialization.
			RecordingAiController immediateCtrl = newController(fixedTokensModel(List.of()), new SimpleMeterRegistry(),
					mock(UserClient.class), handoffExec, "handoff", 32);
			immediateCtrl.setMockStreamScheduler(new Scheduler() {
				@Override
				public Disposable schedule(Runnable task) {
					task.run();
					return () -> {
					};
				}

				@Override
				public Disposable schedule(Runnable task, long delay, TimeUnit unit) {
					task.run();
					return () -> {
					};
				}

				@Override
				public Worker createWorker() {
					throw new UnsupportedOperationException();
				}
			});
			RecordingSseEmitter immediateEmitter = new RecordingSseEmitter();
			immediateCtrl.enqueueEmitter(immediateEmitter);
			immediateCtrl.mockStream(3, 0L);
			assertThat(immediateEmitter.awaitDone(5)).isTrue();
			assertThat(immediateEmitter.payloads()).containsExactly(SemanticChunks.word(0), SemanticChunks.word(1),
					SemanticChunks.word(2));
			assertThat(immediateEmitter.overlappingSendDetected()).isFalse();

			// Scheduler failure fails the emitter cleanly with one error.
			RecordingAiController failingSchedCtrl = newController(fixedTokensModel(List.of()),
					new SimpleMeterRegistry(), mock(UserClient.class), handoffExec, "handoff", 32);
			failingSchedCtrl.setMockStreamScheduler(new Scheduler() {
				@Override
				public Disposable schedule(Runnable task) {
					throw new RejectedExecutionException("timer-down");
				}

				@Override
				public Disposable schedule(Runnable task, long delay, TimeUnit unit) {
					throw new RejectedExecutionException("timer-down");
				}

				@Override
				public Worker createWorker() {
					throw new UnsupportedOperationException();
				}
			});
			RecordingSseEmitter schedFailEmitter = new RecordingSseEmitter();
			failingSchedCtrl.enqueueEmitter(schedFailEmitter);
			failingSchedCtrl.mockStream(2, 5L);
			assertThat(schedFailEmitter.awaitDone(5)).isTrue();
			assertThat(schedFailEmitter.lastError()).isInstanceOf(RejectedExecutionException.class);

			// Timeout racing inside scheduler.schedule() immediately disposes the newly created timer.
			AtomicBoolean racingTimerDisposed = new AtomicBoolean(false);
			RecordingSseEmitter racingEmitter = new RecordingSseEmitter();
			RecordingAiController racingCtrl = newController(fixedTokensModel(List.of()), new SimpleMeterRegistry(),
					mock(UserClient.class), handoffExec, "handoff", 32);
			racingCtrl.setMockStreamScheduler(new Scheduler() {
				@Override
				public Disposable schedule(Runnable task) {
					return schedule(task, 0L, TimeUnit.MILLISECONDS);
				}

				@Override
				public Disposable schedule(Runnable task, long delay, TimeUnit unit) {
					racingEmitter.triggerTimeout();
					return () -> racingTimerDisposed.set(true);
				}

				@Override
				public Worker createWorker() {
					throw new UnsupportedOperationException();
				}
			});
			racingCtrl.enqueueEmitter(racingEmitter);
			racingCtrl.mockStream(2, 5L);
			assertThat(racingTimerDisposed.get()).isTrue();
		}
		finally {
			pinnedExec.shutdownNow();
			handoffExec.shutdownNow();
		}
	}

	@Test
	void w1_handoffMatchesPinnedPayloadMetricsAndEmptyPromptError() throws Exception {
		List<String> tokens = List.of("alpha ", "beta ", "gamma ", "delta ");
		ExecutorService pinnedExec = namedPool(1, "pinned-w1-");
		ExecutorService handoffExec = namedPool(1, STREAM_WORKER_PREFIX);
		try {
			SimpleMeterRegistry pinnedReg = new SimpleMeterRegistry();
			RecordingAiController pinned = newController(fixedTokensModel(tokens), pinnedReg, mock(UserClient.class),
					pinnedExec, "pinned", 32);
			RecordingSseEmitter pinnedEmitter = new RecordingSseEmitter();
			pinned.enqueueEmitter(pinnedEmitter);
			pinned.summarize(Map.of("prompt", "hello"));
			assertThat(pinnedEmitter.awaitDone(5)).isTrue();

			SimpleMeterRegistry handoffReg = new SimpleMeterRegistry();
			RecordingAiController handoff = newController(fixedTokensModel(tokens), handoffReg, mock(UserClient.class),
					handoffExec, "handoff", 32);
			RecordingSseEmitter handoffEmitter = new RecordingSseEmitter();
			handoff.enqueueEmitter(handoffEmitter);
			handoff.summarize(Map.of("prompt", "hello"));
			assertThat(handoffEmitter.awaitDone(5)).isTrue();

			assertThat(handoffEmitter.payloads()).isEqualTo(pinnedEmitter.payloads()).isEqualTo(tokens);
			assertThat(handoffEmitter.completedCount()).isEqualTo(1);
			assertThat(handoffEmitter.senderThreads()).allMatch(name -> name.startsWith(STREAM_WORKER_PREFIX));
			assertThat(handoffReg.get("tweebyte.ai.ttft").timer().count()).isEqualTo(1L);
			assertThat(handoffReg.get("tweebyte.ai.itl").timer().count()).isEqualTo(3L);
			assertThat(handoffReg.get("tweebyte.ai.serialize").timer().count()).isEqualTo(4L);
			assertThat(handoffReg.get("tweebyte.ai.e2e").tag("outcome", "success").timer().count()).isEqualTo(1L);

			// Empty prompt fails synchronously inside Spring AI UserMessage -> single error outcome.
			RecordingSseEmitter emptyEmitter = new RecordingSseEmitter();
			handoff.enqueueEmitter(emptyEmitter);
			handoff.summarize(Map.of("prompt", ""));
			assertThat(emptyEmitter.awaitDone(5)).isTrue();
			assertThat(emptyEmitter.lastError()).isInstanceOf(IllegalArgumentException.class);
			assertThat(handoffReg.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(1L);
		}
		finally {
			pinnedExec.shutdownNow();
			handoffExec.shutdownNow();
		}
	}

	@Test
	void w2_handoffMatchesPinnedToolBoundaryAndShortStreamBehavior() throws Exception {
		List<String> fiveTokens = List.of("t0", "t1", "t2", "t3", "t4");
		UUID userId = UUID.randomUUID();
		UserDto alice = new UserDto();
		alice.setUserName("alice");
		ExecutorService pinnedExec = namedPool(1, "pinned-w2-");
		ExecutorService handoffExec = namedPool(1, STREAM_WORKER_PREFIX);
		try {
			UserClient pinnedClient = mock(UserClient.class);
			given(pinnedClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(alice));
			RecordingAiController pinned = newController(fixedTokensModel(fiveTokens), new SimpleMeterRegistry(),
					pinnedClient, pinnedExec, "pinned", 32);
			ReflectionTestUtils.setField(pinned, "toolCallAfterTokens", 3);
			RecordingSseEmitter pinnedEmitter = new RecordingSseEmitter();
			pinned.enqueueEmitter(pinnedEmitter);
			pinned.summarizeWithTool(userId, Map.of("prompt", "p"));
			assertThat(pinnedEmitter.awaitDone(5)).isTrue();

			UserClient handoffClient = mock(UserClient.class);
			given(handoffClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(alice));
			SimpleMeterRegistry handoffReg = new SimpleMeterRegistry();
			RecordingAiController handoff = newController(fixedTokensModel(fiveTokens), handoffReg, handoffClient,
					handoffExec, "handoff", 32);
			ReflectionTestUtils.setField(handoff, "toolCallAfterTokens", 3);
			RecordingSseEmitter handoffEmitter = new RecordingSseEmitter();
			handoff.enqueueEmitter(handoffEmitter);
			handoff.summarizeWithTool(userId, Map.of("prompt", "p"));
			assertThat(handoffEmitter.awaitDone(5)).isTrue();

			assertThat(handoffEmitter.payloads()).isEqualTo(pinnedEmitter.payloads())
				.containsExactly("t0", "t1", "t2", "[tool:alice]", "t3", "t4");
			assertThat(handoffReg.get("tweebyte.ai.tool").timer().count()).isEqualTo(1L);
			assertThat(handoffReg.get("tweebyte.ai.ttft").timer().count()).isEqualTo(1L);
			assertThat(handoffReg.get("tweebyte.ai.itl").timer().count()).isEqualTo(4L);
			assertThat(handoffReg.get("tweebyte.ai.serialize").timer().count()).isEqualTo(6L);
			assertThat(handoffReg.get("tweebyte.ai.e2e").tag("outcome", "success").timer().count()).isEqualTo(1L);

			// Short stream where length == threshold (5 == 5): tool must NOT fire.
			UserClient exactBoundaryClient = mock(UserClient.class);
			RecordingAiController exactBoundary = newController(fixedTokensModel(fiveTokens), new SimpleMeterRegistry(),
					exactBoundaryClient, handoffExec, "handoff", 32);
			ReflectionTestUtils.setField(exactBoundary, "toolCallAfterTokens", 5);
			RecordingSseEmitter exactEmitter = new RecordingSseEmitter();
			exactBoundary.enqueueEmitter(exactEmitter);
			exactBoundary.summarizeWithTool(userId, Map.of("prompt", "p"));
			assertThat(exactEmitter.awaitDone(5)).isTrue();
			assertThat(exactEmitter.payloads()).isEqualTo(fiveTokens);
			verify(exactBoundaryClient, never()).getUserSummary(any(UUID.class));

			// Shorter stream where length < threshold (2 < 3): tool must NOT fire.
			UserClient shortClient = mock(UserClient.class);
			RecordingAiController shortCtrl = newController(fixedTokensModel(List.of("s0", "s1")),
					new SimpleMeterRegistry(), shortClient, handoffExec, "handoff", 32);
			ReflectionTestUtils.setField(shortCtrl, "toolCallAfterTokens", 3);
			RecordingSseEmitter shortEmitter = new RecordingSseEmitter();
			shortCtrl.enqueueEmitter(shortEmitter);
			shortCtrl.summarizeWithTool(userId, Map.of("prompt", "p"));
			assertThat(shortEmitter.awaitDone(5)).isTrue();
			assertThat(shortEmitter.payloads()).containsExactly("s0", "s1");
			verify(shortClient, never()).getUserSummary(any(UUID.class));

			// Boundary toolCallAfterTokens=0: empty stream skips tool; non-empty injects before t0.
			UserClient zeroEmptyClient = mock(UserClient.class);
			RecordingAiController zeroEmptyCtrl = newController(fixedTokensModel(List.of()), new SimpleMeterRegistry(),
					zeroEmptyClient, handoffExec, "handoff", 32);
			ReflectionTestUtils.setField(zeroEmptyCtrl, "toolCallAfterTokens", 0);
			RecordingSseEmitter zeroEmptyEmitter = new RecordingSseEmitter();
			zeroEmptyCtrl.enqueueEmitter(zeroEmptyEmitter);
			zeroEmptyCtrl.summarizeWithTool(userId, Map.of("prompt", "p"));
			assertThat(zeroEmptyEmitter.awaitDone(5)).isTrue();
			assertThat(zeroEmptyEmitter.payloads()).isEmpty();
			verify(zeroEmptyClient, never()).getUserSummary(any(UUID.class));

			UserClient zeroNonEmptyClient = mock(UserClient.class);
			given(zeroNonEmptyClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(alice));
			RecordingAiController zeroNonEmptyCtrl = newController(fixedTokensModel(List.of("t0", "t1")),
					new SimpleMeterRegistry(), zeroNonEmptyClient, handoffExec, "handoff", 32);
			ReflectionTestUtils.setField(zeroNonEmptyCtrl, "toolCallAfterTokens", 0);
			RecordingSseEmitter zeroNonEmptyEmitter = new RecordingSseEmitter();
			zeroNonEmptyCtrl.enqueueEmitter(zeroNonEmptyEmitter);
			zeroNonEmptyCtrl.summarizeWithTool(userId, Map.of("prompt", "p"));
			assertThat(zeroNonEmptyEmitter.awaitDone(5)).isTrue();
			assertThat(zeroNonEmptyEmitter.payloads()).containsExactly("[tool:alice]", "t0", "t1");
		}
		finally {
			pinnedExec.shutdownNow();
			handoffExec.shutdownNow();
		}
	}

	@Test
	void w0_handoffReleasesOneThreadExecutorWhileTimerIsPending() throws Exception {
		ExecutorService singleWorker = namedPool(1, STREAM_WORKER_PREFIX);
		ManualScheduler scheduler = new ManualScheduler();
		try {
			RecordingAiController controller = newController(fixedTokensModel(List.of()), new SimpleMeterRegistry(),
					mock(UserClient.class), singleWorker, "handoff", 32);
			controller.setMockStreamScheduler(scheduler);

			RecordingSseEmitter emitter = new RecordingSseEmitter();
			controller.enqueueEmitter(emitter);
			controller.mockStream(2, 50L);

			// Timer for chunk 0 is pending -> single worker must be completely free.
			assertThat(scheduler.pendingCount()).isEqualTo(1);
			assertThat(singleWorker.submit(() -> "worker-free-before-chunk-0").get(2, TimeUnit.SECONDS))
				.isEqualTo("worker-free-before-chunk-0");

			// Fire chunk 0 -> send runs on stream worker, then worker is released while chunk 1 waits.
			scheduler.fireNextOnThread(TIMER_THREAD_NAME);
			assertThat(scheduler.awaitPendingCount(1, 5)).isTrue();
			assertThat(emitter.payloads()).containsExactly(SemanticChunks.word(0));
			assertThat(singleWorker.submit(() -> "worker-free-between-chunks").get(2, TimeUnit.SECONDS))
				.isEqualTo("worker-free-between-chunks");

			// Fire chunk 1 -> completes cleanly.
			scheduler.fireNextOnThread(TIMER_THREAD_NAME);
			assertThat(emitter.awaitDone(5)).isTrue();
			assertThat(emitter.payloads()).containsExactly(SemanticChunks.word(0), SemanticChunks.word(1));
			assertThat(emitter.senderThreads()).allMatch(name -> name.startsWith(STREAM_WORKER_PREFIX));
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void w1_handoffReleasesOneThreadExecutorWhileUpstreamIsPending() throws Exception {
		ExecutorService singleWorker = namedPool(1, STREAM_WORKER_PREFIX);
		Sinks.Many<String> streamA = Sinks.many().unicast().onBackpressureBuffer();
		Sinks.Many<String> streamB = Sinks.many().unicast().onBackpressureBuffer();
		Queue<Flux<String>> sources = new ArrayDeque<>(List.of(streamA.asFlux(), streamB.asFlux()));
		try {
			RecordingAiController controller = newController(queueFluxModel(sources), new SimpleMeterRegistry(),
					mock(UserClient.class), singleWorker, "handoff", 32);

			RecordingSseEmitter emitterA = new RecordingSseEmitter();
			RecordingSseEmitter emitterB = new RecordingSseEmitter();
			controller.enqueueEmitter(emitterA);
			controller.enqueueEmitter(emitterB);

			// Open Stream A (waiting on TTFT) and Stream B on the same 1-thread executor.
			controller.summarize(Map.of("prompt", "A"));
			controller.summarize(Map.of("prompt", "B"));

			// Stream B runs to completion on the sole worker while Stream A has emitted nothing yet.
			streamB.tryEmitNext("b0");
			streamB.tryEmitNext("b1");
			streamB.tryEmitComplete();
			assertThat(emitterB.awaitDone(5)).isTrue();
			assertThat(emitterB.payloads()).containsExactly("b0", "b1");
			assertThat(emitterA.payloads()).isEmpty();

			// Emit Stream A token 0 -> worker released while waiting for token 1.
			streamA.tryEmitNext("a0");
			assertThat(emitterA.awaitPayloadCount(1, 5)).isTrue();
			assertThat(singleWorker.submit(() -> "worker-free-mid-w1").get(2, TimeUnit.SECONDS))
				.isEqualTo("worker-free-mid-w1");

			streamA.tryEmitNext("a1");
			streamA.tryEmitComplete();
			assertThat(emitterA.awaitDone(5)).isTrue();
			assertThat(emitterA.payloads()).containsExactly("a0", "a1");
			assertThat(emitterA.senderThreads()).allMatch(name -> name.startsWith(STREAM_WORKER_PREFIX));
			assertThat(emitterB.senderThreads()).allMatch(name -> name.startsWith(STREAM_WORKER_PREFIX));
			assertThat(emitterA.overlappingSendDetected()).isFalse();
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void w2_handoffReleasesOneThreadExecutorWhileToolFutureIsPending() throws Exception {
		ExecutorService singleWorker = namedPool(1, STREAM_WORKER_PREFIX);
		Sinks.Many<String> w2Source = Sinks.many().unicast().onBackpressureBuffer();
		Queue<Flux<String>> sources = new ArrayDeque<>(List.of(w2Source.asFlux(), Flux.just("other0", "other1")));
		CompletableFuture<UserDto> pendingTool = new CompletableFuture<>();
		CountDownLatch toolInvoked = new CountDownLatch(1);
		UUID userId = UUID.randomUUID();
		UserClient userClient = mock(UserClient.class);
		given(userClient.getUserSummary(userId)).willAnswer(inv -> {
			toolInvoked.countDown();
			return pendingTool;
		});
		try {
			RecordingAiController controller = newController(queueFluxModel(sources), new SimpleMeterRegistry(),
					userClient, singleWorker, "handoff", 32);
			ReflectionTestUtils.setField(controller, "toolCallAfterTokens", 2);

			RecordingSseEmitter w2Emitter = new RecordingSseEmitter();
			RecordingSseEmitter w1Emitter = new RecordingSseEmitter();
			controller.enqueueEmitter(w2Emitter);
			controller.enqueueEmitter(w1Emitter);

			controller.summarizeWithTool(userId, Map.of("prompt", "w2"));
			w2Source.tryEmitNext("t0");
			w2Source.tryEmitNext("t1");
			w2Source.tryEmitNext("t2");
			assertThat(toolInvoked.await(5, TimeUnit.SECONDS)).isTrue();
			assertThat(w2Emitter.awaitPayloadCount(2, 5)).isTrue();

			// While W2 tool future is pending, the single stream worker must finish a full W1 stream.
			controller.summarize(Map.of("prompt", "w1"));
			assertThat(w1Emitter.awaitDone(5)).isTrue();
			assertThat(w1Emitter.payloads()).containsExactly("other0", "other1");
			assertThat(w2Emitter.payloads()).containsExactly("t0", "t1");

			// Complete the tool future on a separate HTTP callback thread; SSE write must still run
			// on streamExecutor, not on the HTTP callback thread.
			UserDto bob = new UserDto();
			bob.setUserName("bob");
			Thread httpThread = new Thread(() -> pendingTool.complete(bob), HTTP_CALLBACK_THREAD_NAME);
			httpThread.start();
			httpThread.join(5_000L);

			assertThat(w2Emitter.awaitPayloadCount(4, 5)).isTrue();
			w2Source.tryEmitNext("t3");
			w2Source.tryEmitComplete();
			assertThat(w2Emitter.awaitDone(5)).isTrue();
			assertThat(w2Emitter.payloads()).containsExactly("t0", "t1", "[tool:bob]", "t2", "t3");
			assertThat(w2Emitter.senderThreads()).allMatch(name -> name.startsWith(STREAM_WORKER_PREFIX));
			assertThat(w2Emitter.senderThreads()).doesNotContain(HTTP_CALLBACK_THREAD_NAME);
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void w2_handoffFastSourceTokensAndCompletionDoNotOvertakePendingToolResult() throws Exception {
		ExecutorService singleWorker = namedPool(1, STREAM_WORKER_PREFIX);
		CompletableFuture<UserDto> delayedTool = new CompletableFuture<>();
		CountDownLatch toolInvoked = new CountDownLatch(1);
		UUID userId = UUID.randomUUID();
		UserClient userClient = mock(UserClient.class);
		given(userClient.getUserSummary(userId)).willAnswer(inv -> {
			toolInvoked.countDown();
			return delayedTool;
		});
		try {
			// Fast synchronous Flux pushes all 6 tokens + onComplete immediately on subscribe.
			List<String> fastTokens = List.of("t0", "t1", "t2", "t3", "t4", "t5");
			RecordingAiController controller = newController(fixedTokensModel(fastTokens), new SimpleMeterRegistry(),
					userClient, singleWorker, "handoff", 32);
			ReflectionTestUtils.setField(controller, "toolCallAfterTokens", 3);

			RecordingSseEmitter emitter = new RecordingSseEmitter();
			controller.enqueueEmitter(emitter);
			controller.summarizeWithTool(userId, Map.of("prompt", "fast"));

			assertThat(toolInvoked.await(5, TimeUnit.SECONDS)).isTrue();
			// Drain one barrier task on the single worker so any pre-tool work has settled.
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);

			// t3, t4, t5 and onComplete are already buffered/latched, yet MUST NOT overtake the tool.
			assertThat(emitter.payloads()).containsExactly("t0", "t1", "t2");
			assertThat(emitter.completedCount()).isEqualTo(0);

			UserDto carol = new UserDto();
			carol.setUserName("carol");
			delayedTool.complete(carol);

			assertThat(emitter.awaitDone(5)).isTrue();
			assertThat(emitter.payloads()).containsExactly("t0", "t1", "t2", "[tool:carol]", "t3", "t4", "t5");
			assertThat(emitter.completedCount()).isEqualTo(1);
			assertThat(emitter.errorCount()).isEqualTo(0);

			// Also verify tokens and onComplete arriving *while* the tool call is pending
			// remain buffered and gated behind the tool event without premature dispatch.
			CompletableFuture<UserDto> pendingTool2 = new CompletableFuture<>();
			CountDownLatch tool2Invoked = new CountDownLatch(1);
			UserClient client2 = mock(UserClient.class);
			given(client2.getUserSummary(userId)).willAnswer(inv -> {
				tool2Invoked.countDown();
				return pendingTool2;
			});
			Sinks.Many<String> sink2 = Sinks.many().unicast().onBackpressureBuffer();
			RecordingAiController ctrl2 = newController(fluxModel(sink2.asFlux()), new SimpleMeterRegistry(), client2,
					singleWorker, "handoff", 32);
			ReflectionTestUtils.setField(ctrl2, "toolCallAfterTokens", 1);
			RecordingSseEmitter emitter2 = new RecordingSseEmitter();
			ctrl2.enqueueEmitter(emitter2);
			ctrl2.summarizeWithTool(userId, Map.of("prompt", "mid-await-complete"));
			sink2.tryEmitNext("a0");
			sink2.tryEmitNext("a1");
			assertThat(tool2Invoked.await(5, TimeUnit.SECONDS)).isTrue();
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);

			sink2.tryEmitNext("a2");
			sink2.tryEmitComplete();
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);
			assertThat(emitter2.payloads()).containsExactly("a0");
			assertThat(emitter2.completedCount()).isEqualTo(0);

			pendingTool2.complete(carol);
			assertThat(emitter2.awaitDone(5)).isTrue();
			assertThat(emitter2.payloads()).containsExactly("a0", "[tool:carol]", "a1", "a2");
			assertThat(emitter2.completedCount()).isEqualTo(1);

			// Upstream error arriving while tool is pending is deferred until after tool + buffered tokens.
			CompletableFuture<UserDto> pendingTool3 = new CompletableFuture<>();
			CountDownLatch tool3Invoked = new CountDownLatch(1);
			UserClient client3 = mock(UserClient.class);
			given(client3.getUserSummary(userId)).willAnswer(inv -> {
				tool3Invoked.countDown();
				return pendingTool3;
			});
			Sinks.Many<String> sink3 = Sinks.many().unicast().onBackpressureBuffer();
			RecordingAiController ctrl3 = newController(fluxModel(sink3.asFlux()), new SimpleMeterRegistry(), client3,
					singleWorker, "handoff", 32);
			ReflectionTestUtils.setField(ctrl3, "toolCallAfterTokens", 1);
			RecordingSseEmitter emitter3 = new RecordingSseEmitter();
			ctrl3.enqueueEmitter(emitter3);
			ctrl3.summarizeWithTool(userId, Map.of("prompt", "mid-await-error"));
			sink3.tryEmitNext("e0");
			sink3.tryEmitNext("e1");
			assertThat(tool3Invoked.await(5, TimeUnit.SECONDS)).isTrue();
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);

			sink3.tryEmitError(new IllegalStateException("late-upstream-err"));
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);
			assertThat(emitter3.payloads()).containsExactly("e0");
			assertThat(emitter3.errorCount()).isEqualTo(0);

			pendingTool3.complete(carol);
			assertThat(emitter3.awaitDone(5)).isTrue();
			assertThat(emitter3.payloads()).containsExactly("e0", "[tool:carol]", "e1");
			assertThat(emitter3.lastError()).isInstanceOf(IllegalStateException.class);
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void w1_handoffBoundsBufferingUnderSlowWriterAndGuardsMailboxOverflow() throws Exception {
		ExecutorService singleWorker = namedPool(1, STREAM_WORKER_PREFIX);
		int mailboxCapacity = 4;
		try {
			// 1) Direct HandoffSseStreamer demand bound: while chunk 0 is stalled in send(),
			// upstream demand and emitted count remain strictly capped at mailboxCapacity (4).
			TrackingDemandPublisher directPublisher = new TrackingDemandPublisher(20);
			SimpleMeterRegistry directReg = new SimpleMeterRegistry();
			CountDownLatch directEntered = new CountDownLatch(1);
			CountDownLatch directRelease = new CountDownLatch(1);
			RecordingSseEmitter directEmitter = new RecordingSseEmitter();
			directEmitter.pauseOnIndex(0, directEntered, directRelease);

			HandoffSseStreamer.streamChat(() -> Flux.from(directPublisher), directEmitter, System.nanoTime(),
					new AiLatencyMetrics(directReg), singleWorker, mailboxCapacity);
			assertThat(directEntered.await(5, TimeUnit.SECONDS)).isTrue();
			assertThat(directPublisher.totalRequested()).isEqualTo(mailboxCapacity);
			assertThat(directPublisher.totalEmitted()).isEqualTo(mailboxCapacity);

			directRelease.countDown();
			assertThat(directEmitter.awaitDone(5)).isTrue();
			assertThat(directEmitter.payloads()).hasSize(20);
			assertThat(directEmitter.payloads().get(0)).isEqualTo("tok-0");
			assertThat(directEmitter.payloads().get(19)).isEqualTo("tok-19");
			assertThat(directEmitter.completedCount()).isEqualTo(1);

			// 2) End-to-end through Spring AI ChatClient (whose ChatModelStreamAdvisor adds
			// publishOn(boundedElastic) with Reactor's bounded 256 prefetch): buffering stays
			// strictly bounded and never pulls all 1000 items while chunk 0 send is stalled.
			TrackingDemandPublisher chatClientPublisher = new TrackingDemandPublisher(1000);
			RecordingAiController controller = newController(fluxModel(Flux.from(chatClientPublisher)),
					new SimpleMeterRegistry(), mock(UserClient.class), singleWorker, "handoff", mailboxCapacity);
			CountDownLatch chatEntered = new CountDownLatch(1);
			CountDownLatch chatRelease = new CountDownLatch(1);
			RecordingSseEmitter chatEmitter = new RecordingSseEmitter();
			chatEmitter.pauseOnIndex(0, chatEntered, chatRelease);
			controller.enqueueEmitter(chatEmitter);

			controller.summarize(Map.of("prompt", "slow-writer"));
			assertThat(chatEntered.await(5, TimeUnit.SECONDS)).isTrue();
			assertThat(chatClientPublisher.totalRequested()).isLessThanOrEqualTo(256L);
			assertThat(chatClientPublisher.totalEmitted()).isLessThanOrEqualTo(256);

			chatRelease.countDown();
			assertThat(chatEmitter.awaitDone(5)).isTrue();
			assertThat(chatEmitter.payloads()).hasSize(1000);
			assertThat(chatEmitter.completedCount()).isEqualTo(1);

			// 3) Defense-in-depth: a non-compliant publisher ignoring backpressure triggers
			// mailbox overflow error + upstream cancellation.
			AtomicBoolean rogueCancelled = new AtomicBoolean(false);
			Publisher<String> rogue = subscriber -> subscriber.onSubscribe(new Subscription() {
				@Override
				public void request(long n) {
					for (int i = 0; i < 10 && !rogueCancelled.get(); i++) {
						subscriber.onNext("burst-" + i);
					}
				}

				@Override
				public void cancel() {
					rogueCancelled.set(true);
				}
			});
			SimpleMeterRegistry rogueReg = new SimpleMeterRegistry();
			CountDownLatch rogueEntered = new CountDownLatch(1);
			CountDownLatch rogueRelease = new CountDownLatch(1);
			RecordingSseEmitter rogueEmitter = new RecordingSseEmitter();
			rogueEmitter.pauseOnIndex(0, rogueEntered, rogueRelease);

			HandoffSseStreamer.streamChat(() -> Flux.from(rogue), rogueEmitter, System.nanoTime(),
					new AiLatencyMetrics(rogueReg), singleWorker, 2);
			rogueRelease.countDown();
			assertThat(rogueEmitter.awaitDone(5)).isTrue();
			assertThat(rogueCancelled.get()).isTrue();
			assertThat(rogueEmitter.lastError()).isInstanceOf(IllegalStateException.class);
			assertThat(rogueReg.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(1L);
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void handoffCleanupOnTimeoutDisconnectAndEmitterErrorRecordsSingleOutcome() throws Exception {
		ExecutorService singleWorker = namedPool(1, STREAM_WORKER_PREFIX);
		ManualScheduler scheduler = new ManualScheduler();
		try {
			// W0 timeout cancels pending timer; firing late timer does nothing.
			RecordingAiController w0Ctrl = newController(fixedTokensModel(List.of()), new SimpleMeterRegistry(),
					mock(UserClient.class), singleWorker, "handoff", 32);
			w0Ctrl.setMockStreamScheduler(scheduler);
			RecordingSseEmitter w0Emitter = new RecordingSseEmitter();
			w0Ctrl.enqueueEmitter(w0Emitter);
			w0Ctrl.mockStream(5, 25L);
			ManualScheduler.ScheduledEntry timerEntry = scheduler.peekNext();
			assertThat(timerEntry.isDisposed()).isFalse();
			w0Emitter.triggerTimeout();
			w0Emitter.triggerCompletion();
			assertThat(timerEntry.isDisposed()).isTrue();
			// Even if a timer callback already raced past dispose(), it is ignored after cancel.
			scheduler.fireNextIgnoringDispose(TIMER_THREAD_NAME);
			assertThat(w0Emitter.payloads()).isEmpty();

			// W0 queued drain task exits cleanly if timeout arrives while waiting for the worker.
			CountDownLatch w0HogEntered = new CountDownLatch(1);
			CountDownLatch w0ReleaseHog = new CountDownLatch(1);
			singleWorker.execute(() -> {
				w0HogEntered.countDown();
				try {
					w0ReleaseHog.await(5, TimeUnit.SECONDS);
				}
				catch (InterruptedException ex) {
					Thread.currentThread().interrupt();
				}
			});
			assertThat(w0HogEntered.await(5, TimeUnit.SECONDS)).isTrue();
			RecordingSseEmitter w0QueuedEmitter = new RecordingSseEmitter();
			w0Ctrl.enqueueEmitter(w0QueuedEmitter);
			w0Ctrl.mockStream(2, 10L);
			scheduler.fireNextOnThread(TIMER_THREAD_NAME);
			w0QueuedEmitter.triggerTimeout();
			w0ReleaseHog.countDown();
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);
			assertThat(w0QueuedEmitter.payloads()).isEmpty();

			// W1 disconnect (premature onCompletion) cancels upstream and records one cancel outcome.
			AtomicBoolean w1Cancelled = new AtomicBoolean(false);
			Sinks.Many<String> w1Sink = Sinks.many().unicast().onBackpressureBuffer();
			SimpleMeterRegistry w1Reg = new SimpleMeterRegistry();
			RecordingAiController w1Ctrl = newController(
					fluxModel(w1Sink.asFlux().doOnCancel(() -> w1Cancelled.set(true))), w1Reg, mock(UserClient.class),
					singleWorker, "handoff", 32);
			RecordingSseEmitter w1Emitter = new RecordingSseEmitter();
			w1Ctrl.enqueueEmitter(w1Emitter);
			w1Ctrl.summarize(Map.of("prompt", "disconnect"));
			w1Sink.tryEmitNext("first");
			assertThat(w1Emitter.awaitPayloadCount(1, 5)).isTrue();
			w1Emitter.triggerCompletion();
			w1Emitter.triggerTimeout();
			w1Sink.tryEmitNext("late-ignored");
			assertThat(w1Cancelled.get()).isTrue();
			assertThat(w1Reg.get("tweebyte.ai.e2e").tag("outcome", "cancel").timer().count()).isEqualTo(1L);
			assertThat(w1Reg.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(0L);

			// Direct W1 late onNext/onComplete/onError after cancel + pre-subscribe cancel are ignored cleanly.
			AtomicReference<Subscriber<? super String>> rawSub = new AtomicReference<>();
			AtomicBoolean rawSubCancelled = new AtomicBoolean(false);
			Publisher<String> rawPub = sub -> {
				rawSub.set(sub);
				sub.onSubscribe(new Subscription() {
					@Override
					public void request(long n) {
					}

					@Override
					public void cancel() {
						rawSubCancelled.set(true);
					}
				});
			};
			SimpleMeterRegistry rawReg = new SimpleMeterRegistry();
			RecordingSseEmitter rawEmitter = new RecordingSseEmitter();
			HandoffSseStreamer.streamChat(() -> Flux.from(rawPub), rawEmitter, System.nanoTime(),
					new AiLatencyMetrics(rawReg), singleWorker, 4);
			rawEmitter.triggerTimeout();
			assertThat(rawSubCancelled.get()).isTrue();
			rawSub.get().onNext("late-tok");
			rawSub.get().onComplete();
			rawSub.get().onError(new IllegalStateException("late-err"));
			assertThat(rawEmitter.payloads()).isEmpty();
			assertThat(rawReg.get("tweebyte.ai.e2e").tag("outcome", "cancel").timer().count()).isEqualTo(1L);

			// Cancel arriving before onSubscribe immediately cancels the incoming subscription.
			AtomicBoolean preSubCancelled = new AtomicBoolean(false);
			RecordingSseEmitter preSubEmitter = new RecordingSseEmitter();
			Publisher<String> lateSubPub = sub -> {
				preSubEmitter.triggerTimeout();
				sub.onSubscribe(new Subscription() {
					@Override
					public void request(long n) {
					}

					@Override
					public void cancel() {
						preSubCancelled.set(true);
					}
				});
			};
			HandoffSseStreamer.streamChat(() -> Flux.from(lateSubPub), preSubEmitter, System.nanoTime(),
					new AiLatencyMetrics(new SimpleMeterRegistry()), singleWorker, 4);
			assertThat(preSubCancelled.get()).isTrue();

			// Queued W1 drain exits cleanly if termination occurs before the worker runs drain().
			CountDownLatch w1HogEntered = new CountDownLatch(1);
			CountDownLatch w1ReleaseHog = new CountDownLatch(1);
			singleWorker.execute(() -> {
				w1HogEntered.countDown();
				try {
					w1ReleaseHog.await(5, TimeUnit.SECONDS);
				}
				catch (InterruptedException ex) {
					Thread.currentThread().interrupt();
				}
			});
			assertThat(w1HogEntered.await(5, TimeUnit.SECONDS)).isTrue();
			RecordingSseEmitter w1QueuedEmitter = new RecordingSseEmitter();
			HandoffSseStreamer.streamChat(() -> Flux.just("queued-0"), w1QueuedEmitter, System.nanoTime(),
					new AiLatencyMetrics(new SimpleMeterRegistry()), singleWorker, 4);
			w1QueuedEmitter.triggerTimeout();
			w1ReleaseHog.countDown();
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);
			assertThat(w1QueuedEmitter.payloads()).isEmpty();

			// W2 emitter error while tool future is pending cancels BOTH upstream and tool future,
			// and any late tool completion after cancellation is ignored.
			AtomicBoolean w2Cancelled = new AtomicBoolean(false);
			Sinks.Many<String> w2Sink = Sinks.many().unicast().onBackpressureBuffer();
			CompletableFuture<UserDto> pendingTool = new CompletableFuture<>();
			CountDownLatch toolStarted = new CountDownLatch(1);
			UUID userId = UUID.randomUUID();
			UserClient userClient = mock(UserClient.class);
			given(userClient.getUserSummary(userId)).willAnswer(inv -> {
				toolStarted.countDown();
				return pendingTool;
			});
			SimpleMeterRegistry w2Reg = new SimpleMeterRegistry();
			RecordingAiController w2Ctrl = newController(
					fluxModel(w2Sink.asFlux().doOnCancel(() -> w2Cancelled.set(true))), w2Reg, userClient, singleWorker,
					"handoff", 32);
			ReflectionTestUtils.setField(w2Ctrl, "toolCallAfterTokens", 1);
			RecordingSseEmitter w2Emitter = new RecordingSseEmitter();
			w2Ctrl.enqueueEmitter(w2Emitter);
			w2Ctrl.summarizeWithTool(userId, Map.of("prompt", "err"));
			w2Sink.tryEmitNext("t0");
			w2Sink.tryEmitNext("t1");
			assertThat(toolStarted.await(5, TimeUnit.SECONDS)).isTrue();
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);
			w2Emitter.triggerError(new IOException("client reset"));
			w2Emitter.triggerCompletion();
			assertThat(w2Cancelled.get()).isTrue();
			assertThat(pendingTool.isCancelled()).isTrue();
			assertThat(w2Reg.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(1L);
			assertThat(w2Reg.get("tweebyte.ai.e2e").tag("outcome", "cancel").timer().count()).isEqualTo(0L);

			// Timeout racing inside userClient.getUserSummary cancels the returned tool future immediately.
			CompletableFuture<UserDto> racingToolFuture = new CompletableFuture<>();
			RecordingSseEmitter racingW2Emitter = new RecordingSseEmitter();
			UserClient racingClient = mock(UserClient.class);
			given(racingClient.getUserSummary(userId)).willAnswer(inv -> {
				racingW2Emitter.triggerTimeout();
				return racingToolFuture;
			});
			HandoffSseStreamer.streamChatWithTool(() -> Flux.just("r0", "r1"), userId, 1, racingW2Emitter,
					System.nanoTime(), new AiLatencyMetrics(new SimpleMeterRegistry()), racingClient, singleWorker, 4);
			singleWorker.submit(() -> null).get(2, TimeUnit.SECONDS);
			assertThat(racingToolFuture.isCancelled()).isTrue();
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void handoffCleanupOnUpstreamErrorToolFailureAndSendIoException() throws Exception {
		ExecutorService singleWorker = namedPool(1, STREAM_WORKER_PREFIX);
		ManualScheduler scheduler = new ManualScheduler();
		try {
			// W1 upstream error -> single completeWithError + OUTCOME_ERROR.
			SimpleMeterRegistry reg1 = new SimpleMeterRegistry();
			RecordingAiController ctrl1 = newController(
					fluxModel(Flux.concat(Flux.just("ok0"), Flux.error(new IllegalStateException("upstream-boom")))),
					reg1, mock(UserClient.class), singleWorker, "handoff", 32);
			RecordingSseEmitter e1 = new RecordingSseEmitter();
			ctrl1.enqueueEmitter(e1);
			ctrl1.summarize(Map.of("prompt", "p"));
			assertThat(e1.awaitDone(5)).isTrue();
			assertThat(e1.payloads()).containsExactly("ok0");
			assertThat(e1.lastError()).isInstanceOf(IllegalStateException.class);
			assertThat(reg1.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(1L);

			// W2 failed tool future -> single completeWithError + cancels upstream + OUTCOME_ERROR.
			AtomicBoolean w2UpstreamCancelled = new AtomicBoolean(false);
			Sinks.Many<String> w2Sink = Sinks.many().unicast().onBackpressureBuffer();
			UUID userId = UUID.randomUUID();
			UserClient failingClient = mock(UserClient.class);
			given(failingClient.getUserSummary(userId))
				.willReturn(CompletableFuture.failedFuture(new RuntimeException("user-service-down")));
			SimpleMeterRegistry reg2 = new SimpleMeterRegistry();
			RecordingAiController ctrl2 = newController(
					fluxModel(w2Sink.asFlux().doOnCancel(() -> w2UpstreamCancelled.set(true))), reg2, failingClient,
					singleWorker, "handoff", 32);
			ReflectionTestUtils.setField(ctrl2, "toolCallAfterTokens", 1);
			RecordingSseEmitter e2 = new RecordingSseEmitter();
			ctrl2.enqueueEmitter(e2);
			ctrl2.summarizeWithTool(userId, Map.of("prompt", "p"));
			w2Sink.tryEmitNext("t0");
			w2Sink.tryEmitNext("t1");
			assertThat(e2.awaitDone(5)).isTrue();
			assertThat(w2UpstreamCancelled.get()).isTrue();
			assertThat(e2.errorCount()).isEqualTo(1);
			assertThat(reg2.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(1L);

			// W2 synchronous UserClient throw -> single error outcome.
			UserClient throwingClient = mock(UserClient.class);
			given(throwingClient.getUserSummary(userId)).willThrow(new IllegalStateException("sync-tool-boom"));
			SimpleMeterRegistry reg3 = new SimpleMeterRegistry();
			RecordingAiController ctrl3 = newController(fixedTokensModel(List.of("t0", "t1")), reg3, throwingClient,
					singleWorker, "handoff", 32);
			ReflectionTestUtils.setField(ctrl3, "toolCallAfterTokens", 1);
			RecordingSseEmitter e3 = new RecordingSseEmitter();
			ctrl3.enqueueEmitter(e3);
			ctrl3.summarizeWithTool(userId, Map.of("prompt", "p"));
			assertThat(e3.awaitDone(5)).isTrue();
			assertThat(e3.lastError()).isInstanceOf(IllegalStateException.class);
			assertThat(reg3.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(1L);

			// W0 + W1 emitter.send IOException -> cancels timer/upstream, single completeWithError.
			RecordingAiController ctrl4 = newController(fixedTokensModel(List.of("t0", "t1")),
					new SimpleMeterRegistry(), mock(UserClient.class), singleWorker, "handoff", 32);
			ctrl4.setMockStreamScheduler(scheduler);
			RecordingSseEmitter w0IoEmitter = new RecordingSseEmitter();
			w0IoEmitter.failWithIoOnIndex(0);
			ctrl4.enqueueEmitter(w0IoEmitter);
			ctrl4.mockStream(3, 10L);
			scheduler.fireNextOnThread(TIMER_THREAD_NAME);
			assertThat(w0IoEmitter.awaitDone(5)).isTrue();
			assertThat(w0IoEmitter.lastError()).isInstanceOf(IOException.class);
			assertThat(scheduler.pendingCount()).isEqualTo(0);

			RecordingSseEmitter w1IoEmitter = new RecordingSseEmitter();
			w1IoEmitter.failWithIoOnIndex(0);
			ctrl4.enqueueEmitter(w1IoEmitter);
			ctrl4.summarize(Map.of("prompt", "p"));
			assertThat(w1IoEmitter.awaitDone(5)).isTrue();
			assertThat(w1IoEmitter.lastError()).isInstanceOf(IOException.class);

			// W2 null future, null user summary, and IOException while sending the tool event.
			UserClient nullFutureClient = mock(UserClient.class);
			given(nullFutureClient.getUserSummary(userId)).willReturn(null);
			RecordingSseEmitter nullFutureEmitter = new RecordingSseEmitter();
			HandoffSseStreamer.streamChatWithTool(() -> Flux.just("t0", "t1"), userId, 1, nullFutureEmitter,
					System.nanoTime(), new AiLatencyMetrics(new SimpleMeterRegistry()), nullFutureClient, singleWorker,
					4);
			assertThat(nullFutureEmitter.awaitDone(5)).isTrue();
			assertThat(nullFutureEmitter.lastError()).isInstanceOf(IllegalStateException.class);

			UserClient nullUserClient = mock(UserClient.class);
			given(nullUserClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(null));
			RecordingSseEmitter nullUserEmitter = new RecordingSseEmitter();
			HandoffSseStreamer.streamChatWithTool(() -> Flux.just("t0", "t1"), userId, 1, nullUserEmitter,
					System.nanoTime(), new AiLatencyMetrics(new SimpleMeterRegistry()), nullUserClient, singleWorker,
					4);
			assertThat(nullUserEmitter.awaitDone(5)).isTrue();
			assertThat(nullUserEmitter.lastError()).isInstanceOf(NullPointerException.class);

			UserDto eve = new UserDto();
			eve.setUserName("eve");
			UserClient toolIoClient = mock(UserClient.class);
			given(toolIoClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(eve));
			RecordingSseEmitter toolIoEmitter = new RecordingSseEmitter();
			toolIoEmitter.failWithIoOnIndex(1);
			HandoffSseStreamer.streamChatWithTool(() -> Flux.just("t0", "t1"), userId, 1, toolIoEmitter,
					System.nanoTime(), new AiLatencyMetrics(new SimpleMeterRegistry()), toolIoClient, singleWorker, 4);
			assertThat(toolIoEmitter.awaitDone(5)).isTrue();
			assertThat(toolIoEmitter.lastError()).isInstanceOf(IOException.class);

			// Already-closed servlet emitter throwing on complete() or completeWithError() is absorbed.
			RecordingSseEmitter throwCompleteEmitter = new RecordingSseEmitter();
			throwCompleteEmitter.failOnComplete(new IllegalStateException("already completed"));
			HandoffSseStreamer.streamChat(() -> Flux.just("ok"), throwCompleteEmitter, System.nanoTime(),
					new AiLatencyMetrics(new SimpleMeterRegistry()), singleWorker, 4);
			assertThat(throwCompleteEmitter.awaitDone(5)).isTrue();

			RecordingSseEmitter throwErrEmitter = new RecordingSseEmitter();
			throwErrEmitter.failOnCompleteWithError(new IllegalStateException("already errored"));
			HandoffSseStreamer.streamChat(() -> Flux.error(new RuntimeException("boom")), throwErrEmitter,
					System.nanoTime(), new AiLatencyMetrics(new SimpleMeterRegistry()), singleWorker, 4);
			assertThat(throwErrEmitter.awaitDone(5)).isTrue();
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void handoffRejectedWritesUnderAbortPolicyCancelAndRecordSingleError() throws Exception {
		SimpleMeterRegistry registry = new SimpleMeterRegistry();
		Counter rejections = Counter.builder("tweebyte.pool.rejections").register(registry);
		ThreadPoolExecutor abortPool = new ThreadPoolExecutor(1, 1, 60L, TimeUnit.SECONDS, new SynchronousQueue<>(),
				namedFactory(STREAM_WORKER_PREFIX), (runnable, executor) -> {
					rejections.increment();
					throw new RejectedExecutionException("saturated");
				});
		ThreadPoolExecutor midStreamAbortPool = new ThreadPoolExecutor(1, 1, 60L, TimeUnit.SECONDS,
				new ArrayBlockingQueue<>(1), namedFactory("mid-abort-"), (runnable, executor) -> {
					rejections.increment();
					throw new RejectedExecutionException("saturated-mid-stream");
				});
		ManualScheduler scheduler = new ManualScheduler();
		CountDownLatch hogEntered = new CountDownLatch(1);
		CountDownLatch releaseHog = new CountDownLatch(1);
		CountDownLatch hog2Entered = new CountDownLatch(1);
		CountDownLatch releaseHog2 = new CountDownLatch(1);
		try {
			// Occupy the sole platform worker so every initial write burst is rejected by AbortPolicy.
			abortPool.execute(() -> {
				hogEntered.countDown();
				try {
					releaseHog.await(5, TimeUnit.SECONDS);
				}
				catch (InterruptedException ex) {
					Thread.currentThread().interrupt();
				}
			});
			assertThat(hogEntered.await(5, TimeUnit.SECONDS)).isTrue();

			// W0 rejected write: timer callback does not throw, emitter completesWithError.
			RecordingAiController w0Ctrl = newController(fixedTokensModel(List.of()), registry, mock(UserClient.class),
					abortPool, "handoff", 32);
			w0Ctrl.setMockStreamScheduler(scheduler);
			RecordingSseEmitter w0Emitter = new RecordingSseEmitter();
			w0Ctrl.enqueueEmitter(w0Emitter);
			w0Ctrl.mockStream(3, 10L);
			AtomicReference<Throwable> timerUncaught = new AtomicReference<>();
			scheduler.fireNextOnThread(TIMER_THREAD_NAME, timerUncaught);
			assertThat(w0Emitter.awaitDone(5)).isTrue();
			assertThat(timerUncaught.get()).isNull();
			assertThat(w0Emitter.lastError()).isInstanceOf(RejectedExecutionException.class);
			assertThat(scheduler.pendingCount()).isEqualTo(0);

			// W1 rejected write: cancels upstream and records one error outcome.
			AtomicBoolean w1Cancelled = new AtomicBoolean(false);
			Sinks.Many<String> w1Sink = Sinks.many().unicast().onBackpressureBuffer();
			SimpleMeterRegistry w1Reg = new SimpleMeterRegistry();
			RecordingAiController w1Ctrl = newController(
					fluxModel(w1Sink.asFlux().doOnCancel(() -> w1Cancelled.set(true))), w1Reg, mock(UserClient.class),
					abortPool, "handoff", 32);
			RecordingSseEmitter w1Emitter = new RecordingSseEmitter();
			w1Ctrl.enqueueEmitter(w1Emitter);
			w1Ctrl.summarize(Map.of("prompt", "p"));
			w1Sink.tryEmitNext("t0");
			assertThat(w1Emitter.awaitDone(5)).isTrue();
			assertThat(w1Cancelled.get()).isTrue();
			assertThat(w1Emitter.lastError()).isInstanceOf(RejectedExecutionException.class);
			assertThat(w1Reg.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(1L);

			// Mid-stream W2 rejection after token 0 was already flushed: saturate pool while
			// tool future is pending, then complete tool future -> rejects cleanly with 1 outcome.
			AtomicBoolean w2Cancelled = new AtomicBoolean(false);
			Sinks.Many<String> w2Sink = Sinks.many().unicast().onBackpressureBuffer();
			CompletableFuture<UserDto> pendingTool = new CompletableFuture<>();
			CountDownLatch toolInvoked = new CountDownLatch(1);
			UUID userId = UUID.randomUUID();
			UserClient userClient = mock(UserClient.class);
			given(userClient.getUserSummary(userId)).willAnswer(inv -> {
				toolInvoked.countDown();
				return pendingTool;
			});
			SimpleMeterRegistry w2Reg = new SimpleMeterRegistry();
			RecordingAiController w2Ctrl = newController(
					fluxModel(w2Sink.asFlux().doOnCancel(() -> w2Cancelled.set(true))), w2Reg, userClient,
					midStreamAbortPool, "handoff", 32);
			ReflectionTestUtils.setField(w2Ctrl, "toolCallAfterTokens", 1);
			RecordingSseEmitter w2Emitter = new RecordingSseEmitter();
			w2Ctrl.enqueueEmitter(w2Emitter);
			w2Ctrl.summarizeWithTool(userId, Map.of("prompt", "p"));
			w2Sink.tryEmitNext("t0");
			w2Sink.tryEmitNext("t1");
			assertThat(toolInvoked.await(5, TimeUnit.SECONDS)).isTrue();
			assertThat(w2Emitter.awaitPayloadCount(1, 5)).isTrue();

			// Occupy the sole worker (waiting until it enters hog2, proving drain() exited)
			// and fill the 1-slot queue so the next write burst deterministically rejects.
			midStreamAbortPool.execute(() -> {
				hog2Entered.countDown();
				try {
					releaseHog2.await(5, TimeUnit.SECONDS);
				}
				catch (InterruptedException ex) {
					Thread.currentThread().interrupt();
				}
			});
			assertThat(hog2Entered.await(5, TimeUnit.SECONDS)).isTrue();
			midStreamAbortPool.execute(() -> {
			});

			UserDto dave = new UserDto();
			dave.setUserName("dave");
			pendingTool.complete(dave);
			assertThat(w2Emitter.awaitDone(5)).isTrue();
			assertThat(w2Emitter.payloads()).containsExactly("t0");
			assertThat(w2Emitter.lastError()).isInstanceOf(RejectedExecutionException.class);
			assertThat(w2Cancelled.get()).isTrue();
			assertThat(w2Reg.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(1L);
			assertThat(rejections.count()).isEqualTo(3.0);
		}
		finally {
			releaseHog.countDown();
			releaseHog2.countDown();
			abortPool.shutdownNow();
			midStreamAbortPool.shutdownNow();
		}
	}

	@Test
	void dispatchModeValidationAndPoolMetricsGauge() {
		assertThat(StreamDispatchMode.fromProperty("pinned")).isEqualTo(StreamDispatchMode.PINNED);
		assertThat(StreamDispatchMode.fromProperty("handoff")).isEqualTo(StreamDispatchMode.HANDOFF);
		assertThat(StreamDispatchMode.fromProperty("  HANDOFF ")).isEqualTo(StreamDispatchMode.HANDOFF);
		assertThat(StreamDispatchMode.fromProperty(" Pinned ")).isEqualTo(StreamDispatchMode.PINNED);
		assertThatThrownBy(() -> StreamDispatchMode.fromProperty("invalid"))
			.isInstanceOf(IllegalArgumentException.class);
		assertThatThrownBy(() -> StreamDispatchMode.fromProperty(null)).isInstanceOf(IllegalArgumentException.class);

		ExecutorService exec = Executors.newFixedThreadPool(1);
		try {
			AiController ctrl = new AiController(ChatClient.create(fixedTokensModel(List.of())),
					new AiLatencyMetrics(new SimpleMeterRegistry()), mock(UserClient.class), exec);
			ctrl.validateStreamDispatchConfig();

			ReflectionTestUtils.setField(ctrl, "streamDispatchMode", "handoff");
			ctrl.validateStreamDispatchConfig();

			ReflectionTestUtils.setField(ctrl, "streamMailboxCapacity", 0);
			assertThatThrownBy(ctrl::validateStreamDispatchConfig).isInstanceOf(IllegalArgumentException.class);

			ReflectionTestUtils.setField(ctrl, "streamMailboxCapacity", 32);
			ReflectionTestUtils.setField(ctrl, "streamDispatchMode", "bogus");
			assertThatThrownBy(ctrl::validateStreamDispatchConfig).isInstanceOf(IllegalArgumentException.class);

			MeterRegistry pinnedReg = new SimpleMeterRegistry();
			PoolOccupancyMetrics pinnedPoolMetrics = new PoolOccupancyMetrics(exec, pinnedReg);
			ReflectionTestUtils.setField(pinnedPoolMetrics, "streamRejectPolicy", "abort");
			pinnedPoolMetrics.register();
			assertThat(pinnedReg.get("tweebyte.pool.dispatch.mode.info").tag("mode", "pinned").gauge().value())
				.isEqualTo(1.0);

			MeterRegistry handoffReg = new SimpleMeterRegistry();
			PoolOccupancyMetrics handoffPoolMetrics = new PoolOccupancyMetrics(exec, handoffReg);
			ReflectionTestUtils.setField(handoffPoolMetrics, "streamRejectPolicy", "abort");
			ReflectionTestUtils.setField(handoffPoolMetrics, "streamDispatchMode", "handoff");
			handoffPoolMetrics.register();
			assertThat(handoffReg.get("tweebyte.pool.dispatch.mode.info").tag("mode", "handoff").gauge().value())
				.isEqualTo(1.0);

			assertThatThrownBy(() -> HandoffSseStreamer.streamChat(Flux::empty, new RecordingSseEmitter(),
					System.nanoTime(), new AiLatencyMetrics(new SimpleMeterRegistry()), exec, 0))
				.isInstanceOf(IllegalArgumentException.class);
		}
		finally {
			exec.shutdownNow();
		}
	}

	@Test
	void mockMvcWireParityBetweenPinnedAndHandoffForW0W1W2() throws Exception {
		UUID userId = UUID.randomUUID();
		UUID convId = UUID.randomUUID();
		UserDto alice = new UserDto();
		alice.setUserName("alice");
		List<String> tokens = List.of(" tok0 ", "tok1 ", "tok2 ", "tok3 ");
		ExecutorService exec = namedPool(2, STREAM_WORKER_PREFIX);
		try {
			UserClient userClient = mock(UserClient.class);
			given(userClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(alice));

			AiController pinned = new AiController(ChatClient.create(fixedTokensModel(tokens)),
					new AiLatencyMetrics(new SimpleMeterRegistry()), userClient, exec);
			ReflectionTestUtils.setField(pinned, "toolCallAfterTokens", 2);
			ReflectionTestUtils.setField(pinned, "streamDispatchMode", "pinned");

			AiController handoff = new AiController(ChatClient.create(fixedTokensModel(tokens)),
					new AiLatencyMetrics(new SimpleMeterRegistry()), userClient, exec);
			ReflectionTestUtils.setField(handoff, "toolCallAfterTokens", 2);
			ReflectionTestUtils.setField(handoff, "streamDispatchMode", "handoff");

			MockMvc pinnedMvc = MockMvcBuilders.standaloneSetup(pinned).build();
			MockMvc handoffMvc = MockMvcBuilders.standaloneSetup(handoff).build();

			String base = "/tweets/ai/users/" + userId + "/conversations/" + convId;

			String w0Pinned = performAsyncGet(pinnedMvc, base + "/mock-stream?tokens=4&itlMs=1");
			String w0Handoff = performAsyncGet(handoffMvc, base + "/mock-stream?tokens=4&itlMs=1");
			assertThat(w0Handoff).isEqualTo(w0Pinned);

			String w1Pinned = performAsyncPost(pinnedMvc, base + "/summarize", "{\"prompt\":\"hi\"}");
			String w1Handoff = performAsyncPost(handoffMvc, base + "/summarize", "{\"prompt\":\"hi\"}");
			assertThat(w1Handoff).isEqualTo(w1Pinned);

			String w2Pinned = performAsyncPost(pinnedMvc, base + "/summarize-with-tool", "{\"prompt\":\"hi\"}");
			String w2Handoff = performAsyncPost(handoffMvc, base + "/summarize-with-tool", "{\"prompt\":\"hi\"}");
			assertThat(w2Handoff).isEqualTo(w2Pinned);
			assertThat(w2Handoff.lines().filter(line -> line.startsWith("data:")).map(line -> line.replaceFirst("^data: ?", "")))
				.containsExactly(" tok0 ", "tok1 ", "[tool:alice]", "tok2 ", "tok3 ");
		}
		finally {
			exec.shutdownNow();
		}
	}

	private static String performAsyncGet(MockMvc mvc, String url) throws Exception {
		MvcResult started = mvc.perform(get(url).accept(MediaType.TEXT_EVENT_STREAM))
			.andExpect(request().asyncStarted())
			.andReturn();
		started.getAsyncResult(5_000L);
		return mvc.perform(asyncDispatch(started)).andExpect(status().isOk()).andReturn().getResponse()
			.getContentAsString();
	}

	private static String performAsyncPost(MockMvc mvc, String url, String json) throws Exception {
		MvcResult started = mvc
			.perform(post(url).contentType(MediaType.APPLICATION_JSON).content(json).accept(MediaType.TEXT_EVENT_STREAM))
			.andExpect(request().asyncStarted())
			.andReturn();
		started.getAsyncResult(5_000L);
		return mvc.perform(asyncDispatch(started)).andExpect(status().isOk()).andReturn().getResponse()
			.getContentAsString();
	}

	private static RecordingAiController newController(ChatModel model, SimpleMeterRegistry registry,
			UserClient userClient, ExecutorService executor, String mode, int mailboxCapacity) {
		RecordingAiController controller = new RecordingAiController(ChatClient.create(model),
				new AiLatencyMetrics(registry), userClient, executor);
		ReflectionTestUtils.setField(controller, "streamDispatchMode", mode);
		ReflectionTestUtils.setField(controller, "streamMailboxCapacity", mailboxCapacity);
		return controller;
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

	private static ChatModel queueFluxModel(Queue<Flux<String>> sources) {
		return new ChatModel() {
			@Override
			public ChatResponse call(Prompt prompt) {
				return new ChatResponse(List.of(new Generation(new AssistantMessage(""), ChatGenerationMetadata.NULL)));
			}

			@Override
			public Flux<ChatResponse> stream(Prompt prompt) {
				Flux<String> next = sources.poll();
				return next.map(token -> new ChatResponse(
						List.of(new Generation(new AssistantMessage(token), ChatGenerationMetadata.NULL))));
			}
		};
	}

	private static final class RecordingAiController extends AiController {

		private final Queue<SseEmitter> emitters = new ArrayDeque<>();

		private RecordingAiController(ChatClient chatClient, AiLatencyMetrics aiMetrics, UserClient userClient,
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

	private static final class RecordingSseEmitter extends SseEmitter {

		private final List<String> payloads = new CopyOnWriteArrayList<>();

		private final List<String> senderThreads = new CopyOnWriteArrayList<>();

		private final AtomicBoolean inSend = new AtomicBoolean();

		private final AtomicBoolean overlapDetected = new AtomicBoolean();

		private final AtomicInteger completed = new AtomicInteger();

		private final AtomicInteger errored = new AtomicInteger();

		private final AtomicReference<Throwable> lastError = new AtomicReference<>();

		private final CountDownLatch doneLatch = new CountDownLatch(1);

		private final List<Runnable> timeoutCallbacks = new CopyOnWriteArrayList<>();

		private final List<Runnable> completionCallbacks = new CopyOnWriteArrayList<>();

		private final List<Consumer<Throwable>> errorCallbacks = new CopyOnWriteArrayList<>();

		private volatile int pauseIndex = -1;

		private volatile CountDownLatch pauseEntered;

		private volatile CountDownLatch pauseRelease;

		private volatile int failIoIndex = -1;

		private volatile RuntimeException completeFailure;

		private volatile RuntimeException completeWithErrorFailure;

		RecordingSseEmitter() {
			super(0L);
		}

		void pauseOnIndex(int index, CountDownLatch entered, CountDownLatch release) {
			this.pauseIndex = index;
			this.pauseEntered = entered;
			this.pauseRelease = release;
		}

		void failWithIoOnIndex(int index) {
			this.failIoIndex = index;
		}

		void failOnComplete(RuntimeException ex) {
			this.completeFailure = ex;
		}

		void failOnCompleteWithError(RuntimeException ex) {
			this.completeWithErrorFailure = ex;
		}

		@Override
		public void send(SseEventBuilder builder) throws IOException {
			if (!this.inSend.compareAndSet(false, true)) {
				this.overlapDetected.set(true);
			}
			try {
				int idx = this.payloads.size();
				if (idx == this.failIoIndex) {
					throw new IOException("simulated broken pipe at " + idx);
				}
				if (idx == this.pauseIndex) {
					this.pauseEntered.countDown();
					try {
						this.pauseRelease.await(5, TimeUnit.SECONDS);
					}
					catch (InterruptedException ex) {
						Thread.currentThread().interrupt();
						throw new IOException("interrupted", ex);
					}
				}
				this.senderThreads.add(Thread.currentThread().getName());
				this.payloads.add(extractPayload(builder.build()));
			}
			finally {
				this.inSend.set(false);
			}
		}

		@Override
		public synchronized void complete() {
			this.completed.incrementAndGet();
			this.doneLatch.countDown();
			if (this.completeFailure != null) {
				throw this.completeFailure;
			}
			for (Runnable cb : this.completionCallbacks) {
				cb.run();
			}
		}

		@Override
		public synchronized void completeWithError(Throwable ex) {
			this.errored.incrementAndGet();
			this.lastError.set(ex);
			this.doneLatch.countDown();
			if (this.completeWithErrorFailure != null) {
				throw this.completeWithErrorFailure;
			}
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

		void triggerTimeout() {
			for (Runnable cb : this.timeoutCallbacks) {
				cb.run();
			}
		}

		void triggerCompletion() {
			for (Runnable cb : this.completionCallbacks) {
				cb.run();
			}
		}

		void triggerError(Throwable ex) {
			for (Consumer<Throwable> cb : this.errorCallbacks) {
				cb.accept(ex);
			}
		}

		boolean awaitDone(long seconds) throws InterruptedException {
			return this.doneLatch.await(seconds, TimeUnit.SECONDS);
		}

		boolean awaitPayloadCount(int expected, long seconds) throws InterruptedException {
			long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(seconds);
			while (System.nanoTime() < deadline) {
				if (this.payloads.size() >= expected) {
					return true;
				}
				Thread.onSpinWait();
			}
			return this.payloads.size() >= expected;
		}

		List<String> payloads() {
			return new ArrayList<>(this.payloads);
		}

		List<String> senderThreads() {
			return new ArrayList<>(this.senderThreads);
		}

		boolean overlappingSendDetected() {
			return this.overlapDetected.get();
		}

		int completedCount() {
			return this.completed.get();
		}

		int errorCount() {
			return this.errored.get();
		}

		Throwable lastError() {
			return this.lastError.get();
		}

		private static String extractPayload(Set<ResponseBodyEmitter.DataWithMediaType> parts) {
			StringBuilder sb = new StringBuilder();
			for (ResponseBodyEmitter.DataWithMediaType part : parts) {
				Object data = part.getData();
				if (data != null) {
					sb.append(data);
				}
			}
			String raw = sb.toString();
			if (raw.startsWith("data:")) {
				raw = raw.substring(raw.startsWith("data: ") ? "data: ".length() : "data:".length());
			}
			if (raw.endsWith("\n\n")) {
				raw = raw.substring(0, raw.length() - 2);
			}
			return raw;
		}

	}

	private static final class ManualScheduler implements Scheduler {

		private final Object monitor = new Object();

		private final Queue<ScheduledEntry> queue = new ArrayDeque<>();

		private final List<Long> recordedDelays = Collections.synchronizedList(new ArrayList<>());

		@Override
		public Disposable schedule(Runnable task) {
			return schedule(task, 0L, TimeUnit.MILLISECONDS);
		}

		@Override
		public Disposable schedule(Runnable task, long delay, TimeUnit unit) {
			long delayMs = unit.toMillis(delay);
			ScheduledEntry entry = new ScheduledEntry(task);
			synchronized (this.monitor) {
				this.recordedDelays.add(delayMs);
				this.queue.offer(entry);
				this.monitor.notifyAll();
			}
			return entry;
		}

		@Override
		public Worker createWorker() {
			throw new UnsupportedOperationException("Worker not used by MockStreamSession");
		}

		int pendingCount() {
			synchronized (this.monitor) {
				return this.queue.size();
			}
		}

		ScheduledEntry peekNext() {
			synchronized (this.monitor) {
				return this.queue.peek();
			}
		}

		boolean awaitPendingCount(int expected, long seconds) throws InterruptedException {
			long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(seconds);
			synchronized (this.monitor) {
				while (this.queue.size() < expected) {
					long remainingMs = TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime());
					if (remainingMs <= 0L) {
						return false;
					}
					this.monitor.wait(Math.min(remainingMs, 50L));
				}
				return true;
			}
		}

		List<Long> delaysMs() {
			return new ArrayList<>(this.recordedDelays);
		}

		void fireNextOnThread(String threadName) throws InterruptedException {
			fireNextOnThread(threadName, new AtomicReference<>());
		}

		void fireNextOnThread(String threadName, AtomicReference<Throwable> uncaught) throws InterruptedException {
			ScheduledEntry entry;
			synchronized (this.monitor) {
				entry = this.queue.poll();
			}
			assertThat(entry).isNotNull();
			Thread t = new Thread(() -> {
				if (!entry.isDisposed()) {
					entry.task.run();
				}
			}, threadName);
			t.setUncaughtExceptionHandler((thread, ex) -> uncaught.set(ex));
			t.start();
			t.join(5_000L);
		}

		void fireNextIgnoringDispose(String threadName) throws InterruptedException {
			ScheduledEntry entry;
			synchronized (this.monitor) {
				entry = this.queue.poll();
			}
			assertThat(entry).isNotNull();
			Thread t = new Thread(entry.task, threadName);
			t.start();
			t.join(5_000L);
		}

		private static final class ScheduledEntry implements Disposable {

			private final Runnable task;

			private final AtomicBoolean disposed = new AtomicBoolean();

			private ScheduledEntry(Runnable task) {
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

	private static final class TrackingDemandPublisher implements Publisher<String> {

		private final int totalItems;

		private final AtomicLong requested = new AtomicLong();

		private final AtomicInteger emitted = new AtomicInteger();

		private final AtomicBoolean cancelled = new AtomicBoolean();

		private TrackingDemandPublisher(int totalItems) {
			this.totalItems = totalItems;
		}

		@Override
		public void subscribe(Subscriber<? super String> subscriber) {
			AtomicLong budget = new AtomicLong();
			AtomicInteger wip = new AtomicInteger();
			subscriber.onSubscribe(new Subscription() {
				@Override
				public void request(long n) {
					TrackingDemandPublisher.this.requested.addAndGet(n);
					budget.addAndGet(n);
					if (wip.getAndIncrement() != 0) {
						return;
					}
					int missed = 1;
					for (;;) {
						while (!TrackingDemandPublisher.this.cancelled.get() && budget.get() > 0L) {
							int idx = TrackingDemandPublisher.this.emitted.get();
							if (idx >= TrackingDemandPublisher.this.totalItems) {
								subscriber.onComplete();
								return;
							}
							budget.decrementAndGet();
							TrackingDemandPublisher.this.emitted.incrementAndGet();
							subscriber.onNext("tok-" + idx);
						}
						if (!TrackingDemandPublisher.this.cancelled.get()
								&& TrackingDemandPublisher.this.emitted.get() >= TrackingDemandPublisher.this.totalItems) {
							subscriber.onComplete();
							return;
						}
						missed = wip.addAndGet(-missed);
						if (missed == 0) {
							return;
						}
					}
				}

				@Override
				public void cancel() {
					TrackingDemandPublisher.this.cancelled.set(true);
				}
			});
		}

		long totalRequested() {
			return this.requested.get();
		}

		int totalEmitted() {
			return this.emitted.get();
		}

	}

}
