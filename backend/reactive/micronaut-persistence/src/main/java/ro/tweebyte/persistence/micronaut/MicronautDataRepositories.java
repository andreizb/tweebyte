/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicLong;

import io.micronaut.context.ApplicationContext;
import reactor.core.publisher.Mono;

import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;

/** Access to generated repository implementations for qualified repository paths. */
public final class MicronautDataRepositories {

	private static final Map<String, List<String>> COLUMNS = Map.of(
			"users", List.of("id", "user_name", "email", "biography", "password", "birth_date", "created_at",
					"is_private", "profile_picture_id"),
			"tweets", List.of("id", "user_id", "version", "content", "created_at", "media_ids"),
			"likes", List.of("id", "user_id", "likeable_id", "likeable_type", "created_at"));

	private final ApplicationContext context;
	private final AtomicLong dispatchedReads = new AtomicLong();

	MicronautDataRepositories(ApplicationContext context) {
		this.context = context;
	}

	public MicronautUserRepository users() {
		return this.context.getBean(MicronautUserRepository.class);
	}

	public MicronautTweetRepository tweets() {
		return this.context.getBean(MicronautTweetRepository.class);
	}

	public MicronautShelfRepository shelves() {
		return this.context.getBean(MicronautShelfRepository.class);
	}

	public MicronautLikeRepository likes() {
		return this.context.getBean(MicronautLikeRepository.class);
	}

	/** Number of statements actually dispatched through generated Data repositories. */
	public long dispatchedReads() {
		return this.dispatchedReads.get();
	}

	/**
	 * Dispatch a narrowly recognized Spring Data-style primary-key lookup through
	 * Micronaut's compile-time repository query. Empty means that SQL must use the
	 * provider session fallback. This optimization is never used inside a transaction.
	 */
	Mono<Optional<QueryResult>> executeKnownPrimaryKeyRead(String sql, List<Parameter> parameters) {
		String table = generatedPrimaryKeyTable(sql);
		if (table == null || parameters.size() != 1 || !(parameters.getFirst().value() instanceof UUID id)) {
			return Mono.empty();
		}
		List<String> selectedColumns = COLUMNS.get(table);
		return (switch (table) {
			case "users" -> this.users().findById(id)
				.map(row -> optionalResult(selectedColumns, userValues(row)))
				.defaultIfEmpty(optionalResult(selectedColumns, null));
			case "tweets" -> this.tweets().findById(id)
				.map(row -> optionalResult(selectedColumns, tweetValues(row)))
				.defaultIfEmpty(optionalResult(selectedColumns, null));
			case "likes" -> this.likes().findById(id)
				.map(row -> optionalResult(selectedColumns, likeValues(row)))
				.defaultIfEmpty(optionalResult(selectedColumns, null));
			default -> Mono.<Optional<QueryResult>>empty();
		}).doOnNext(ignored -> this.dispatchedReads.incrementAndGet());
	}

	/**
	 * Match Spring Data's generated entity lookup. Other projections, filters, and
	 * query spellings use the ordinary SQL path on the same Micronaut pool.
	 */
	static String generatedPrimaryKeyTable(String sql) {
		return switch (sql.strip()) {
			case "SELECT \"users\".* FROM \"users\" WHERE \"users\".\"id\" = $1 LIMIT 2" -> "users";
			case "SELECT \"tweets\".* FROM \"tweets\" WHERE \"tweets\".\"id\" = $1 LIMIT 2" -> "tweets";
			case "SELECT \"likes\".* FROM \"likes\" WHERE \"likes\".\"id\" = $1 LIMIT 2" -> "likes";
			default -> null;
		};
	}

	private static Optional<QueryResult> optionalResult(List<String> columns, List<Object> values) {
		return Optional.of(new QueryResult(columns,
				values == null ? List.of() : List.of(Collections.unmodifiableList(values)), 0));
	}

	private static List<Object> userValues(MicronautUserRow row) {
		return java.util.Arrays.asList(row.id(), row.userName(), row.email(), row.biography(), row.password(),
				row.birthDate(), row.createdAt(), row.isPrivate(), row.profilePictureId());
	}

	private static List<Object> tweetValues(MicronautTweetRow row) {
		return java.util.Arrays.asList(row.id(), row.userId(), row.version(), row.content(), row.createdAt(), row.mediaIds());
	}

	private static List<Object> likeValues(MicronautLikeRow row) {
		return java.util.Arrays.asList(row.id(), row.userId(), row.likeableId(), row.likeableType(), row.createdAt());
	}
}
