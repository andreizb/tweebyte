/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.service.ai;

import java.io.IOException;
import java.time.Duration;
import java.util.Queue;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Supplier;

import org.reactivestreams.Subscription;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import reactor.core.Disposable;
import reactor.core.publisher.BaseSubscriber;
import reactor.core.publisher.Flux;
import reactor.core.scheduler.Scheduler;

import ro.tweebyte.tweetservice.client.UserClient;
import ro.tweebyte.tweetservice.metrics.AiLatencyMetrics;
import ro.tweebyte.tweetservice.metrics.StreamExecutionTracker;
import ro.tweebyte.tweetservice.metrics.StreamTerminalOutcome;
import ro.tweebyte.tweetservice.metrics.StreamWorkload;
import ro.tweebyte.tweetservice.model.UserDto;

/**
 * Opt-in {@code handoff} SSE dispatcher for async MVC ({@code W0}, {@code W1},
 * {@code W2}).
 *
 * <p>
 * Releases {@code streamExecutor} platform threads while waiting for W0 inter-chunk
 * timers, W1/W2 upstream tokens, and W2's mid-stream tool future. Every blocking servlet
 * {@link SseEmitter#send} and completion write is still serialized onto the same bounded
 * platform {@code streamExecutor} (off timer, upstream, and HTTP callback threads), and
 * W2 still invokes the existing blocking {@link UserClient#getUserSummary(UUID)} on
 * {@code httpClientExecutor}. Neither Servlet writes nor the W2 HTTP client call are
 * claimed to be non-blocking.
 *
 * <p>
 * <strong>Admission and scheduling differences versus {@code pinned}:</strong>
 * <ul>
 * <li>{@code pinned} submits one long-lived task to {@code streamExecutor} synchronously at
 * HTTP admission before returning the {@link SseEmitter}; under {@code AbortPolicy},
 * saturation rejects synchronously before HTTP 200 headers are committed.</li>
 * <li>{@code handoff} submits short write-drain bursts to {@code streamExecutor} only when
 * an event or terminal signal is ready. Concurrent open streams are therefore no longer
 * capped by {@code streamExecutor} pool size alone, and a write-burst rejection under
 * {@code AbortPolicy} can happen either before the first chunk or mid-stream (closing the
 * emitter with error and cancelling upstream/timer/tool work).</li>
 * <li>Because each stream submits multiple drain bursts rather than one task,
 * {@code ThreadPoolExecutor#getCompletedTaskCount()} ({@code tweebyte_pool_tasks_completed})
 * counts drain bursts rather than completed streams in {@code handoff} mode.</li>
 * </ul>
 *
 * @author Andrei Zbarcea
 */
public final class HandoffSseStreamer {

	/** Default per-stream bounded token mailbox size for W1/W2. */
	public static final int DEFAULT_MAILBOX_CAPACITY = 32;

	private static final long NANO_SENTINEL = -1L;

	private static final String TOOL_EVENT_PREFIX = "[tool:";

	private static final Subscription CANCELLED_SUBSCRIPTION = new Subscription() {
		@Override
		public void request(long n) {
			// Terminal sentinel; no upstream demand.
		}

		@Override
		public void cancel() {
			// Terminal sentinel; already cancelled.
		}
	};

	private static final CompletableFuture<UserDto> CANCELLED_TOOL_FUTURE = createCancelledToolFuture();

	private HandoffSseStreamer() {
	}

	private static CompletableFuture<UserDto> createCancelledToolFuture() {
		CompletableFuture<UserDto> future = new CompletableFuture<>();
		future.cancel(false);
		return future;
	}

	private static Queue<String> createMailbox(int mailboxCapacity) {
		if (mailboxCapacity <= 0) {
			throw new IllegalArgumentException(
					"app.concurrency.stream.mailbox-capacity must be positive, got " + mailboxCapacity);
		}
		return new ArrayBlockingQueue<>(mailboxCapacity);
	}

