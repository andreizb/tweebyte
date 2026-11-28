package ro.tweebyte.qualification;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

import java.time.OffsetDateTime;
import java.time.ZoneOffset;

@Entity(name = "HibernateReactivePost")
@Table(name = "rouse_fixture_posts")
public class HibernateReactivePost {
    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "author", nullable = false)
    private String author;

    @Column(name = "body", nullable = false)
    String body;

    @Column(name = "idempotency_key", nullable = false, unique = true)
    private String idempotencyKey;

    @Column(name = "created_at", nullable = false)
    private OffsetDateTime createdAt;

    protected HibernateReactivePost() {
    }

    HibernateReactivePost(String author, String body, String idempotencyKey) {
        this.author = author;
        this.body = body;
        this.idempotencyKey = idempotencyKey;
        // Hibernate Reactive does not refresh database-generated defaults as part of persist/flush.
        // Assign the contract timestamp explicitly so the in-memory entity matches the inserted row.
        OffsetDateTime now = OffsetDateTime.now(ZoneOffset.UTC);
        this.createdAt = now.withNano((now.getNano() / 1_000) * 1_000);
    }

    FixtureAdapter.Post toContractPost() {
        if (id == null || createdAt == null) throw new IllegalStateException("Post row is missing its generated identifier or contract timestamp");
        return new FixtureAdapter.Post(id, author, body, idempotencyKey, createdAt.toInstant());
    }

    Long getId() {
        return id;
    }
}
