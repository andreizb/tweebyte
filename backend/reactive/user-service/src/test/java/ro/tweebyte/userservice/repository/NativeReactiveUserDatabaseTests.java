/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.UUID;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.boot.autoconfigure.AutoConfigurations;
import org.springframework.boot.data.r2dbc.autoconfigure.DataR2dbcAutoConfiguration;
import org.springframework.boot.r2dbc.autoconfigure.R2dbcAutoConfiguration;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.data.r2dbc.core.R2dbcEntityOperations;
import org.springframework.data.r2dbc.repository.support.R2dbcRepositoryFactory;
import org.springframework.r2dbc.connection.R2dbcTransactionManager;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.netty.resources.LoopResources;
import reactor.test.StepVerifier;

import ro.tweebyte.storage.JsonMediaIds;
import ro.tweebyte.storage.RelationalValues;
import ro.tweebyte.userservice.config.BinaryUuidConfiguration;
import ro.tweebyte.userservice.entity.UserEntity;

import static org.assertj.core.api.Assertions.assertThat;

@EnabledIfEnvironmentVariable(named = "TWEEBYTE_USER_R2DBC_URL", matches = ".+")
class NativeReactiveUserDatabaseTests {

	@Test
	void realApplicationRepositoryCommitsAndRollsBackFromNonBlockingCaller() throws ClassNotFoundException {
		var runner = new ApplicationContextRunner().withConfiguration(
				AutoConfigurations.of(R2dbcAutoConfiguration.class, DataR2dbcAutoConfiguration.class))
			.withUserConfiguration(BinaryUuidConfiguration.class)
			.withPropertyValues("spring.r2dbc.url=" + System.getenv("TWEEBYTE_USER_R2DBC_URL"),
					"spring.r2dbc.username=" + System.getenv("TWEEBYTE_USER_DB_USER"),
					"spring.r2dbc.password=" + System.getenv("TWEEBYTE_USER_DB_PASSWORD"),
					"spring.r2dbc.pool.initial-size=0", "spring.r2dbc.pool.max-size=2",
					"tweebyte.database.engine=" + System.getenv("TWEEBYTE_DATABASE_ENGINE"),
					"tweebyte.database.binary-uuid=" + System.getenv("TWEEBYTE_BINARY_UUID"));
		if ("jooq".equals(System.getenv("TWEEBYTE_USER_PROVIDER"))) {
			runner = runner.withInitializer(context -> context.getEnvironment().setActiveProfiles("jooq"))
				.withConfiguration(AutoConfigurations.of(Class.forName("ro.tweebyte.persistence.jooq.JooqR2dbcConfiguration")));
		}
		runner.run(context -> {
			assertThat(context).hasNotFailed();
			var repositories = new R2dbcRepositoryFactory(context.getBean(R2dbcEntityOperations.class));
			var repository = repositories.getRepository(UserRepository.class);
			var media = repositories.getRepository(MediaAssetRepository.class);
			// Bind the transaction to the exact factory used by this profile's repository.
			var client = context.getBean(DatabaseClient.class);
			if ("jooq".equals(System.getenv("TWEEBYTE_USER_PROVIDER"))) {
				verifyJooqValues(client);
			}
			var tx = TransactionalOperator.create(new R2dbcTransactionManager(client.getConnectionFactory()));
			var loops = LoopResources.create("native-user", 1, true);
			var caller = Schedulers.fromExecutor(loops.onClient(false).next()::execute);
			UUID id = UUID.fromString("ae108361-dc20-453d-8417-a893b868b113");
			var seed = user(id, "reactiveuser");
			try {
				StepVerifier.create(Flux.defer(() -> media.findStaleIds(LocalDateTime.of(2000, 1, 1, 0, 0))).subscribeOn(caller))
					.expectNext(new UUID(0, 0)).expectComplete().verify(Duration.ofSeconds(30));
				var create = Mono.defer(() -> {
					assertThat(Schedulers.isInNonBlockingThread()).isTrue();
					return repository.save(seed).as(tx::transactional);
				}).subscribeOn(caller);
				StepVerifier.create(create).assertNext(row -> assertThat(row.getId()).isEqualTo(id))
					.expectComplete().verify(Duration.ofSeconds(30));
				var committedEdit = Mono.defer(() -> repository.findById(id).flatMap(row -> {
					row.setBiography("committed");
					return repository.save(row);
				}).as(tx::transactional)).subscribeOn(caller);
				StepVerifier.create(committedEdit).assertNext(row -> assertThat(row.getBiography()).isEqualTo("committed"))
					.expectComplete().verify(Duration.ofSeconds(30));
				StepVerifier.create(Flux.defer(() -> repository.searchUsers("%REACTIVE%", 1, 0)).subscribeOn(caller)).assertNext(user -> {
					assertThat(user.getId()).isEqualTo(id);
					assertThat(user.getBiography()).isEqualTo("committed");
				}).expectComplete().verify(Duration.ofSeconds(30));
				StepVerifier.create(Flux.defer(() -> repository.searchUsers("%REACTIVE%", 1, 1)).subscribeOn(caller))
					.expectComplete().verify(Duration.ofSeconds(30));
				var edit = Mono.defer(() -> repository.findById(id).flatMap(row -> {
					row.setBiography("rolled back");
					return repository.save(row).then(Mono.error(new IllegalStateException("rollback probe")));
				}).as(tx::transactional)).subscribeOn(caller);
				StepVerifier.create(edit).expectErrorMessage("rollback probe").verify(Duration.ofSeconds(30));
				StepVerifier.create(Mono.defer(() -> repository.findByEmail("reactiveuser@example.invalid")).subscribeOn(caller))
					.assertNext(row -> assertThat(row.getBiography()).isEqualTo("committed")).expectComplete().verify(Duration.ofSeconds(30));
				var disposable = user(UUID.fromString("ae108361-dc20-453d-8417-a893b868b114"), "disposable");
				StepVerifier.create(Mono.defer(() -> repository.save(disposable)
					.then(repository.deleteById(disposable.getId()))).subscribeOn(caller))
					.expectComplete().verify(Duration.ofSeconds(30));
			}
			finally {
				caller.dispose();
				loops.disposeLater().block(Duration.ofSeconds(15));
			}
		});
	}

