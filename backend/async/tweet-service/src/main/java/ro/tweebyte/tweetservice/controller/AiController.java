/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.controller;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.time.Duration;
import java.util.Iterator;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.Consumer;

import jakarta.annotation.PostConstruct;
import lombok.RequiredArgsConstructor;
import org.springframework.ai.chat.client.ChatClient;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import reactor.core.scheduler.Scheduler;
import reactor.core.scheduler.Schedulers;

import ro.tweebyte.tweetservice.client.UserClient;
import ro.tweebyte.tweetservice.metrics.AiLatencyMetrics;
import ro.tweebyte.tweetservice.metrics.StreamExecutionTracker;
import ro.tweebyte.tweetservice.metrics.StreamTerminalOutcome;
import ro.tweebyte.tweetservice.metrics.StreamWorkload;
import ro.tweebyte.tweetservice.model.UserDto;
import ro.tweebyte.tweetservice.service.ai.HandoffSseStreamer;
import ro.tweebyte.tweetservice.service.ai.SemanticChunks;
import ro.tweebyte.tweetservice.service.ai.StreamDispatchMode;

@RestController
@RequestMapping(path = "/tweets/ai/users/{userId}/conversations/{conversationId}")
@RequiredArgsConstructor
public class AiController {

	private static final long NANO_SENTINEL = -1L;

	private static final String PROMPT_KEY = "prompt";

	private final ChatClient chatClient;

	private final AiLatencyMetrics aiMetrics;

	private final UserClient userClient;

	@Qualifier("streamExecutor")
	private final ExecutorService executorService;

	@Value("${app.ai.tool-call-after-tokens:75}")
	private int toolCallAfterTokens;

	@Value("${app.concurrency.stream.dispatch-mode:pinned}")
	private String streamDispatchMode = StreamDispatchMode.PINNED.propertyValue();

	@Value("${app.concurrency.stream.mailbox-capacity:32}")
	private int streamMailboxCapacity = HandoffSseStreamer.DEFAULT_MAILBOX_CAPACITY;

	private Scheduler mockStreamScheduler = Schedulers.parallel();

	@PostConstruct
	void validateStreamDispatchConfig() {
		StreamDispatchMode.fromProperty(this.streamDispatchMode);
		if (this.streamMailboxCapacity <= 0) {
			throw new IllegalArgumentException(
					"app.concurrency.stream.mailbox-capacity must be positive, got " + this.streamMailboxCapacity);
		}
	}

