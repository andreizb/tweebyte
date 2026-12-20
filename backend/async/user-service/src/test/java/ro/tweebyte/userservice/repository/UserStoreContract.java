/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.FutureTask;
import java.util.zip.CRC32;

import jakarta.persistence.EntityManager;
import org.hibernate.cfg.Configuration;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.jpa.repository.support.JpaRepositoryFactory;

import ro.tweebyte.userservice.entity.MediaAssetEntity;
import ro.tweebyte.userservice.entity.UserEntity;
import ro.tweebyte.userservice.util.MediaConstants;

import static org.assertj.core.api.Assertions.assertThat;

final class UserStoreContract {

	private UserStoreContract() {
	}

	static void verify(Configuration config) throws Exception {
		try (var factory = config.buildSessionFactory()) {
			for (String caller : List.of("platform", "virtual")) {
				for (String api : List.of("spring-jpa", "entity-manager", "hibernate-session")) {
					String name = "qualification-" + api + "-" + caller;
					Thread.Builder thread = caller.equals("virtual") ? Thread.ofVirtual() : Thread.ofPlatform();
					FutureTask<Void> check = new FutureTask<>(() -> {
						try (EntityManager em = factory.createEntityManager()) {
							switch (api) {
								case "spring-jpa" -> {
									var repositories = new JpaRepositoryFactory(em);
									exercise(em, repositories.getRepository(UserRepository.class));
									exerciseMedia(em, repositories.getRepository(MediaAssetRepository.class), name);
								}
								case "entity-manager" -> {
									exercise(em, new EntityManagerUserStore(em));
									exerciseMedia(em, new EntityManagerMediaAssetStore(em), name);
								}
								case "hibernate-session" -> {
									exercise(em, new HibernateUserStore(em));
									exerciseMedia(em, new HibernateMediaAssetStore(em), name);
								}
								default -> throw new IllegalArgumentException(api);
							}
						}
						return null;
					});
					thread.name(name).start(check);
					check.get();
				}
			}
		}
	}

	private static void exerciseMedia(EntityManager em, MediaAssetStore store, String label) {
		LocalDateTime cutoff = LocalDateTime.of(2026, 1, 2, 0, 0);
		var original = asset(label + "-original", cutoff.minusDays(1), null);
		var preview = asset(label + "-preview", cutoff, original.getId());
		var orphan = asset(label + "-orphan", cutoff.minusDays(1), null);
		em.getTransaction().begin();
		assertThat(store.findByChecksum(original.getChecksum())).isEmpty();
		assertThat(store.existsById(original.getId())).isFalse();
		store.save(original);
		em.flush();
		store.save(preview);
		store.save(orphan);
		em.getTransaction().commit();
		em.clear();
		em.getTransaction().begin();
		assertThat(store.existsById(preview.getId())).isTrue();
		assertThat(store.findByChecksum(original.getChecksum()).orElseThrow().getData()).isEqualTo(original.getData());
		assertThat(store.findStaleIds(cutoff)).contains(original.getId(), orphan.getId()).doesNotContain(preview.getId());
		assertThat(store.findReferencedSourceMediaIds()).contains(original.getId()).doesNotContain(preview.getId());
		var loaded = store.findById(preview.getId()).orElseThrow();
		assertThat(loaded.getSourceMediaId()).isEqualTo(original.getId());
		loaded.setContentType("application/rolled-back");
		store.save(loaded);
		em.flush();
		store.deleteAllByIdInBatch(List.of(orphan.getId(), preview.getId()));
		em.clear();
		assertThat(store.findById(preview.getId())).isEmpty();
		em.getTransaction().rollback();
		em.clear();
		em.getTransaction().begin();
		assertThat(store.findById(preview.getId()).orElseThrow().getContentType()).isEqualTo("application/octet-stream");
		assertThat(store.existsById(orphan.getId())).isTrue();
		store.deleteAllByIdInBatch(List.of());
		store.deleteAllByIdInBatch(List.of(orphan.getId()));
		em.getTransaction().commit();
		em.clear();
		assertThat(store.findById(orphan.getId())).isEmpty();
	}

	private static MediaAssetEntity asset(String label, LocalDateTime createdAt, UUID source) {
		byte[] data = label.getBytes(StandardCharsets.UTF_8);
		CRC32 checksum = new CRC32();
		checksum.update(data);
		return MediaAssetEntity.builder().id(UUID.nameUUIDFromBytes(data)).checksum(checksum.getValue()).data(data)
			.sizeBytes((long) data.length).contentType("application/octet-stream").createdAt(createdAt)
			.sourceMediaId(source).isInsertable(true).build();
	}

	private static void exercise(EntityManager em, UserStore store) {
		UUID id = UUID.randomUUID();
		String name = "native" + id.toString().replace("-", "").substring(0, 12);
		String email = name + "@example.invalid";
		var user = UserEntity.builder().id(id).userName(name).email(email).biography("before")
			.password("!fixture-no-login").isPrivate(false).birthDate(LocalDate.of(2000, 1, 1))
			.createdAt(LocalDateTime.of(2026, 1, 1, 0, 0)).profilePictureId(MediaConstants.DEFAULT_AVATAR_ID)
			.isInsertable(true).build();
		em.getTransaction().begin();
		store.save(user);
		em.getTransaction().commit();
		em.clear();
		em.getTransaction().begin();
		assertThat(store.findById(id)).isPresent();
		assertThat(store.findAllById(List.of(id))).extracting(UserEntity::getId).containsExactly(id);
		assertThat(store.findAllById(List.of())).isEmpty();
		assertThat(store.existsByEmail(email)).isTrue();
		assertThat(store.existsByUserName(name)).isTrue();
		assertThat(store.existsByEmailAndIdNot(email, id)).isFalse();
		assertThat(store.existsByUserNameAndIdNot(name, UUID.randomUUID())).isTrue();
		assertThat(store.findByEmail(email)).isPresent();
		assertThat(store.findByUserName(name)).isPresent();
		assertThat(store.searchUsers(name.toUpperCase(java.util.Locale.ROOT), PageRequest.of(0, 1))).extracting(UserEntity::getId).containsExactly(id);
		assertThat(store.searchUsers(name, PageRequest.of(1, 1))).isEmpty();
		assertThat(store.findReferencedProfilePictureIds()).containsExactly(MediaConstants.DEFAULT_AVATAR_ID);
		var current = store.findById(id).orElseThrow();
		current.setBiography("rolled back");
		store.save(current);
		em.getTransaction().rollback();
		em.clear();
		em.getTransaction().begin();
		assertThat(store.findById(id).orElseThrow().getBiography()).isEqualTo("before");
		store.deleteById(id);
		em.getTransaction().commit();
		em.clear();
		assertThat(store.findById(id)).isEmpty();
	}

}
