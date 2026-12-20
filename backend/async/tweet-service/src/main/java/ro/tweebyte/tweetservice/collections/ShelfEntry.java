/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.collections;

import java.io.Serializable;
import java.util.UUID;

import jakarta.persistence.Embeddable;
import jakarta.persistence.EmbeddedId;
import jakarta.persistence.Entity;
import jakarta.persistence.FetchType;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.MapsId;
import jakarta.persistence.Table;

import ro.tweebyte.tweetservice.entity.TweetEntity;

@Entity(name = "ReadingShelfEntry")
@Table(name = "shelf_entry")
public class ShelfEntry {

	@EmbeddedId
	Key id;

	@MapsId("shelfId")
	@ManyToOne(fetch = FetchType.LAZY)
	@JoinColumn(name = "shelf_id")
	ShelfEntity shelf;

	@MapsId("tweetId")
	@ManyToOne(fetch = FetchType.LAZY)
	@JoinColumn(name = "tweet_id")
	TweetEntity tweet;

	int slot;

	ReadingShelf.Card view() {
		return new ReadingShelf.Card(this.tweet.getId(), this.tweet.getContent());
	}

	@Embeddable
	public record Key(UUID shelfId, UUID tweetId) implements Serializable {
	}

}
