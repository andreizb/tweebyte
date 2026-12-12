/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.tweetservice.repository;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

import jakarta.persistence.LockModeType;
import org.jspecify.annotations.NonNull;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.EntityGraph;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.stereotype.Repository;

import ro.tweebyte.tweetservice.entity.TweetEntity;

@Repository
public interface TweetRepository extends JpaRepository<TweetEntity, UUID>, TweetStore, TweetSearch {

	@Override
	<S extends TweetEntity> S save(S entity);

	@Override
	void delete(TweetEntity tweet);

	@EntityGraph("tweet-with-relations")
	@NonNull Optional<TweetEntity> findById(@NonNull UUID id);

	@EntityGraph("tweet-with-relations")
	Optional<TweetEntity> findByIdAndUserId(UUID id, UUID userId);

	// Claim the parent before inserting child FKs. Concurrent conditional edits on
	// InnoDB would otherwise both take shared parent locks before upgrading to write.
	@EntityGraph("tweet-with-relations")
	@Lock(LockModeType.PESSIMISTIC_WRITE)
	@Query(TweetQueries.OWNED)
	Optional<TweetEntity> findLockedByIdAndUserId(UUID id, UUID userId);

	@Override
	default void claimRevision(TweetEntity tweet, long expectedRevision) {
		incrementUnchangedRevision(tweet.getId(), tweet.getUserId(), expectedRevision);
	}

	// The caller holds the owner's row lock. Flushing collection changes may itself advance
	// the version. The predicate ensures that either path consumes the revision exactly once.
	@Modifying(flushAutomatically = true, clearAutomatically = true)
	@Query("update TweetEntity t set t.version=t.version+1 where t.id=:id and t.userId=:userId and t.version=:revision")
	void incrementUnchangedRevision(UUID id, UUID userId, Long revision);

	List<TweetEntity> findByUserId(UUID userId, Pageable pageable);

	// Unpaged feed for the recommender's user-summary: every tweet a user has
	// posted, newest first with id as a stable tiebreaker (same order as the
	// paginated PAGE_SORT). The recommender scores across the whole set, so it
	// must not be capped by a page size.
	List<TweetEntity> findByUserIdOrderByCreatedAtDescIdDesc(UUID userId);

	@Query(value = TweetQueries.SIMILARITY,
			nativeQuery = true)
	List<TweetEntity> findBySimilarity(String searchTerm, int limit, long offset);

	@Query(TweetQueries.BY_HASHTAG)
	List<TweetEntity> findByHashtag(String hashtag, Pageable page);

	List<TweetEntity> findByUserIdIn(List<UUID> userIds, Pageable pageable);

	// Distinct media_assets ids still referenced by any tweet. user-service's
	// stale-media GC unions this with its other reference sources so a tweet's
	// media is never swept (cross-DB, so it can't see these refs locally).
	@Query(value = TweetQueries.MEDIA_REFERENCES,
			nativeQuery = true)
	List<UUID> findReferencedMediaIds();

}
