package ro.tweebyte.qualification;

import java.time.LocalDateTime;
import java.util.UUID;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import jakarta.persistence.Version;

@Entity
@Table(name = "tweets")
public class FixtureTweet {
    @Id
    UUID id;

    @Column(name = "user_id", nullable = false)
    UUID userId;

    @Column(nullable = false, length = 255)
    String content;

    @Column(name = "created_at", nullable = false)
    LocalDateTime createdAt;

    @Version
    Long version;

    protected FixtureTweet() {
    }

    FixtureTweet(UUID userId, String content, int day) {
        this.id = UUID.randomUUID();
        this.userId = userId;
        this.content = content;
        this.createdAt = LocalDateTime.of(2026, 1, day, 12, 0);
    }
}
