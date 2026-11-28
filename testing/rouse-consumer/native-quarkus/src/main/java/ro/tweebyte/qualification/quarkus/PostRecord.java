package ro.tweebyte.qualification.quarkus;

import java.time.Instant;

public record PostRecord(long id, String author, String body, String idempotencyKey, Instant createdAt) {
}