	/**
	 * Starts a {@code W0} non-AI scripted SSE stream without sleeping on a platform stream
	 * worker. Each inter-chunk delay is scheduled as a one-shot wait after the previous
	 * chunk finishes flushing, preventing periodic catch-up bursts and preserving the
	 * exact leading delay ({@code itlMs}), spacing, payload, and completion semantics of
	 * {@code pinned}.
	 * @param emitter target SSE emitter
	 * @param tokens number of chunks to emit
	 * @param itlMs inter-chunk delay in milliseconds (also the first-event delay)
	 * @param executorService bounded platform {@code streamExecutor} for serialized writes
	 * @param scheduler non-blocking timer scheduler for inter-chunk waits
	 * @param aiMetrics stream terminal and worker residency metrics recorder
	 */
	public static void streamMock(SseEmitter emitter, int tokens, long itlMs, ExecutorService executorService,
			Scheduler scheduler, AiLatencyMetrics aiMetrics) {
		new MockStreamSession(emitter, tokens, itlMs, executorService, scheduler, aiMetrics).start();
	}

	/**
	 * Starts a {@code W1} chat SSE stream using bounded reactive demand and serialized
	 * {@code streamExecutor} write bursts.
	 * @param streamSupplier supplies the upstream token {@link Flux}
	 * @param emitter target SSE emitter
	 * @param submitNanos request submission timestamp ({@link System#nanoTime()})
	 * @param aiMetrics latency and stream residency metrics recorder
	 * @param executorService bounded platform {@code streamExecutor} for serialized writes
	 * @param mailboxCapacity maximum buffered upstream tokens per stream (must be &gt; 0)
	 */
	public static void streamChat(Supplier<Flux<String>> streamSupplier, SseEmitter emitter, long submitNanos,
			AiLatencyMetrics aiMetrics, ExecutorService executorService, int mailboxCapacity) {
		streamChat(streamSupplier, emitter, submitNanos, aiMetrics, executorService, mailboxCapacity,
				createMailbox(mailboxCapacity));
	}

	static void streamChat(Supplier<Flux<String>> streamSupplier, SseEmitter emitter, long submitNanos,
			AiLatencyMetrics aiMetrics, ExecutorService executorService, int mailboxCapacity,
			Queue<String> tokenQueue) {
		new ReactiveStreamSession(emitter, submitNanos, aiMetrics, null, null, false, 0, executorService,
				mailboxCapacity, tokenQueue)
			.start(streamSupplier);
	}

	/**
	 * Starts a {@code W2} chat-plus-tool SSE stream using bounded reactive demand,
	 * non-blocking composition of {@link UserClient#getUserSummary(UUID)}, and serialized
	 * {@code streamExecutor} write bursts. Already-requested tokens and upstream
	 * completion remain gated behind the pending tool future until the tool event is
	 * emitted.
	 * @param streamSupplier supplies the upstream token {@link Flux}
	 * @param userId user id queried at the tool boundary
	 * @param toolCallAfterTokens zero-based token count before firing the tool call
	 * @param emitter target SSE emitter
	 * @param submitNanos request submission timestamp ({@link System#nanoTime()})
	 * @param aiMetrics latency and stream residency metrics recorder
	 * @param userClient existing blocking-RestClient user summary client
	 * @param executorService bounded platform {@code streamExecutor} for serialized writes
	 * @param mailboxCapacity maximum buffered upstream tokens per stream (must be &gt; 0)
	 */
	public static void streamChatWithTool(Supplier<Flux<String>> streamSupplier, UUID userId, int toolCallAfterTokens,
			SseEmitter emitter, long submitNanos, AiLatencyMetrics aiMetrics, UserClient userClient,
			ExecutorService executorService, int mailboxCapacity) {
		streamChatWithTool(streamSupplier, userId, toolCallAfterTokens, emitter, submitNanos, aiMetrics, userClient,
				executorService, mailboxCapacity, createMailbox(mailboxCapacity));
	}

	static void streamChatWithTool(Supplier<Flux<String>> streamSupplier, UUID userId, int toolCallAfterTokens,
			SseEmitter emitter, long submitNanos, AiLatencyMetrics aiMetrics, UserClient userClient,
			ExecutorService executorService, int mailboxCapacity, Queue<String> tokenQueue) {
		new ReactiveStreamSession(emitter, submitNanos, aiMetrics, userClient, userId, true, toolCallAfterTokens,
				executorService, mailboxCapacity, tokenQueue)
			.start(streamSupplier);
	}

