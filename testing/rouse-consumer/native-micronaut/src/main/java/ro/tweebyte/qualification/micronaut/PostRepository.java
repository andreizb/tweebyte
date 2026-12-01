package ro.tweebyte.qualification.micronaut;

import io.micronaut.data.annotation.Query;
import io.micronaut.data.model.query.builder.sql.Dialect;
import io.micronaut.data.r2dbc.annotation.R2dbcRepository;
import io.micronaut.data.repository.reactive.ReactorCrudRepository;
import reactor.core.publisher.Flux;

@R2dbcRepository(dialect = Dialect.POSTGRES)
public interface PostRepository extends ReactorCrudRepository<Post, Long> {
    @Query("SELECT * FROM consumer_post WHERE author = :author ORDER BY created_at DESC, id DESC")
    Flux<Post> findByAuthorOrdered(String author);
}
