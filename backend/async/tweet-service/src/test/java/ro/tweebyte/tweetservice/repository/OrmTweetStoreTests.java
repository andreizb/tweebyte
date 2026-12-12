/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.time.LocalDateTime;
import java.util.HashSet;
import java.util.List;
import java.util.UUID;

import jakarta.persistence.EntityManager;
import org.hibernate.cfg.Configuration;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Sort;
import org.springframework.web.server.ResponseStatusException;

import ro.tweebyte.tweetservice.collections.ReadingShelf;
import ro.tweebyte.tweetservice.collections.ShelfEntity;
import ro.tweebyte.tweetservice.collections.ShelfEntry;
import ro.tweebyte.tweetservice.collections.ShelfStore;
import ro.tweebyte.tweetservice.entity.HashtagEntity;
import ro.tweebyte.tweetservice.entity.MentionEntity;
import ro.tweebyte.tweetservice.entity.TweetEntity;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class OrmTweetStoreTests {

	private static final UUID OWNER = new UUID(0, 1);
	private static final UUID READER = new UUID(0, 2);
	private static final UUID FIRST = new UUID(1, 1);
	private static final UUID SECOND = new UUID(1, 2);

	@ParameterizedTest
	@ValueSource(booleans = { false, true })
	void orderedRelationsRevisionAndBookmarkRollback(boolean hibernate) {
		var config = new Configuration().addAnnotatedClass(TweetEntity.class).addAnnotatedClass(HashtagEntity.class)
			.addAnnotatedClass(MentionEntity.class).addAnnotatedClass(ShelfEntity.class).addAnnotatedClass(ShelfEntry.class)
			.setProperty("hibernate.connection.url", "jdbc:h2:mem:tweet" + hibernate)
			.setProperty("hibernate.hbm2ddl.auto", "create-drop");
		try (var factory = config.buildSessionFactory(); EntityManager em = factory.createEntityManager()) {
			EntityManagerTweetAccess db = hibernate ? new HibernateTweetAccess(em) : new EntityManagerTweetAccess(em);
			var tweets = new OrmTweetStore(db);
			var relations = new OrmTweetRelations(db);
			var shelves = new ShelfStore(db);
			em.getTransaction().begin();
			em.createNativeQuery("create view tweet_media_references as select cast(id as varchar(36)) as media_id from tweets").executeUpdate();
			addTweets(tweets, relations);
			em.getTransaction().commit();
			em.clear();

			em.getTransaction().begin();
			assertThat(tweets.findReferencedMediaIds()).containsExactlyInAnyOrder(FIRST, SECOND);
			checkRelationsAndClaimRevision(em, tweets, relations, db);
			em.getTransaction().commit();
			em.clear();

			em.getTransaction().begin();
			TweetEntity revised = tweets.findById(FIRST).orElseThrow();
			assertThat(revised.getVersion()).isEqualTo(1);
			revised.setContent("updated");
			tweets.save(revised);
			var root = shelves.create(OWNER, new ReadingShelf.NewShelf(" root ", null));
			var child = shelves.create(OWNER, new ReadingShelf.NewShelf("child", root.id()));
			assertThat(shelves.append(OWNER, root.id(), new ReadingShelf.Bookmarks(List.of(SECOND, FIRST))).revision()).isOne();
			em.getTransaction().commit();
			em.clear();

			em.getTransaction().begin();
			checkShelfGraph(shelves, root, child);
			em.getTransaction().rollback();
			em.clear();

			em.getTransaction().begin();
			assertThat(shelves.rename(OWNER, root.id(), new ReadingShelf.Rename("renamed", 1L)).revision()).isEqualTo(2);
			tweets.delete(tweet(new UUID(9, 9)));
			assertThat(shelves.one(root.id()).title()).isEqualTo("renamed");
			em.getTransaction().rollback();
			em.clear();
			assertThat(shelves.one(root.id()).title()).isEqualTo("root");

			em.getTransaction().begin();
			var temporary = tweets.save(tweet(new UUID(1, 3)));
			em.flush();
			tweets.delete(temporary);
			em.getTransaction().commit();
			assertThat(tweets.findById(temporary.getId())).isEmpty();
		}
	}

	private static void addTweets(TweetStore tweets, HashtagStore relations) {
		HashtagEntity tag = relations.save(HashtagEntity.builder().text("topic").build());
		TweetEntity first = tweet(FIRST);
		TweetEntity second = tweet(SECOND);
		first.getHashtags().add(tag);
		second.getHashtags().add(relations.save(HashtagEntity.builder().text("another").build()));
		first.getMentions().add(MentionEntity.builder().tweetEntity(first).userId(READER).text("reader").build());
		tweets.save(first);
		tweets.save(second);
	}

	private static void checkRelationsAndClaimRevision(EntityManager em, OrmTweetStore tweets, OrmTweetRelations relations, EntityManagerTweetAccess db) {
		assertThat(tweets.findById(FIRST)).isPresent();
		assertThat(tweets.findByIdAndUserId(FIRST, READER)).isEmpty();
		var found = tweets.findByIdAndUserId(FIRST, OWNER).orElseThrow();
		var page = PageRequest.of(0, 1, Sort.by(Sort.Direction.DESC, "createdAt", "id"));
		assertThat(tweets.findByUserId(OWNER, page)).extracting(TweetEntity::getId).containsExactly(SECOND);
		assertThat(tweets.findByUserIdIn(List.of(OWNER), page.next())).extracting(TweetEntity::getId).containsExactly(FIRST);
		assertThat(tweets.findByUserIdIn(List.of(), Pageable.unpaged())).isEmpty();
		assertThat(tweets.findByUserId(OWNER, Pageable.unpaged())).hasSize(2);
		assertThat(tweets.findByUserIdOrderByCreatedAtDescIdDesc(OWNER)).extracting(TweetEntity::getId).containsExactly(SECOND, FIRST);
		assertThat(tweets.findByHashtag("topic", PageRequest.of(0, 1))).containsExactly(found);
		assertThat(relations.findByText("missing")).isEmpty();
		HashtagEntity reloaded = relations.findByText("topic").orElseThrow();
		assertThat(relations.findByTextIn(List.of("topic"))).containsExactly(reloaded);
		assertThat(relations.findHashtagsByTweetId(FIRST)).containsExactly(reloaded);
		assertThat(relations.findHashtagsByTweetIdIn(List.of(FIRST)).getFirst().text()).isEqualTo("topic");
		assertThat(relations.findPopularHashtags().getFirst().getCount()).isOne();
		assertThat(relations.findMentionsByTweetId(FIRST)).extracting(MentionEntity::getUserId).containsExactly(READER);
		assertThat(relations.findMentionsByTweetIdIn(List.of(FIRST)).getFirst().userId()).isEqualTo(READER);
		assertThat(relations.findRelationRowsByTweetIdIn(List.of(FIRST))).extracting(row -> row[1]).containsExactly("H", "M");
		// Global ordering must interleave the two branches of the union by tweet.
		assertThat(relations.findRelationRowsByTweetIdIn(List.of(SECOND, FIRST)))
			.extracting(row -> row[0] + ":" + row[1])
			.containsExactly(FIRST + ":H", FIRST + ":M", SECOND + ":H");
		relations.save(reloaded);
		db.detach(found);
		assertThat(em.contains(found)).isFalse();
		TweetEntity locked = tweets.findLockedByIdAndUserId(FIRST, OWNER).orElseThrow();
		tweets.claimRevision(locked, locked.getVersion());
	}

	private static void checkShelfGraph(ShelfStore shelves, ReadingShelf.Shelf root, ReadingShelf.Shelf child) {
		assertThat(shelves.one(child.id()).parentId()).isEqualTo(root.id());
		assertThat(shelves.page(OWNER, 0, 10)).extracting(ReadingShelf.Shelf::id).containsExactly(root.id());
		assertThat(shelves.catalog(READER, 0, 10)).isEmpty();
		assertThat(shelves.catalog(OWNER, 0, 10).getFirst().cards()).extracting(ReadingShelf.Card::id).containsExactly(SECOND, FIRST);
		assertThat(shelves.tree(root.id(), 2, 4)).extracting(detail -> detail.shelf().id()).containsExactly(root.id(), child.id());
		assertThatThrownBy(() -> shelves.append(OWNER, root.id(), new ReadingShelf.Bookmarks(List.of(FIRST))))
			.isInstanceOf(ResponseStatusException.class);
		assertThatThrownBy(() -> shelves.rename(READER, root.id(), new ReadingShelf.Rename("other", 1L)))
			.isInstanceOf(ResponseStatusException.class);
	}

	private static TweetEntity tweet(UUID id) {
		return TweetEntity.builder().id(id).userId(OWNER).createdAt(LocalDateTime.of(2026, 1, 1, 0, 0))
			.content("original").hashtags(new HashSet<>()).mentions(new HashSet<>()).build();
	}

}