	private static void verifyJooqValues(DatabaseClient client) {
		UUID id = UUID.fromString("ae108361-dc20-453d-8417-a893b868b115");
		Object key = Boolean.parseBoolean(System.getenv("TWEEBYTE_BINARY_UUID"))
				? RelationalValues.BytesFromUuid.INSTANCE.convert(id) : id;
		var insert = client.sql("INSERT INTO jooq_value_check (id,label) VALUES (:id,:label)")
			.bind("id", key).bind("label", "returned")
			.filter(statement -> statement.returnGeneratedValues("id", "label"))
			.map((row, metadata) -> row.get("label", String.class)).all();
		// Taking only the first returned row cancels the publisher once the value arrives.
		StepVerifier.create(insert.next()).expectNext("returned").expectComplete().verify(Duration.ofSeconds(30));
		StepVerifier.create(client.sql("SELECT label FROM jooq_value_check WHERE id=:id").bind("id", key)
			.mapValue(String.class).one()).expectNext("returned").expectComplete().verify(Duration.ofSeconds(30));
		StepVerifier.create(client.sql("SELECT document FROM jooq_value_check WHERE label='json-source'")
			.map((row, metadata) -> {
				assertThat(metadata.getColumnMetadata(0).getJavaType()).isEqualTo(String.class);
				assertThat(row.get(0)).isInstanceOf(String.class).isEqualTo(row.get("document"));
				return JsonMediaIds.Reader.INSTANCE.convert(row.get("document", String.class));
			}).one()).assertNext(ids -> assertThat(ids).containsExactly(id, id))
			.expectComplete().verify(Duration.ofSeconds(30));
	}

	private static UserEntity user(UUID id, String name) {
		return UserEntity.builder().id(id).userName(name).email(name + "@example.invalid").password("synthetic")
			.isPrivate(false).biography("created").birthDate(LocalDate.of(2000, 1, 1))
			.createdAt(LocalDateTime.of(2026, 1, 1, 0, 0)).isInsertable(true).build();
	}

}
