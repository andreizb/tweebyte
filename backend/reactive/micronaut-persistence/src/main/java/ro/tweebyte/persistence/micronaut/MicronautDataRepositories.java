/* Copyright 2026 Tweebyte contributors; SPDX-License-Identifier: MIT */
package ro.tweebyte.persistence.micronaut;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import io.micronaut.context.ApplicationContext;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;
import ro.tweebyte.persistence.spi.AsyncSqlProvider.QueryResult;

/** Access to generated repository implementations for qualified repository paths. */
public final class MicronautDataRepositories {

	private static final Pattern PRIMARY_KEY_SELECT = Pattern.compile(
			"(?is)^select\\s+(.+?)\\s+from\\s+(?:public\\.)?\\\"?(users|tweets|likes)\\\"?"
					+ "\\s+where\\s+(?:\\\"?[a-z_]+\\\"?\\.)?\\\"?id\\\"?\\s*=\\s*\\$1"
					+ "(?:\\s+limit\\s+2)?\\s*;?$");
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
		Matcher matcher = PRIMARY_KEY_SELECT.matcher(sql.trim());
		if (!matcher.matches() || parameters.size() != 1 || !(parameters.getFirst().value() instanceof UUID id)) {
			return Mono.<Optional<QueryResult>>empty();
		}
		String table = matcher.group(2).toLowerCase(Locale.ROOT);
		List<String> selectedColumns = parseColumns(matcher.group(1), table);
		if (!COLUMNS.get(table).equals(selectedColumns)) {
			return Mono.empty();
		}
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

	private static List<String> parseColumns(String projection, String table) {
		String normalizedProjection = projection.trim().replace("\"", "").toLowerCase(Locale.ROOT);
		if (normalizedProjection.equals("*") || normalizedProjection.equals(table + ".*")) {
			return COLUMNS.get(table);
		}
		List<String> columns = new ArrayList<>();
		for (String expression : projection.split(",")) {
			String normalized = expression.trim().replace("\"", "").toLowerCase(Locale.ROOT);
			int dot = normalized.lastIndexOf('.');
			if (dot >= 0) {
				normalized = normalized.substring(dot + 1);
			}
			columns.add(normalized);
		}
		return columns;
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