	private static void completeQuietly(SseEmitter emitter) {
		try {
			emitter.complete();
		}
		catch (RuntimeException ignored) {
			// Servlet container may already have completed or timed out the emitter.
		}
	}

	private static void completeWithErrorQuietly(SseEmitter emitter, Throwable ex) {
		try {
			emitter.completeWithError(ex);
		}
		catch (RuntimeException ignored) {
			// Servlet container may already have completed or timed out the emitter.
		}
	}

	private enum DrainStep {

		PROGRESSED, IDLE, TERMINATED

	}

	private static final class ToolResult {

		private final String userName;

		private final long durationNanos;

		private final Throwable error;

		private ToolResult(String userName, long durationNanos, Throwable error) {
			this.userName = userName;
			this.durationNanos = durationNanos;
			this.error = error;
		}

		private static ToolResult success(String userName, long durationNanos) {
			return new ToolResult(userName, durationNanos, null);
		}

		private static ToolResult failure(Throwable error) {
			return new ToolResult(null, 0L, error);
		}

	}

	/**
	 * Per-request W0 state machine: chains one-shot timer waits on {@code scheduler} with
	 * serialized blocking {@link SseEmitter#send} bursts on {@code executorService}.
	 */
	private static final class MockStreamSession {

		private final SseEmitter emitter;

		private final int tokens;

		private final long itlMs;

		private final ExecutorService executorService;

		private final Scheduler scheduler;

		private final StreamExecutionTracker tracker;

		private final AtomicInteger wip = new AtomicInteger();

		private final Object timerLock = new Object();

		private Disposable currentTimer;

		private int emittedChunks;

		private MockStreamSession(SseEmitter emitter, int tokens, long itlMs, ExecutorService executorService,
				Scheduler scheduler, AiLatencyMetrics aiMetrics) {
			this.emitter = emitter;
			this.tokens = tokens;
			this.itlMs = itlMs;
			this.executorService = executorService;
			this.scheduler = scheduler;
			this.tracker = aiMetrics.newStreamTracker(StreamWorkload.W0, StreamDispatchMode.HANDOFF);
		}

		private void start() {
			this.emitter.onTimeout(() -> finish(StreamTerminalOutcome.CANCELLED, false, null));
			this.emitter.onCompletion(() -> finish(StreamTerminalOutcome.CANCELLED, false, null));
			this.emitter.onError(ex -> finish(StreamTerminalOutcome.FAILED, false, null));

			if (this.tokens <= 0) {
				scheduleDrain();
				return;
			}
			if (this.itlMs < 0L) {
				finish(StreamTerminalOutcome.FAILED, false, new IllegalArgumentException("timeout value is negative"));
				return;
			}
			scheduleNextChunk();
		}

		private void scheduleNextChunk() {
			Disposable scheduled;
			try {
				scheduled = this.scheduler.schedule(this::onChunkDue, this.itlMs, TimeUnit.MILLISECONDS);
			}
			catch (RuntimeException ex) {
				finish(StreamTerminalOutcome.FAILED, false, ex);
				return;
			}
			boolean disposeNow = false;
			synchronized (this.timerLock) {
				if (this.tracker.isTerminated()) {
					disposeNow = true;
				}
				else {
					this.currentTimer = scheduled;
				}
			}
			if (disposeNow) {
				scheduled.dispose();
			}
		}

		private void onChunkDue() {
			if (this.tracker.isTerminated()) {
				return;
			}
			scheduleDrain();
		}

		private void scheduleDrain() {
			if (this.wip.getAndIncrement() == 0) {
				try {
					this.executorService.execute(this::drain);
				}
				catch (RejectedExecutionException ex) {
					finish(StreamTerminalOutcome.REJECTED, false, ex);
				}
			}
		}