	@PostMapping(path = "/summarize", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
	public SseEmitter summarize(@RequestBody Map<String, String> body) {
		String prompt = body.getOrDefault(PROMPT_KEY, "");
		SseEmitter emitter = createEmitter();
		// Capture submit time on the request thread so the e2e timer includes
		// queue-wait inside the bounded executor — that wait IS the H1 failure
		// mode, and starting the timer inside the worker would understate it.
		long submitNanos = System.nanoTime();
		if (isHandoffMode()) {
			HandoffSseStreamer.streamChat(() -> this.chatClient.prompt().user(prompt).stream().content(), emitter,
					submitNanos, this.aiMetrics, this.executorService, this.streamMailboxCapacity);
			return emitter;
		}
		executePinned(StreamWorkload.W1, emitter, tracker -> streamToEmitter(prompt, emitter, submitNanos, tracker));
		return emitter;
	}

	@PostMapping(path = "/buffered", produces = MediaType.APPLICATION_JSON_VALUE)
	public CompletableFuture<ResponseEntity<Map<String, String>>> buffered(@RequestBody Map<String, String> body) {
		String prompt = body.getOrDefault(PROMPT_KEY, "");
		long submitNanos = System.nanoTime();
		return CompletableFuture.supplyAsync(() -> {
			StringBuilder collected = new StringBuilder();
			AtomicLong firstTokenNanos = new AtomicLong(NANO_SENTINEL);
			long end;
			String outcome = AiLatencyMetrics.OUTCOME_SUCCESS;
			try {
				this.chatClient.prompt().user(prompt).stream().content().toStream().forEach(token -> {
					if (firstTokenNanos.get() == NANO_SENTINEL) {
						firstTokenNanos.set(System.nanoTime());
					}
					collected.append(token);
				});
			}
			catch (RuntimeException re) {
				outcome = AiLatencyMetrics.OUTCOME_ERROR;
				throw new CompletionException(re);
			}
			finally {
				end = System.nanoTime();
				if (firstTokenNanos.get() != NANO_SENTINEL) {
					this.aiMetrics.recordTtft(Duration.ofNanos(firstTokenNanos.get() - submitNanos));
				}
				this.aiMetrics.recordEndToEnd(Duration.ofNanos(end - submitNanos), outcome);
			}
			double ttftMs = (firstTokenNanos.get() != NANO_SENTINEL)
					? (firstTokenNanos.get() - submitNanos) / 1_000_000.0 : -1;
			return ResponseEntity.ok()
				.header("X-Tweebyte-TTFT-Ms", String.format(Locale.ROOT, "%.3f", ttftMs))
				.header("X-Tweebyte-E2E-Ms", String.format(Locale.ROOT, "%.3f", (end - submitNanos) / 1_000_000.0))
				.body(Map.of("response", collected.toString()));
		}, this.executorService);
	}

	/**
	 * W2 workload: mid-stream blocking tool call against user-service. This is the H1
	 * measurement surface: handler thread (custom executor) blocks on
	 * UserClient.getUserSummary (HttpClient.send, blocking). Intentionally does NOT use
	 * Spring AI's ChatClient.tools() orchestration — the manual pattern isolates stack
	 * behavior from Spring AI's function-calling overhead.
	 * @param userId id of the user whose summary the tool call resolves
	 * @param body request body carrying the {@code prompt} field
	 * @return an open SSE emitter streaming the tool-augmented summary
	 */
	@PostMapping(path = "/summarize-with-tool", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
	public SseEmitter summarizeWithTool(@PathVariable UUID userId, @RequestBody Map<String, String> body) {
		String prompt = body.getOrDefault(PROMPT_KEY, "");
		SseEmitter emitter = createEmitter();
		long submitNanos = System.nanoTime();
		if (isHandoffMode()) {
			HandoffSseStreamer.streamChatWithTool(() -> this.chatClient.prompt().user(prompt).stream().content(),
					userId, this.toolCallAfterTokens, emitter, submitNanos, this.aiMetrics, this.userClient,
					this.executorService, this.streamMailboxCapacity);
			return emitter;
		}
		executePinned(StreamWorkload.W2, emitter,
				tracker -> streamWithToolToEmitter(prompt, userId, emitter, submitNanos, tracker));
		return emitter;
	}

	@GetMapping(path = "/mock-stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
	public SseEmitter mockStream(@RequestParam(defaultValue = "150") int tokens,
			@RequestParam(defaultValue = "40") long itlMs) {
		SseEmitter emitter = createEmitter();
		if (isHandoffMode()) {
			HandoffSseStreamer.streamMock(emitter, tokens, itlMs, this.executorService, this.mockStreamScheduler,
					this.aiMetrics);
			return emitter;
		}
		executePinned(StreamWorkload.W0, emitter, tracker -> streamMockPinned(tokens, itlMs, emitter, tracker));
		return emitter;
	}

	protected SseEmitter createEmitter() {
		return new SseEmitter(0L);
	}

	void setMockStreamScheduler(Scheduler scheduler) {
		this.mockStreamScheduler = scheduler;
	}

	private boolean isHandoffMode() {
		return StreamDispatchMode.fromProperty(this.streamDispatchMode) == StreamDispatchMode.HANDOFF;
	}

	private void executePinned(StreamWorkload workload, SseEmitter emitter, Consumer<StreamExecutionTracker> task) {
		StreamExecutionTracker tracker = this.aiMetrics.newStreamTracker(workload, StreamDispatchMode.PINNED);
		emitter.onTimeout(() -> tracker.markTerminal(StreamTerminalOutcome.CANCELLED));
		emitter.onCompletion(() -> tracker.markTerminal(StreamTerminalOutcome.CANCELLED));
		emitter.onError(ex -> tracker.markTerminal(StreamTerminalOutcome.FAILED));
		try {
			this.executorService.execute(() -> {
				long sliceStart = tracker.onSliceStart();
				if (sliceStart == StreamExecutionTracker.SLICE_SKIPPED) {
					return;
				}
				try {
					task.accept(tracker);
				}
				finally {
					tracker.onSliceEnd(sliceStart);
				}
			});
		}
		catch (RejectedExecutionException ex) {
			tracker.markTerminal(StreamTerminalOutcome.REJECTED);
			throw ex;
		}
	}

	private void streamMockPinned(int tokens, long itlMs, SseEmitter emitter, StreamExecutionTracker tracker) {
		try {
			// Delay BEFORE each token (including the first) so the W0 baseline
			// measures TTFT ≈ itlMs symmetrically with the reactive stack's
			// Flux.range(...).concatMap(i -> Mono.delay(itlMs)) shape. Without
			// this leading delay, async would emit the first token immediately
			// and produce a TTFT measurement bias relative to reactive on the W0
			// baseline. E2E is unchanged either way (same total residency =
			// tokens × itlMs); the alignment only affects TTFT. W0 stays a
			// scripted non-AI SSE baseline: deterministic semantic chunks, no
			// Spring AI ChatModel and no calibrated sampling.
			for (int i = 0; i < tokens; i++) {
				Thread.sleep(itlMs);
				emitter.send(SseEmitter.event().data(SemanticChunks.word(i)));
			}
			tracker.markTerminal(StreamTerminalOutcome.COMPLETED);
			emitter.complete();
		}
		catch (InterruptedException ex) {
			Thread.currentThread().interrupt();
			tracker.markTerminal(StreamTerminalOutcome.FAILED);
			emitter.completeWithError(ex);
		}
		catch (IOException | RuntimeException ex) {
			tracker.markTerminal(StreamTerminalOutcome.FAILED);
			emitter.completeWithError(ex);
		}
	}

	void streamToEmitter(String prompt, SseEmitter emitter, long submitNanos) {
		streamToEmitter(prompt, emitter, submitNanos,
				this.aiMetrics.newStreamTracker(StreamWorkload.W1, StreamDispatchMode.PINNED));
	}

	private void streamToEmitter(String prompt, SseEmitter emitter, long submitNanos, StreamExecutionTracker tracker) {
		AtomicLong lastTokenNanos = new AtomicLong(NANO_SENTINEL);
		AtomicLong firstTokenNanos = new AtomicLong(NANO_SENTINEL);
		String outcome = AiLatencyMetrics.OUTCOME_SUCCESS;
		try {
			this.chatClient.prompt().user(prompt).stream().content().toStream().forEach(token -> {
				long now = System.nanoTime();
				if (firstTokenNanos.get() == NANO_SENTINEL) {
					firstTokenNanos.set(now);
					this.aiMetrics.recordTtft(Duration.ofNanos(now - submitNanos));
				}
				else if (lastTokenNanos.get() != NANO_SENTINEL) {
					this.aiMetrics.recordItl(Duration.ofNanos(now - lastTokenNanos.get()));
				}
				lastTokenNanos.set(now);
				long serStart = System.nanoTime();
				try {
					emitter.send(SseEmitter.event().data(token));
				}
				catch (IOException ex) {
					throw new UncheckedIOException(ex);
				}
				this.aiMetrics.recordSerialize(Duration.ofNanos(System.nanoTime() - serStart));
			});
			tracker.markTerminal(StreamTerminalOutcome.COMPLETED);
			emitter.complete();
		}
		catch (Exception ex) {
			outcome = AiLatencyMetrics.OUTCOME_ERROR;
			tracker.markTerminal(StreamTerminalOutcome.FAILED);
			emitter.completeWithError(ex);
		}
		finally {
			this.aiMetrics.recordEndToEnd(Duration.ofNanos(System.nanoTime() - submitNanos), outcome);
		}
	}

	private void streamWithToolToEmitter(String prompt, UUID userId, SseEmitter emitter, long submitNanos,
			StreamExecutionTracker tracker) {
		AtomicLong firstTokenNanos = new AtomicLong(NANO_SENTINEL);
		AtomicLong lastTokenNanos = new AtomicLong(NANO_SENTINEL);
		String outcome = AiLatencyMetrics.OUTCOME_SUCCESS;
		try {
			Iterator<String> stream = this.chatClient.prompt().user(prompt).stream().content().toStream().iterator();
			int emitted = 0;
			while (stream.hasNext() && emitted < this.toolCallAfterTokens) {
				String token = stream.next();
				long now = System.nanoTime();
				if (firstTokenNanos.get() == NANO_SENTINEL) {
					firstTokenNanos.set(now);
					this.aiMetrics.recordTtft(Duration.ofNanos(now - submitNanos));
				}
				else if (lastTokenNanos.get() != NANO_SENTINEL) {
					this.aiMetrics.recordItl(Duration.ofNanos(now - lastTokenNanos.get()));
				}
				lastTokenNanos.set(now);
				long serStart = System.nanoTime();
				emitter.send(SseEmitter.event().data(token));
				this.aiMetrics.recordSerialize(Duration.ofNanos(System.nanoTime() - serStart));
				emitted++;
			}
			// Only fire the mid-stream tool call if the stream actually has a token
			// AT or AFTER the trigger position. Reactive's concatMap injects when
			// it observes the token at `position == injectAt`, so a stream of
			// exactly `toolCallAfterTokens` tokens (positions 0..injectAt-1) never
			// triggers the tool there. The `stream.hasNext()` guard keeps async on
			// the same boundary: otherwise async would emit a boundary-case tool
			// call while reactive would not.
			if (emitted >= this.toolCallAfterTokens && stream.hasNext()) {
				long toolStart = System.nanoTime();
				UserDto user = this.userClient.getUserSummary(userId).join();
				this.aiMetrics.recordToolCall(Duration.ofNanos(System.nanoTime() - toolStart));
				long serStart = System.nanoTime();
				emitter.send(SseEmitter.event().data("[tool:" + user.getUserName() + "]"));
				this.aiMetrics.recordSerialize(Duration.ofNanos(System.nanoTime() - serStart));
				// Reset the ITL anchor so the FIRST post-tool token's inter-token
				// latency doesn't smuggle (toolCall + tool-event-serialize) into
				// the tweebyte.ai.itl distribution. The tool latency is already
				// captured in tweebyte.ai.tool; ITL must measure model-only gaps.
				lastTokenNanos.set(System.nanoTime());
			}
			while (stream.hasNext()) {
				String token = stream.next();
				long now = System.nanoTime();
				if (lastTokenNanos.get() != NANO_SENTINEL) {
					this.aiMetrics.recordItl(Duration.ofNanos(now - lastTokenNanos.get()));
				}
				lastTokenNanos.set(now);
				long serStart = System.nanoTime();
				emitter.send(SseEmitter.event().data(token));
				this.aiMetrics.recordSerialize(Duration.ofNanos(System.nanoTime() - serStart));
			}
			tracker.markTerminal(StreamTerminalOutcome.COMPLETED);
			emitter.complete();
		}
		catch (IOException | RuntimeException ex) {
			outcome = AiLatencyMetrics.OUTCOME_ERROR;
			tracker.markTerminal(StreamTerminalOutcome.FAILED);
			emitter.completeWithError(ex);
		}
		finally {
			this.aiMetrics.recordEndToEnd(Duration.ofNanos(System.nanoTime() - submitNanos), outcome);
		}
	}

}
