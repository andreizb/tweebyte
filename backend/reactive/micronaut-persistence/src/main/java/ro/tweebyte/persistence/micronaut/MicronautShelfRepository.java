package ro.tweebyte.persistence.micronaut;

import java.util.UUID;

import io.micronaut.data.annotation.Query;
import io.micronaut.data.model.query.builder.sql.Dialect;
import io.micronaut.data.r2dbc.annotation.R2dbcRepository;
import io.micronaut.data.repository.reactive.ReactorCrudRepository;
import reactor.core.publisher.Flux;

@R2dbcRepository(dialect = Dialect.POSTGRES)
public interface MicronautShelfRepository extends ReactorCrudRepository<MicronautShelfRow, UUID> {

	@Query("SELECT id,owner_id,parent_id,title,revision FROM reading_shelf "
			+ "WHERE owner_id=:owner AND parent_id IS NULL ORDER BY id LIMIT :limit OFFSET :offset")
	Flux<MicronautShelfRow> roots(UUID owner, int limit, int offset);
}
