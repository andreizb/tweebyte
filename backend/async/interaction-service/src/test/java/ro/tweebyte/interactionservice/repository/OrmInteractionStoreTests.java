/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import java.time.LocalDateTime;
import java.util.List;
import java.util.UUID;

import jakarta.persistence.EntityManager;
import org.hibernate.cfg.Configuration;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;

import ro.tweebyte.interactionservice.entity.FollowEntity;
import ro.tweebyte.interactionservice.entity.InteractionEntity;
import ro.tweebyte.interactionservice.entity.LikeEntity;
import ro.tweebyte.interactionservice.entity.ReplyEntity;
import ro.tweebyte.interactionservice.entity.RetweetEntity;
import ro.tweebyte.interactionservice.model.ReplyDto;

import static org.assertj.core.api.Assertions.assertThat;

class OrmInteractionStoreTests {

	private static final UUID OWNER = new UUID(0, 1);
	private static final UUID READER = new UUID(0, 2);
	private static final UUID TWEET = new UUID(1, 1);
	private static final UUID REPLY = new UUID(2, 1);
	private static final UUID QUOTE = new UUID(3, 1);
	private static final UUID EDGE = new UUID(4, 1);
	private static final LocalDateTime STAMP = LocalDateTime.of(2026, 1, 1, 12, 0);

	@ParameterizedTest
	@ValueSource(booleans = { false, true })
	void commitsRanksRollsBackAndRemovesOrphans(boolean hibernate) {
		var config = new Configuration().addAnnotatedClass(InteractionEntity.class).addAnnotatedClass(FollowEntity.class)
			.addAnnotatedClass(LikeEntity.class).addAnnotatedClass(ReplyEntity.class).addAnnotatedClass(RetweetEntity.class)
			.setProperty("hibernate.connection.url", "jdbc:h2:mem:interactions" + hibernate)
			.setProperty("hibernate.hbm2ddl.auto", "create-drop");
		try (var factory = config.buildSessionFactory(); EntityManager em = factory.createEntityManager()) {
			EntityManagerInteractionAccess db = hibernate ? new HibernateInteractionAccess(em) : new EntityManagerInteractionAccess(em);
			var follows = new OrmFollowStore(db);
			var likes = new OrmLikeStore(db);
			var replies = new OrmReplyStore(db);
			var quotes = new OrmRetweetStore(db);
			em.getTransaction().begin();
			em.createNativeQuery("create view reply_media_references as select cast(id as varchar(36)) as media_id from replies").executeUpdate();
			em.createNativeQuery("create view retweet_media_references as select cast(id as varchar(36)) as media_id from retweets").executeUpdate();
			addFixture(follows, likes, replies, quotes);
			em.getTransaction().commit();
			em.clear();
			em.getTransaction().begin();
			assertThat(replies.findReferencedMediaIds()).contains(REPLY);
			assertThat(quotes.findReferencedMediaIds()).containsExactly(QUOTE);
			verifyFollows(follows);
			verifyInteractions(likes, replies, quotes);
			follows.deleteByFollowerIdAndFollowedId(OWNER, READER);
			likes.deleteByUserIdAndLikeableIdAndLikeableType(READER, TWEET, LikeEntity.LikeableType.TWEET);
			replies.deleteById(REPLY);
			quotes.deleteById(QUOTE);
			em.flush();
			assertThat(follows.findById(EDGE)).isEmpty();
			assertThat(replies.existsById(REPLY)).isFalse();
			em.getTransaction().rollback();
			em.clear();

			em.getTransaction().begin();
			assertThat(follows.findById(EDGE)).isPresent();
			assertThat(replies.existsById(REPLY)).isTrue();
			assertThat(quotes.findById(QUOTE)).isPresent();
			assertThat(likes.countByLikeableIdAndLikeableType(TWEET, LikeEntity.LikeableType.TWEET)).isOne();
			follows.deleteAll(follows.findByStatus(FollowEntity.Status.ACCEPTED, PageRequest.of(0, 10)));
			likes.deleteAll(likes.findAll());
			replies.deleteAll(replies.findAll());
			quotes.deleteAll(quotes.findAll());
			replies.deleteById(new UUID(2, 99));
			em.getTransaction().commit();
			em.clear();
			assertThat(follows.findById(EDGE)).isEmpty();
			assertThat(likes.findAll()).isEmpty();
			assertThat(replies.findById(REPLY)).isEmpty();
			assertThat(quotes.findById(QUOTE)).isEmpty();
		}
	}

