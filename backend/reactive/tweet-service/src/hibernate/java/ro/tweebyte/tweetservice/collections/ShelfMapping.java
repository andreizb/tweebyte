package ro.tweebyte.tweetservice.collections;

import java.io.Serializable;
import java.util.List;
import java.util.UUID;

import jakarta.persistence.*;
import org.hibernate.boot.ResourceStreamLocator;
import org.hibernate.boot.spi.AdditionalMappingContributions;
import org.hibernate.boot.spi.AdditionalMappingContributor;
import org.hibernate.boot.spi.InFlightMetadataCollector;
import org.hibernate.boot.spi.MetadataBuildingContext;

/** Only the tweet-service bundle contributes its three mapped types to the native provider. */
public final class ShelfMapping implements AdditionalMappingContributor {
	@Override
	public void contribute(AdditionalMappingContributions contributions, InFlightMetadataCollector metadata,
			ResourceStreamLocator resources, MetadataBuildingContext context) {
		contributions.contributeEntity(Shelf.class);
		contributions.contributeEntity(Bookmark.class);
		contributions.contributeEntity(SavedTweet.class);
	}

	@Entity(name = "Shelf")
	@Table(name = "reading_shelf")
	public static class Shelf {
		@Id UUID id;
		@Column(name = "owner_id") UUID ownerId;
		@Column(name = "parent_id") UUID parentId;
		String title;
		@Version long revision;
		@OneToMany(mappedBy = "shelf") @OrderBy("slot") List<Bookmark> bookmarks;

		ReadingShelf.Shelf view() {
			return new ReadingShelf.Shelf(this.id, this.ownerId, this.parentId, this.title, this.revision);
		}
	}

	@Embeddable
	public record BookmarkKey(UUID shelfId, UUID tweetId) implements Serializable {}

	@Entity(name = "Bookmark")
	@Table(name = "shelf_entry")
	public static class Bookmark {
		@EmbeddedId BookmarkKey id;
		@MapsId("shelfId") @ManyToOne(fetch = FetchType.LAZY) @JoinColumn(name = "shelf_id") Shelf shelf;
		@MapsId("tweetId") @ManyToOne(fetch = FetchType.LAZY) @JoinColumn(name = "tweet_id") SavedTweet tweet;
		int slot;
	}

	@Entity(name = "SavedTweet")
	@Table(name = "tweets")
	public static class SavedTweet {
		@Id UUID id;
		String content;

		ReadingShelf.Card view() { return new ReadingShelf.Card(this.id, this.content); }
	}
}
