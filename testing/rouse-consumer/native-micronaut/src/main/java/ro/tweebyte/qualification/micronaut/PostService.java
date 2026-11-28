package ro.tweebyte.qualification.micronaut;

import jakarta.inject.Singleton;
import io.micronaut.transaction.reactive.ReactorReactiveTransactionOperations;
import reactor.core.publisher.Mono;

@Singleton
public class PostService {
    private final PostRepository posts;
    private final ReactorReactiveTransactionOperations<?> transactions;

    public PostService(PostRepository posts, ReactorReactiveTransactionOperations<?> transactions) {
        this.posts = posts;
        this.transactions = transactions;
    }

    public Mono<Post> create(Post post) {
        return transactions.withTransactionMono(status -> posts.save(post));
    }

    public Mono<Void> createThenFail(Post post) {
        return transactions.withTransactionMono(status -> posts.save(post)
                .flatMap(saved -> Mono.error(new DeliberateRollback("rollback requested after insert")))
                .then());
    }

    public static final class DeliberateRollback extends RuntimeException {
        public DeliberateRollback(String message) { super(message); }
    }
}
