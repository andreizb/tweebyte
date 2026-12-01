package ro.tweebyte.collections;

import java.util.UUID;

import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

@Entity
@Table(name = "tweets")
public class SavedTweet {
    @Id UUID id;
    String content;

    CollectionsApi.Card card() {
        return new CollectionsApi.Card(id, content);
    }
}
