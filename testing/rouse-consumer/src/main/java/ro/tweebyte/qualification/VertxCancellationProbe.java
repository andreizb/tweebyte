package ro.tweebyte.qualification;

import java.util.concurrent.CompletionStage;

/** Optional opt-in proof surface for a standalone Vert.x adapter provider. */
public interface VertxCancellationProbe {
    /**
     * Starts a real pending request/DB operation, checks that the event loop continues to make
     * progress, cancels the pending operation, and reports cancellation plus cleanup observations.
     */
    CompletionStage<Result> exerciseCancellationAndLifecycle();

    record Result(boolean pendingOperationStarted,
                  boolean eventLoopProgressedWhilePending,
                  boolean cancellationObserved,
                  boolean resourcesReleasedAfterStop,
                  long cancellationLatencyMillis) {
    }
}
