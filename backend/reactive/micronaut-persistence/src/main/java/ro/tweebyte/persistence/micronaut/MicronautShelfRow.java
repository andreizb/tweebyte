package ro.tweebyte.persistence.micronaut;

import java.util.UUID;

import io.micronaut.core.annotation.Nullable;
import io.micronaut.data.annotation.Id;
import io.micronaut.data.annotation.MappedEntity;
import io.micronaut.data.annotation.MappedProperty;

@MappedEntity("reading_shelf")
public record MicronautShelfRow(@Id UUID id, @MappedProperty("owner_id") UUID ownerId,
		@MappedProperty("parent_id") @Nullable UUID parentId, String title, long revision) {
}