	private static void addFixture(FollowStore follows, LikeStore likes, ReplyStore replies, RetweetStore quotes) {
		var edge = FollowEntity.builder().followerId(OWNER).followedId(READER).status(FollowEntity.Status.PENDING).isInsertable(true).build();
		follows.save(identify(edge, EDGE));
		edge.setInsertable(false);
		edge.setStatus(FollowEntity.Status.ACCEPTED);
		follows.save(edge);
		replies.save(identify(ReplyEntity.builder().tweetId(TWEET).userId(READER).content("first").build(), REPLY));
		replies.save(identify(ReplyEntity.builder().tweetId(TWEET).userId(OWNER).content("second").build(), new UUID(2, 2)));
		quotes.save(identify(RetweetEntity.builder().originalTweetId(TWEET).retweeterId(OWNER).content("quote").build(), QUOTE));
		likes.save(identify(LikeEntity.builder().userId(READER).likeableId(TWEET).likeableType(LikeEntity.LikeableType.TWEET).build(), new UUID(5, 1)));
		likes.save(identify(LikeEntity.builder().userId(OWNER).likeableId(REPLY).likeableType(LikeEntity.LikeableType.REPLY).build(), new UUID(5, 2)));
	}

	private static void verifyFollows(FollowStore follows) {
		var accepted = FollowEntity.Status.ACCEPTED;
		assertThat(follows.findAllFollowedIds()).containsExactly(READER);
		assertThat(follows.findByFollowerIdAndStatus(OWNER, accepted)).extracting(FollowEntity::getId).containsExactly(EDGE);
		assertThat(follows.findByFollowerIdInAndStatus(List.of(READER, OWNER), accepted)).hasSize(1);
		assertThat(follows.findByFollowedIdAndStatusOrderByCreatedAtDesc(READER, accepted)).hasSize(1);
		assertThat(follows.countByFollowedIdAndStatus(READER, accepted)).isOne();
		assertThat(follows.countByFollowerIdAndStatus(READER, accepted)).isZero();
		assertThat(follows.findByStatus(accepted, Pageable.unpaged()).getContent()).hasSize(1);
		assertThat(follows.findByStatus(accepted, PageRequest.of(0, 1)).getTotalElements()).isOne();
		assertThat(follows.findByFollowerIdAndFollowedId(READER, OWNER)).isEmpty();
		var pair = follows.countFollowersAndFollowing(READER, accepted.name());
		assertThat(pair.getFollowers()).isOne();
		assertThat(pair.getFollowing()).isZero();
	}

	private static void verifyInteractions(LikeStore likes, ReplyStore replies, RetweetStore quotes) {
		var kind = LikeEntity.LikeableType.TWEET;
		List<UUID> tweets = List.of(TWEET);
		assertThat(likes.findByUserIdAndLikeableType(READER, kind, 2, 0)).hasSize(1);
		assertThat(likes.findByLikeableIdAndLikeableType(TWEET, kind, 2, 1)).isEmpty();
		assertThat(likes.countByLikeableIdInAndLikeableType(tweets, kind).getFirst().total()).isOne();
		assertThat(replies.findByTweetIdOrderByCreatedAtDescIdDesc(TWEET, 1, 1)).extracting(ReplyEntity::getId).containsExactly(REPLY);
		assertThat(replies.countByTweetIdIn(tweets).getFirst().total()).isEqualTo(2);
		var ranked = replies.findTopReplyByLikesForTweetId(TWEET, PageRequest.of(0, 1));
		assertThat(ranked.getContent()).extracting(ReplyDto::getId).containsExactly(REPLY);
		assertThat(ranked.getTotalElements()).isEqualTo(2);
		assertThat(replies.findTopReplyByLikesForTweetId(TWEET, Pageable.unpaged())).hasSize(2);
		assertThat(replies.findRepliesByLikesForTweetIds(tweets).getFirst().id()).isEqualTo(REPLY);
		var counts = replies.findInteractionsForTweets(tweets).getFirst();
		assertThat(counts.getTweetId()).isEqualTo(TWEET);
		assertThat(counts.getReplyCount()).isEqualTo(2);
		assertThat(counts.getLikeCount()).isOne();
		assertThat(counts.getRetweetCount()).isOne();
		assertThat(counts.getTopReplyId()).isEqualTo(REPLY);
		assertThat(counts.getTopReplyUserId()).isEqualTo(READER);
		assertThat(counts.getTopReplyContent()).isEqualTo("first");
		assertThat(counts.getTopReplyCreatedAt()).isEqualTo(STAMP);
		assertThat(counts.getTopReplyLikeCount()).isOne();
		assertThat(quotes.findByRetweeterId(OWNER, 2, 0)).extracting(RetweetEntity::getId).containsExactly(QUOTE);
		assertThat(quotes.findByOriginalTweetId(TWEET, 1, 0)).hasSize(1);
		assertThat(quotes.countByOriginalTweetId(TWEET)).isOne();
		assertThat(quotes.countByOriginalTweetIdIn(tweets).getFirst().total()).isOne();
	}

	private static <T extends InteractionEntity> T identify(T entity, UUID id) {
		entity.setId(id);
		entity.setCreatedAt(STAMP);
		return entity;
	}

}