		private void drain() {
			long sliceStart = this.tracker.onSliceStart();
			if (sliceStart == StreamExecutionTracker.SLICE_SKIPPED) {
				return;
			}
			try {
				int missed = 1;
				for (;;) {
					if (this.emittedChunks >= this.tokens) {
						finish(StreamTerminalOutcome.COMPLETED, true, null);
						return;
					}
					try {
						this.emitter.send(SseEmitter.event().data(SemanticChunks.word(this.emittedChunks)));
					}
					catch (IOException | RuntimeException ex) {
						finish(StreamTerminalOutcome.FAILED, false, ex);
						return;
					}
					this.emittedChunks++;
					if (this.tracker.isTerminated()) {
						return;
					}
					if (this.emittedChunks >= this.tokens) {
						finish(StreamTerminalOutcome.COMPLETED, true, null);
						return;
					}
					scheduleNextChunk();
					missed = this.wip.addAndGet(-missed);
					if (missed == 0) {
						return;
					}
				}
			}
			finally {
				this.tracker.onSliceEnd(sliceStart);
			}
		}

		private void cancelTimer() {
			Disposable toDispose;
			synchronized (this.timerLock) {
				toDispose = this.currentTimer;
				this.currentTimer = null;
			}
			if (toDispose != null) {
				toDispose.dispose();
			}
		}

		private void finish(StreamTerminalOutcome terminalOutcome, boolean completeEmitter, Throwable error) {
			if (!this.tracker.markTerminal(terminalOutcome)) {
				return;
			}
			cancelTimer();
			if (error != null) {
				completeWithErrorQuietly(this.emitter, error);
			}
			else if (completeEmitter) {
				completeQuietly(this.emitter);
			}
		}

	}

	/**
	 * Per-request W1/W2 state machine: subscribes to the upstream token {@link Flux} with
	 * bounded demand ({@code mailboxCapacity}), gates W2's post-boundary tokens and
	 * completion behind the non-blocking tool future, and serializes all blocking
	 * {@link SseEmitter} writes onto {@code executorService}.
	 */
	private static final class ReactiveStreamSession {

		private final SseEmitter emitter;

		private final long submitNanos;

		private final AiLatencyMetrics aiMetrics;

		private final UserClient userClient;

		private final UUID userId;

		private final boolean toolEnabled;

		private final int toolCallAfterTokens;

		private final ExecutorService executorService;

		private final int mailboxCapacity;

		private final Queue<String> tokenQueue;

		private final StreamExecutionTracker tracker;

		private final AtomicInteger wip = new AtomicInteger();

		private final AtomicReference<Subscription> subscription = new AtomicReference<>();

		private final AtomicReference<CompletableFuture<UserDto>> toolFuture = new AtomicReference<>();

		private final AtomicReference<Throwable> upstreamError = new AtomicReference<>();

		private final AtomicReference<ToolResult> toolResult = new AtomicReference<>();

		private volatile boolean upstreamCompleted;

		private volatile boolean awaitingTool;

		private long firstTokenNanos = NANO_SENTINEL;

		private long lastTokenNanos = NANO_SENTINEL;

		private int emittedTokens;

		private boolean toolStarted;

		private boolean toolDone;

		private ReactiveStreamSession(SseEmitter emitter, long submitNanos, AiLatencyMetrics aiMetrics,
				UserClient userClient, UUID userId, boolean toolEnabled, int toolCallAfterTokens,
				ExecutorService executorService, int mailboxCapacity, Queue<String> tokenQueue) {
			this.emitter = emitter;
			this.submitNanos = submitNanos;
			this.aiMetrics = aiMetrics;
			this.userClient = userClient;
			this.userId = userId;
			this.toolEnabled = toolEnabled;
			this.toolCallAfterTokens = toolCallAfterTokens;
			this.executorService = executorService;
			this.mailboxCapacity = mailboxCapacity;
			this.tokenQueue = tokenQueue;
			this.tracker = aiMetrics.newStreamTracker(toolEnabled ? StreamWorkload.W2 : StreamWorkload.W1,
					StreamDispatchMode.HANDOFF);
		}

		private void start(Supplier<Flux<String>> streamSupplier) {
			this.emitter.onTimeout(
					() -> finish(AiLatencyMetrics.OUTCOME_CANCEL, StreamTerminalOutcome.CANCELLED, false, null));
			this.emitter.onCompletion(
					() -> finish(AiLatencyMetrics.OUTCOME_CANCEL, StreamTerminalOutcome.CANCELLED, false, null));
			this.emitter
				.onError(ex -> finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false, null));

