package ro.tweebyte.tweetservice.entity;

import java.util.UUID;

import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import org.hibernate.annotations.Immutable;

/** Read-only projection of the two tweet fields used by the shared shelf repository. */
@Entity
@Immutable
@Table(name = "tweets")
public class TweetEntity {
    @Id private UUID id;
    private String content;

    public UUID getId() { return id; }
    public String getContent() { return content; }
}
