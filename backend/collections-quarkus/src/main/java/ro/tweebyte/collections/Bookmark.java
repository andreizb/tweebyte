package ro.tweebyte.collections;

import java.io.Serializable;
import java.util.UUID;

import jakarta.persistence.*;

@Entity
@Table(name = "shelf_entry")
public class Bookmark {
    @Embeddable
    public record Key(UUID shelfId, UUID tweetId) implements Serializable {}
    @EmbeddedId Key id;
    @MapsId("shelfId")
    @ManyToOne(fetch = FetchType.LAZY)
    @JoinColumn(name = "shelf_id") Shelf shelf;
    @MapsId("tweetId")
    @ManyToOne(fetch = FetchType.LAZY)
    @JoinColumn(name = "tweet_id") SavedTweet tweet;
    int slot;
}
