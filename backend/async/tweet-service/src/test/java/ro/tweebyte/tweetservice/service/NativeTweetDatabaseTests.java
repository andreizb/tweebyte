/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.service;

import org.springframework.data.domain.PageRequest;
import java.time.LocalDateTime;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import jakarta.persistence.EntityManager;
import jakarta.persistence.OptimisticLockException;
import org.hibernate.SessionFactory;
import org.hibernate.StaleStateException;
import org.hibernate.cfg.Configuration;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.mapstruct.factory.Mappers;
import org.springframework.data.jpa.repository.support.JpaRepositoryFactory;
import org.springframework.http.HttpStatus;

import ro.tweebyte.tweetservice.entity.HashtagEntity;
import ro.tweebyte.tweetservice.entity.MentionEntity;
import ro.tweebyte.tweetservice.entity.TweetEntity;
import ro.tweebyte.tweetservice.exception.TweetException;
import ro.tweebyte.tweetservice.mapper.HashtagMapper;
import ro.tweebyte.tweetservice.mapper.MentionMapper;
import ro.tweebyte.tweetservice.model.TweetUpdateRequest;
import ro.tweebyte.tweetservice.repository.EntityManagerTweetAccess;
import ro.tweebyte.tweetservice.repository.HashtagRepository;
import ro.tweebyte.tweetservice.repository.HibernateTweetAccess;
import ro.tweebyte.tweetservice.repository.OrmTweetStore;
import ro.tweebyte.tweetservice.repository.TweetRepository;

import static org.assertj.core.api.Assertions.assertThat;

@EnabledIfEnvironmentVariable(named = "TWEEBYTE_TWEET_JDBC_URL", matches = ".+")
class NativeTweetDatabaseTests {

	private static final UUID OWNER = UUID.fromString("19000000-0000-4000-8000-000000000001");
	private static final UUID TWEET = UUID.fromString("19000000-0000-4000-8000-000000000002");
	private static final UUID[] MEDIA = { OWNER, TWEET, OWNER };

	@Test
	void concurrentRepositoryEditsCommitOneWinnerAndPreserveOrderedMedia() throws Exception {
		String engine = System.getenv("TWEEBYTE_DB_ENGINE");
		var config = new Configuration().addAnnotatedClass(TweetEntity.class)
			.addAnnotatedClass(HashtagEntity.class).addAnnotatedClass(MentionEntity.class)
			.setProperty("hibernate.connection.url", System.getenv("TWEEBYTE_TWEET_JDBC_URL"))
			.setProperty("hibernate.connection.username", System.getenv("TWEEBYTE_TWEET_DB_USER"))
			.setProperty("hibernate.connection.password", System.getenv("TWEEBYTE_TWEET_DB_PASSWORD"))
			.setProperty("hibernate.hbm2ddl.auto", "validate");
		if (!"postgresql".equals(engine)) {
			config.addResource("META-INF/media-" + engine + ".xml");
		}
		if (List.of("oracle", "mysql", "mariadb").contains(engine)) {
			config.setProperty("hibernate.type.preferred_uuid_jdbc_type", "BINARY");
		}
		try (var factory = config.buildSessionFactory()) {
			factory.inTransaction(session -> session.persist(TweetEntity.builder().id(TWEET).userId(OWNER)
				.content("original content").createdAt(LocalDateTime.of(2026, 1, 1, 0, 0)).mediaIds(MEDIA)
				.mentions(new HashSet<>()).hashtags(new HashSet<>()).build()));
			long revision = factory.fromTransaction(session -> session.find(TweetEntity.class, TWEET).getVersion());
			String winner;
			try (var workers = Executors.newFixedThreadPool(2)) {
				CyclicBarrier start = new CyclicBarrier(2);
				var first = workers.submit(() -> edit(factory, start, revision, "first"));
				var second = workers.submit(() -> edit(factory, start, revision, "second"));
				var committed = List.of(first.get(), second.get());
				assertThat(committed).containsExactlyInAnyOrder(true, false);
				winner = committed.get(0) ? "first" : "second";
			}
			factory.inTransaction(session -> {
				var repo = new JpaRepositoryFactory(session).getRepository(TweetRepository.class);
				var row = repo.findByIdAndUserId(TWEET, OWNER).orElseThrow();
				assertThat(row.getVersion()).isEqualTo(revision + 1);
				assertThat(row.getMediaIds()).containsExactly(MEDIA);
				assertThat(repo.findReferencedMediaIds()).containsExactlyInAnyOrder(OWNER, TWEET);
				assertThat(new OrmTweetStore(new EntityManagerTweetAccess(session)).findReferencedMediaIds())
					.containsExactlyInAnyOrder(OWNER, TWEET);
				assertThat(new OrmTweetStore(new HibernateTweetAccess(session)).findReferencedMediaIds())
					.containsExactlyInAnyOrder(OWNER, TWEET);
				assertThat(row.getContent()).isEqualTo("Edited content #" + winner + " @reader");
				assertThat(row.getHashtags()).extracting(HashtagEntity::getText).containsExactly(winner);
				assertThat(row.getMentions()).extracting(MentionEntity::getText).containsExactly("reader");
				assertThat(repo.findByHashtag(winner, PageRequest.of(0, 1))).extracting(TweetEntity::getId).containsExactly(TWEET);
				assertThat(repo.findByHashtag(winner, PageRequest.of(1, 1))).isEmpty();
				assertThat(repo.findByIdAndUserId(TWEET, UUID.randomUUID())).isEmpty();
			});
		}
	}

	private static boolean edit(SessionFactory factory, CyclicBarrier start, long revision, String label) throws Exception {
		try (EntityManager em = factory.createEntityManager()) {
			var repos = new JpaRepositoryFactory(em);
			var service = new TweetUpdateService(repos.getRepository(TweetRepository.class),
					repos.getRepository(HashtagRepository.class), Mappers.getMapper(HashtagMapper.class), Mappers.getMapper(MentionMapper.class));
			em.getTransaction().begin();
			try {
				// Read this owner's revision on two independent connections before either transaction writes.
				em.find(TweetEntity.class, TWEET);
				start.await(20, TimeUnit.SECONDS);
				service.updateTweetWithRelations(new TweetUpdateRequest(TWEET, OWNER, "Edited content #" + label + " @reader", revision),
						Map.of("reader", OWNER));
				em.getTransaction().commit();
				return true;
			}
			catch (RuntimeException ex) {
				if (em.getTransaction().isActive()) {
					em.getTransaction().rollback();
				}
				for (Throwable cause = ex; cause != null; cause = cause.getCause()) {
					if (cause instanceof OptimisticLockException || cause instanceof StaleStateException
							|| cause instanceof TweetException conflict && conflict.getStatus() == HttpStatus.CONFLICT) {
						return false;
					}
				}
				throw ex;
			}
		}
	}

}
