package ro.tweebyte.qualification.quarkus;

import io.quarkus.runtime.annotations.RegisterForReflection;

import java.time.Instant;

@RegisterForReflection
public record PostRecord(long id, String author, String body, String idempotencyKey, Instant createdAt) {
}