			try {
				Flux<String> flux = streamSupplier.get();
				flux.subscribe(new BoundedTokenSubscriber());
			}
			catch (RuntimeException ex) {
				finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false, ex);
			}
		}

		private void scheduleDrain() {
			if (this.wip.getAndIncrement() == 0) {
				try {
					this.executorService.execute(this::drain);
				}
				catch (RejectedExecutionException ex) {
					finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.REJECTED, false, ex);
				}
			}
		}

		private void drain() {
			long sliceStart = this.tracker.onSliceStart();
			if (sliceStart == StreamExecutionTracker.SLICE_SKIPPED) {
				this.tokenQueue.clear();
				return;
			}
			try {
				int missed = 1;
				for (;;) {
					DrainStep step = processNextEvent();
					if (step == DrainStep.TERMINATED) {
						this.tokenQueue.clear();
						return;
					}
					if (step == DrainStep.PROGRESSED) {
						continue;
					}
					missed = this.wip.addAndGet(-missed);
					if (missed == 0) {
						return;
					}
				}
			}
			finally {
				this.tracker.onSliceEnd(sliceStart);
			}
		}

		private DrainStep processNextEvent() {
			if (this.tracker.isTerminated()) {
				return DrainStep.TERMINATED;
			}
			if (this.toolEnabled && !this.toolDone && this.emittedTokens >= this.toolCallAfterTokens) {
				return processToolBoundary();
			}

			// Read upstream terminal signals BEFORE polling tokenQueue so an upstream
			// onNext(lastToken) + onComplete()/onError() racing after an empty poll can
			// never observe completion/error first and discard lastToken.
			boolean completed = this.upstreamCompleted;
			Throwable err = this.upstreamError.get();
			String token = this.tokenQueue.poll();
			if (token != null) {
				return emitToken(token);
			}

			return processUpstreamTerminal(completed, err);
		}

		private DrainStep processToolBoundary() {
			// Read upstream terminal signals BEFORE peeking tokenQueue so an upstream
			// onNext(t_k) + onComplete()/onError() racing after an empty peek can never
			// skip the W2 tool call and discard t_k.
			boolean completed = this.upstreamCompleted;
			Throwable err = this.upstreamError.get();
			if (this.tokenQueue.peek() == null) {
				return processUpstreamTerminal(completed, err);
			}
			if (!this.toolStarted) {
				this.toolStarted = true;
				this.awaitingTool = true;
				launchToolCall();
				if (this.tracker.isTerminated()) {
					return DrainStep.TERMINATED;
				}
			}
			ToolResult result = this.toolResult.get();
			if (result == null) {
				return DrainStep.IDLE;
			}
			this.awaitingTool = false;
			if (result.error != null) {
				finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false, result.error);
				return DrainStep.TERMINATED;
			}
			this.aiMetrics.recordToolCall(Duration.ofNanos(result.durationNanos));
			long serStart = System.nanoTime();
			try {
				this.emitter.send(SseEmitter.event().data(TOOL_EVENT_PREFIX + result.userName + "]"));
			}
			catch (IOException | RuntimeException ex) {
				finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false, ex);
				return DrainStep.TERMINATED;
			}
			this.aiMetrics.recordSerialize(Duration.ofNanos(System.nanoTime() - serStart));
			this.lastTokenNanos = System.nanoTime();
			this.toolDone = true;
			return DrainStep.PROGRESSED;
		}

		private void launchToolCall() {
			long toolStartNanos = System.nanoTime();
			CompletableFuture<UserDto> future;
			try {
				future = this.userClient.getUserSummary(this.userId);
				if (future == null) {
					finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false,
							new IllegalStateException("UserClient returned null future"));
					return;
				}
			}
			catch (RuntimeException ex) {
				finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false, ex);
				return;
			}
			if (!this.toolFuture.compareAndSet(null, future)) {
				future.cancel(false);
				return;
			}
			future.whenComplete((user, err) -> {
				if (this.tracker.isTerminated()) {
					return;
				}
				long durationNanos = System.nanoTime() - toolStartNanos;
				if (err != null) {
					this.toolResult.compareAndSet(null, ToolResult.failure(err));
				}
				else if (user == null) {
					this.toolResult.compareAndSet(null,
							ToolResult.failure(new NullPointerException("User summary was null")));
				}
				else {
					this.toolResult.compareAndSet(null, ToolResult.success(user.getUserName(), durationNanos));
				}
				this.awaitingTool = false;
				scheduleDrain();
			});
		}

		private DrainStep emitToken(String token) {
			long now = System.nanoTime();
			if (this.firstTokenNanos == NANO_SENTINEL) {
				this.firstTokenNanos = now;
				this.aiMetrics.recordTtft(Duration.ofNanos(now - this.submitNanos));
			}
			else {
				this.aiMetrics.recordItl(Duration.ofNanos(now - this.lastTokenNanos));
			}
			this.lastTokenNanos = now;
			long serStart = System.nanoTime();
			try {
				this.emitter.send(SseEmitter.event().data(token));
			}
			catch (IOException | RuntimeException ex) {
				finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false, ex);
				return DrainStep.TERMINATED;
			}
			this.aiMetrics.recordSerialize(Duration.ofNanos(System.nanoTime() - serStart));
			this.emittedTokens++;
			this.subscription.get().request(1L);
			return DrainStep.PROGRESSED;
		}

		private DrainStep processUpstreamTerminal(boolean completed, Throwable err) {
			if (err != null) {
				finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false, err);
				return DrainStep.TERMINATED;
			}
			if (completed) {
				finish(AiLatencyMetrics.OUTCOME_SUCCESS, StreamTerminalOutcome.COMPLETED, true, null);
				return DrainStep.TERMINATED;
			}
			return DrainStep.IDLE;
		}

		private void cancelResources() {
			Subscription sub = this.subscription.getAndSet(CANCELLED_SUBSCRIPTION);
			if (sub != null) {
				sub.cancel();
			}
			CompletableFuture<UserDto> pendingTool = this.toolFuture.getAndSet(CANCELLED_TOOL_FUTURE);
			if (pendingTool != null) {
				pendingTool.cancel(false);
			}
			this.tokenQueue.clear();
		}

		private void finish(String e2eOutcome, StreamTerminalOutcome terminalOutcome, boolean completeEmitter,
				Throwable error) {
			if (!this.tracker.markTerminal(terminalOutcome)) {
				return;
			}
			cancelResources();
			this.aiMetrics.recordEndToEnd(Duration.ofNanos(System.nanoTime() - this.submitNanos), e2eOutcome);
			if (error != null) {
				completeWithErrorQuietly(this.emitter, error);
			}
			else if (completeEmitter) {
				completeQuietly(this.emitter);
			}
		}

		private final class BoundedTokenSubscriber extends BaseSubscriber<String> {

			@Override
			protected void hookOnSubscribe(Subscription s) {
				if (!ReactiveStreamSession.this.subscription.compareAndSet(null, s)) {
					s.cancel();
					return;
				}
				s.request(ReactiveStreamSession.this.mailboxCapacity);
			}

			@Override
			protected void hookOnNext(String token) {
				if (ReactiveStreamSession.this.tracker.isTerminated()) {
					return;
				}
				if (!ReactiveStreamSession.this.tokenQueue.offer(token)) {
					finish(AiLatencyMetrics.OUTCOME_ERROR, StreamTerminalOutcome.FAILED, false,
							new IllegalStateException("Stream mailbox capacity exceeded: "
									+ ReactiveStreamSession.this.mailboxCapacity));
					return;
				}
				if (!ReactiveStreamSession.this.awaitingTool) {
					scheduleDrain();
				}
			}

			@Override
			protected void hookOnComplete() {
				if (ReactiveStreamSession.this.tracker.isTerminated()) {
					return;
				}
				ReactiveStreamSession.this.upstreamCompleted = true;
				if (!ReactiveStreamSession.this.awaitingTool) {
					scheduleDrain();
				}
			}

			@Override
			protected void hookOnError(Throwable throwable) {
				if (ReactiveStreamSession.this.tracker.isTerminated()) {
					return;
				}
				ReactiveStreamSession.this.upstreamError.compareAndSet(null, throwable);
				if (!ReactiveStreamSession.this.awaitingTool) {
					scheduleDrain();
				}
			}

		}

	}

}
