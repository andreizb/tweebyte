/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.service.ai;

import java.io.IOException;
import java.util.AbstractQueue;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.web.servlet.mvc.method.annotation.ResponseBodyEmitter;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import reactor.core.publisher.Sinks;

import ro.tweebyte.tweetservice.client.UserClient;
import ro.tweebyte.tweetservice.metrics.AiLatencyMetrics;
import ro.tweebyte.tweetservice.metrics.StreamTerminalOutcome;
import ro.tweebyte.tweetservice.metrics.StreamWorkload;
import ro.tweebyte.tweetservice.model.UserDto;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;

/**
 * Deterministic forced-interleaving regression tests for the W1 ordinary-drain and W2
 * tool-boundary race where upstream delivers a final token and terminal completion/error
 * right after the consumer observes an empty queue poll/peek.
 */
class HandoffSseStreamerRaceTests {

	@Test
	void ordinaryDrain_upstreamCompletionAfterEmptyPollDoesNotDropFinalToken() throws Exception {
		ExecutorService singleWorker = Executors.newSingleThreadExecutor();
		try {
			// 1) Force onNext("t1-final") + onComplete() right after poll() returns null.
			SimpleMeterRegistry completeReg = new SimpleMeterRegistry();
			Sinks.Many<String> completeSink = Sinks.many().unicast().onBackpressureBuffer();
			// Let the first producer release the sink before the mailbox hook emits the terminal signal.
			CompletableFuture<Void> completeSeedEmitted = new CompletableFuture<>();
			AtomicBoolean completeHookFired = new AtomicBoolean(false);
			InterceptingMailbox completeQueue = InterceptingMailbox.onFirstEmptyPoll(4, () -> {
				completeHookFired.set(true);
				runOnSeparateThread(() -> {
					completeSeedEmitted.join();
					completeSink.tryEmitNext("t1-final").orThrow();
					completeSink.tryEmitComplete().orThrow();
				});
			});
			CapturingSseEmitter completeEmitter = new CapturingSseEmitter();

			HandoffSseStreamer.streamChat(completeSink::asFlux, completeEmitter, System.nanoTime(),
					new AiLatencyMetrics(completeReg), singleWorker, 4, completeQueue);
			completeSink.tryEmitNext("t0").orThrow();
			completeSeedEmitted.complete(null);

			assertThat(completeEmitter.awaitDone(5)).isTrue();
			singleWorker.submit(() -> null).get(5, TimeUnit.SECONDS);

			assertThat(completeHookFired.get()).isTrue();
			assertThat(completeEmitter.payloads()).containsExactly("t0", "t1-final");
			assertThat(completeEmitter.completedCount()).isEqualTo(1);
			assertThat(completeEmitter.errorCount()).isEqualTo(0);
			assertThat(terminalCount(completeReg, StreamWorkload.W1, StreamTerminalOutcome.COMPLETED)).isEqualTo(1.0);
			assertThat(totalTerminals(completeReg, StreamWorkload.W1)).isEqualTo(1.0);
			assertThat(completeReg.get("tweebyte.ai.e2e").tag("outcome", "success").timer().count()).isEqualTo(1L);
			assertThat(completeReg.get("tweebyte.ai.e2e").tag("outcome", "error").timer().count()).isEqualTo(0L);

			// 2) Same forced interleaving with onNext("t1-before-err") + onError(...):
			// the pre-error token must still be emitted before recording exactly one failure.
			SimpleMeterRegistry errReg = new SimpleMeterRegistry();
			Sinks.Many<String> errSink = Sinks.many().unicast().onBackpressureBuffer();
			CompletableFuture<Void> errSeedEmitted = new CompletableFuture<>();
			AtomicBoolean errHookFired = new AtomicBoolean(false);
			InterceptingMailbox errQueue = InterceptingMailbox.onFirstEmptyPoll(4, () -> {
				errHookFired.set(true);
				runOnSeparateThread(() -> {
					errSeedEmitted.join();
					errSink.tryEmitNext("t1-before-err").orThrow();
					errSink.tryEmitError(new IllegalStateException("late-upstream-boom")).orThrow();
				});
			});
			CapturingSseEmitter errEmitter = new CapturingSseEmitter();

			HandoffSseStreamer.streamChat(errSink::asFlux, errEmitter, System.nanoTime(), new AiLatencyMetrics(errReg),
					singleWorker, 4, errQueue);
			errSink.tryEmitNext("t0").orThrow();
			errSeedEmitted.complete(null);

			assertThat(errEmitter.awaitDone(5)).isTrue();
			singleWorker.submit(() -> null).get(5, TimeUnit.SECONDS);

			assertThat(errHookFired.get()).isTrue();
			assertThat(errEmitter.payloads()).containsExactly("t0", "t1-before-err");
			assertThat(errEmitter.completedCount()).isEqualTo(0);
			assertThat(errEmitter.errorCount()).isEqualTo(1);
			assertThat(errEmitter.lastError()).isInstanceOf(IllegalStateException.class);
			assertThat(terminalCount(errReg, StreamWorkload.W1, StreamTerminalOutcome.FAILED)).isEqualTo(1.0);
			assertThat(totalTerminals(errReg, StreamWorkload.W1)).isEqualTo(1.0);
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	@Test
	void w2ToolBoundary_upstreamCompletionAfterEmptyPeekDoesNotDropToolOrFinalToken() throws Exception {
		ExecutorService singleWorker = Executors.newSingleThreadExecutor();
		UUID userId = UUID.randomUUID();
		UserDto alice = new UserDto();
		alice.setUserName("alice");
		try {
			// 1) Force onNext("t2-final") + onComplete() right after peek() at the W2 tool
			// boundary returns null (emittedTokens == toolCallAfterTokens == 2).
			SimpleMeterRegistry completeReg = new SimpleMeterRegistry();
			Sinks.Many<String> completeSink = Sinks.many().unicast().onBackpressureBuffer();
			UserClient completeClient = mock(UserClient.class);
			given(completeClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(alice));
			CompletableFuture<Void> completeSeedEmitted = new CompletableFuture<>();
			AtomicBoolean completeHookFired = new AtomicBoolean(false);
			InterceptingMailbox completeQueue = InterceptingMailbox.onFirstEmptyPeek(4, () -> {
				completeHookFired.set(true);
				runOnSeparateThread(() -> {
					completeSeedEmitted.join();
					completeSink.tryEmitNext("t2-final").orThrow();
					completeSink.tryEmitComplete().orThrow();
				});
			});
			CapturingSseEmitter completeEmitter = new CapturingSseEmitter();

			HandoffSseStreamer.streamChatWithTool(completeSink::asFlux, userId, 2, completeEmitter, System.nanoTime(),
					new AiLatencyMetrics(completeReg), completeClient, singleWorker, 4, completeQueue);
			completeSink.tryEmitNext("t0").orThrow();
			completeSink.tryEmitNext("t1").orThrow();
			completeSeedEmitted.complete(null);

			assertThat(completeEmitter.awaitDone(5)).isTrue();
			singleWorker.submit(() -> null).get(5, TimeUnit.SECONDS);

			assertThat(completeHookFired.get()).isTrue();
			assertThat(completeEmitter.payloads()).containsExactly("t0", "t1", "[tool:alice]", "t2-final");
			verify(completeClient, times(1)).getUserSummary(userId);
			assertThat(completeReg.get("tweebyte.ai.tool").timer().count()).isEqualTo(1L);
			assertThat(completeEmitter.completedCount()).isEqualTo(1);
			assertThat(completeEmitter.errorCount()).isEqualTo(0);
			assertThat(terminalCount(completeReg, StreamWorkload.W2, StreamTerminalOutcome.COMPLETED)).isEqualTo(1.0);
			assertThat(totalTerminals(completeReg, StreamWorkload.W2)).isEqualTo(1.0);
			assertThat(completeReg.get("tweebyte.ai.e2e").tag("outcome", "success").timer().count()).isEqualTo(1L);

			// 2) Same forced interleaving at W2 tool boundary with onNext("t2-before-err")
			// + onError(...): one tool event and the token must emit in order before FAILED.
			SimpleMeterRegistry errReg = new SimpleMeterRegistry();
			Sinks.Many<String> errSink = Sinks.many().unicast().onBackpressureBuffer();
			UserClient errClient = mock(UserClient.class);
			given(errClient.getUserSummary(userId)).willReturn(CompletableFuture.completedFuture(alice));
			CompletableFuture<Void> errSeedEmitted = new CompletableFuture<>();
			AtomicBoolean errHookFired = new AtomicBoolean(false);
			InterceptingMailbox errQueue = InterceptingMailbox.onFirstEmptyPeek(4, () -> {
				errHookFired.set(true);
				runOnSeparateThread(() -> {
					errSeedEmitted.join();
					errSink.tryEmitNext("t2-before-err").orThrow();
					errSink.tryEmitError(new IllegalStateException("tool-boundary-boom")).orThrow();
				});
			});
			CapturingSseEmitter errEmitter = new CapturingSseEmitter();

			HandoffSseStreamer.streamChatWithTool(errSink::asFlux, userId, 2, errEmitter, System.nanoTime(),
					new AiLatencyMetrics(errReg), errClient, singleWorker, 4, errQueue);
			errSink.tryEmitNext("t0").orThrow();
			errSink.tryEmitNext("t1").orThrow();
			errSeedEmitted.complete(null);

			assertThat(errEmitter.awaitDone(5)).isTrue();
			singleWorker.submit(() -> null).get(5, TimeUnit.SECONDS);

			assertThat(errHookFired.get()).isTrue();
			assertThat(errEmitter.payloads()).containsExactly("t0", "t1", "[tool:alice]", "t2-before-err");
			verify(errClient, times(1)).getUserSummary(userId);
			assertThat(errReg.get("tweebyte.ai.tool").timer().count()).isEqualTo(1L);
			assertThat(errEmitter.completedCount()).isEqualTo(0);
			assertThat(errEmitter.errorCount()).isEqualTo(1);
			assertThat(errEmitter.lastError()).isInstanceOf(IllegalStateException.class);
			assertThat(terminalCount(errReg, StreamWorkload.W2, StreamTerminalOutcome.FAILED)).isEqualTo(1.0);
			assertThat(totalTerminals(errReg, StreamWorkload.W2)).isEqualTo(1.0);
		}
		finally {
			singleWorker.shutdownNow();
		}
	}

	private static void runOnSeparateThread(Runnable action) {
		AtomicReference<Throwable> uncaught = new AtomicReference<>();
		Thread producer = new Thread(action, "race-upstream-producer");
		producer.setUncaughtExceptionHandler((t, ex) -> uncaught.set(ex));
		producer.start();
		try {
			producer.join(5_000L);
		}
		catch (InterruptedException ex) {
			Thread.currentThread().interrupt();
			throw new IllegalStateException("Interrupted waiting for producer thread", ex);
		}
		assertThat(producer.isAlive()).isFalse();
		assertThat(uncaught.get()).isNull();
	}

	private static double terminalCount(MeterRegistry registry, StreamWorkload workload,
			StreamTerminalOutcome outcome) {
		Counter counter = registry.find("tweebyte.stream.terminal")
			.tag("workload", workload.tagValue())
			.tag("arm", StreamDispatchMode.HANDOFF.propertyValue())
			.tag("outcome", outcome.tagValue())
			.counter();
		assertThat(counter).isNotNull();
		return counter.count();
	}

	private static double totalTerminals(MeterRegistry registry, StreamWorkload workload) {
		double sum = 0.0;
		for (StreamTerminalOutcome outcome : StreamTerminalOutcome.values()) {
			sum += terminalCount(registry, workload, outcome);
		}
		return sum;
	}

	/**
	 * Bounded mailbox wrapper that deterministically triggers a producer callback right
	 * after {@link ArrayBlockingQueue#poll()} or {@link ArrayBlockingQueue#peek()}
	 * returns {@code null} (with the queue lock already released), forcing the exact
	 * empty-read / upstream-terminal interleaving.
	 */
	private static final class InterceptingMailbox extends AbstractQueue<String> {

		private final ArrayBlockingQueue<String> delegate;

		private final Runnable onEmptyPoll;

		private final Runnable onEmptyPeek;

		private final AtomicBoolean pollHookArmed;

		private final AtomicBoolean peekHookArmed;

		private InterceptingMailbox(int capacity, Runnable onEmptyPoll, Runnable onEmptyPeek) {
			this.delegate = new ArrayBlockingQueue<>(capacity);
			this.onEmptyPoll = onEmptyPoll;
			this.onEmptyPeek = onEmptyPeek;
			this.pollHookArmed = new AtomicBoolean(onEmptyPoll != null);
			this.peekHookArmed = new AtomicBoolean(onEmptyPeek != null);
		}

		private static InterceptingMailbox onFirstEmptyPoll(int capacity, Runnable hook) {
			return new InterceptingMailbox(capacity, hook, null);
		}

		private static InterceptingMailbox onFirstEmptyPeek(int capacity, Runnable hook) {
			return new InterceptingMailbox(capacity, null, hook);
		}

		@Override
		public boolean offer(String value) {
			return this.delegate.offer(value);
		}

		@Override
		public String poll() {
			String value = this.delegate.poll();
			if (value == null && this.pollHookArmed.compareAndSet(true, false)) {
				this.onEmptyPoll.run();
			}
			return value;
		}

		@Override
		public String peek() {
			String value = this.delegate.peek();
			if (value == null && this.peekHookArmed.compareAndSet(true, false)) {
				this.onEmptyPeek.run();
			}
			return value;
		}

		@Override
		public void clear() {
			this.delegate.clear();
		}

		@Override
		public Iterator<String> iterator() {
			return this.delegate.iterator();
		}

		@Override
		public int size() {
			return this.delegate.size();
		}

	}

	private static final class CapturingSseEmitter extends SseEmitter {

		private final List<String> payloads = new CopyOnWriteArrayList<>();

		private final AtomicInteger completed = new AtomicInteger();

		private final AtomicInteger errored = new AtomicInteger();

		private final AtomicReference<Throwable> lastError = new AtomicReference<>();

		private final CountDownLatch doneLatch = new CountDownLatch(1);

		CapturingSseEmitter() {
			super(0L);
		}

		@Override
		public void send(SseEventBuilder builder) throws IOException {
			this.payloads.add(extractPayload(builder.build()));
		}

		@Override
		public synchronized void complete() {
			this.completed.incrementAndGet();
			this.doneLatch.countDown();
		}

		@Override
		public synchronized void completeWithError(Throwable ex) {
			this.errored.incrementAndGet();
			this.lastError.set(ex);
			this.doneLatch.countDown();
		}

		boolean awaitDone(long seconds) throws InterruptedException {
			return this.doneLatch.await(seconds, TimeUnit.SECONDS);
		}

		List<String> payloads() {
			return new ArrayList<>(this.payloads);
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

}
