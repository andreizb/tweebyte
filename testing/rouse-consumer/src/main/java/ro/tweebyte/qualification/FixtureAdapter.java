package ro.tweebyte.qualification;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CompletionStage;
import java.util.function.Function;

/** Public consumer-facing contract implemented by a real adapter provider. */
public interface FixtureAdapter extends AutoCloseable {
    String adapterId();

    /** Capabilities must describe mechanisms actually used by this provider. */
    Set<String> capabilities();

    CompletionStage<Void> bootstrap();

    CompletionStage<Void> reset();

    CompletionStage<Post> create(String author, String body, String idempotencyKey);

    CompletionStage<Optional<Post>> findById(long id);

    CompletionStage<List<Post>> findByAuthor(String author, int limit);

    CompletionStage<Post> updateBody(long id, String body);

    CompletionStage<Boolean> delete(long id);

    <T> CompletionStage<T> inTransaction(Function<Transaction, CompletionStage<T>> work);

    @Override
    void close();

    interface Transaction {
        CompletionStage<Post> create(String author, String body, String idempotencyKey);

        CompletionStage<Optional<Post>> findById(long id);
    }

    record Post(long id, String author, String body, String idempotencyKey, Instant createdAt) {
    }
}
