package ro.tweebyte.tweetservice.collections;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletionStage;
import java.util.function.Function;

import io.smallrye.mutiny.Uni;
import org.hibernate.LockMode;
import org.hibernate.reactive.mutiny.Mutiny;
import org.hibernate.reactive.stage.Stage;
import org.springframework.context.annotation.Primary;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import reactor.core.publisher.Mono;
import ro.tweebyte.persistence.hibernate.HibernateProvider;
import ro.tweebyte.persistence.spi.AsyncSqlProvider;
import ro.tweebyte.tweetservice.collections.ShelfMapping.Bookmark;
import ro.tweebyte.tweetservice.collections.ShelfMapping.BookmarkKey;
import ro.tweebyte.tweetservice.collections.ShelfMapping.SavedTweet;
import ro.tweebyte.tweetservice.collections.ShelfMapping.Shelf;

/** Mapped reads and writes for the seven existing shelf routes on either native session API. */
@Service
@Primary
@Profile("hibernate-stage | hibernate-mutiny")
class HibernateShelfStore extends ShelfStore {
	private static final String ROOTS = "from Shelf s where s.ownerId=:owner and s.parentId is null order by s.id";
	private final HibernateProvider provider;

	HibernateShelfStore(ShelfDatabase database, AsyncSqlProvider provider) {
		super(database);
		this.provider = (HibernateProvider) provider;
	}

	private <T> Mono<T> session(boolean transaction, Function<Entities, Uni<T>> work) {
		return Mono.fromCompletionStage(() -> this.provider.mappedSession(transaction,
				s -> work.apply(new Entities(s, null)).subscribeAsCompletionStage(),
				s -> work.apply(new Entities(null, s))).subscribeAsCompletionStage());
	}

	@Override
	public Mono<ReadingShelf.Shelf> one(UUID id) {
		return session(false, s -> s.shelf(id, LockMode.NONE).map(Shelf::view));
	}

	@Override
	public Mono<List<ReadingShelf.Shelf>> page(UUID owner, int offset, int limit) {
		return session(false, s -> s.list(ROOTS, Shelf.class, Map.of("owner", owner), offset, limit)
				.map(roots -> roots.stream().map(Shelf::view).toList()));
	}

	@Override
	public Mono<List<ReadingShelf.Detail>> catalog(UUID owner, int offset, int limit) {
		return session(true, s -> s.list("select s.id " + ROOTS, UUID.class, Map.of("owner", owner), offset, limit)
				.flatMap(ids -> ids.isEmpty() ? Uni.createFrom().item(List.<ReadingShelf.Detail>of())
						: s.list("""
						select distinct s from Shelf s left join fetch s.bookmarks b left join fetch b.tweet
						where s.id in :ids order by s.id
						""", Shelf.class, Map.of("ids", ids), 0, 0)
						.map(roots -> roots.stream().map(root -> new ReadingShelf.Detail(root.view(),
								root.bookmarks.stream().map(b -> b.tweet.view()).toList())).toList())));
	}

	@Override
	public Mono<List<ReadingShelf.Detail>> tree(UUID id, int depth, int width) {
		return session(true, s -> s.shelf(id, LockMode.NONE).flatMap(root -> {
			List<ReadingShelf.Detail> output = new ArrayList<>();
			return visit(s, root, depth, width, output).replaceWith(output);
		}));
	}

	private static Uni<Void> visit(Entities session, Shelf shelf, int depth, int width, List<ReadingShelf.Detail> output) {
		List<ReadingShelf.Card> cards = new ArrayList<>();
		return session.fetch(shelf.bookmarks).flatMap(links -> {
			Uni<Void> sequence = Uni.createFrom().voidItem();
			for (Bookmark link : links) {
				sequence = sequence.chain(() -> session.fetch(link.tweet).invoke(tweet -> cards.add(tweet.view())).replaceWithVoid());
			}
			return sequence;
		}).invoke(() -> output.add(new ReadingShelf.Detail(shelf.view(), cards))).chain(() -> {
			if (depth == 0) return Uni.createFrom().voidItem();
			return session.list("from Shelf s where s.parentId=:parent order by s.id", Shelf.class,
					Map.of("parent", shelf.id), 0, width).flatMap(children -> {
				Uni<Void> sequence = Uni.createFrom().voidItem();
				for (Shelf child : children) sequence = sequence.chain(() -> visit(session, child, depth - 1, width, output));
				return sequence;
			});
		});
	}

	@Override
	public Mono<ReadingShelf.Shelf> create(UUID owner, ReadingShelf.NewShelf body) {
		return session(true, s -> {
			Shelf row = new Shelf();
			row.id = UUID.randomUUID();
			row.ownerId = owner;
			row.parentId = body.parentId();
			row.title = body.title().strip();
			var parent = row.parentId == null ? Uni.createFrom().voidItem() : s.owned(row.parentId, owner).replaceWithVoid();
			return parent.chain(() -> s.persist(row)).map(ignored -> row.view());
		});
	}

	@Override
	public Mono<ReadingShelf.Shelf> rename(UUID owner, UUID id, ReadingShelf.Rename body) {
		return session(true, s -> s.update("""
				update Shelf s set s.title=:title, s.revision=s.revision+1
				where s.id=:id and s.ownerId=:owner and s.revision=:revision
				""", Map.of("title", body.title().strip(), "id", id, "owner", owner, "revision", body.revision()))
				.flatMap(count -> count == 1 ? s.shelf(id, LockMode.NONE).map(Shelf::view)
						: s.owned(id, owner).flatMap(ignored -> Uni.createFrom().failure(ReadingShelf.conflict()))));
	}

	@Override
	public Mono<ReadingShelf.Shelf> append(UUID owner, UUID id, ReadingShelf.Bookmarks body) {
		return session(true, s -> s.owned(id, owner).flatMap(shelf ->
			s.list("select coalesce(max(b.slot),-1)+1 from Bookmark b where b.shelf=:shelf",
					Integer.class, Map.of("shelf", shelf), 0, 0).flatMap(slots -> {
				int next = slots.getFirst();
				List<UUID> tweets = body.tweetIds();
				if (next + tweets.size() > 64) throw ReadingShelf.conflict();
				return s.list("select p from SavedTweet p where p.id in :ids", SavedTweet.class, Map.of("ids", tweets), 0, 0)
						.flatMap(posts -> {
							if (posts.size() != tweets.size()) throw ReadingShelf.conflict();
							Map<UUID, SavedTweet> byId = new java.util.HashMap<>();
							for (SavedTweet post : posts) byId.put(post.id, post);
							return s.list("select count(b) from Bookmark b where b.shelf=:shelf and b.tweet.id in :ids",
									Long.class, Map.of("shelf", shelf, "ids", tweets), 0, 0).flatMap(count -> {
								if (count.getFirst() != 0) throw ReadingShelf.conflict();
								List<Bookmark> bookmarks = new ArrayList<>(tweets.size());
								for (UUID tweet : tweets) {
									var link = new Bookmark();
									link.id = new BookmarkKey(id, tweet);
									link.shelf = shelf;
									link.tweet = byId.get(tweet);
									link.slot = next + bookmarks.size();
									bookmarks.add(link);
								}
								return s.persist(bookmarks.toArray()).chain(s::flush);
							});
						}).chain(() -> s.update("update Shelf s set s.revision=s.revision+1 where s.id=:id", Map.of("id", id)))
						.chain(() -> s.refresh(shelf)).map(ignored -> shelf.view());
			})));
	}

	/** Domain operations share the fetch plan and transaction boundaries. Each call uses the selected stock API. */
	private record Entities(Stage.Session stage, Mutiny.Session mutiny) {
		private <T> Uni<T> call(Function<Stage.Session, CompletionStage<T>> staged, Function<Mutiny.Session, Uni<T>> reactive) {
			return this.stage == null ? reactive.apply(this.mutiny) : Uni.createFrom().completionStage(() -> staged.apply(this.stage));
		}

		Uni<Shelf> shelf(UUID id, LockMode lock) {
			return call(s -> s.find(Shelf.class, id, lock), s -> s.find(Shelf.class, id, lock))
					.onItem().ifNull().failWith(ReadingShelf::missing);
		}

		Uni<Shelf> owned(UUID id, UUID owner) {
			return shelf(id, LockMode.PESSIMISTIC_WRITE).invoke(row -> {
				if (!owner.equals(row.ownerId)) throw ReadingShelf.missing();
			});
		}

		<T> Uni<List<T>> list(String hql, Class<T> type, Map<String, ?> args, int offset, int limit) {
			return call(s -> {
				var query = s.createSelectionQuery(hql, type);
				args.forEach(query::setParameter);
				if (limit > 0) query.setFirstResult(offset).setMaxResults(limit);
				return query.getResultList();
			}, s -> {
				var query = s.createSelectionQuery(hql, type);
				args.forEach(query::setParameter);
				if (limit > 0) query.setFirstResult(offset).setMaxResults(limit);
				return query.getResultList();
			});
		}

		Uni<Integer> update(String hql, Map<String, ?> parameters) {
			return call(s -> {
				var q = s.createMutationQuery(hql);
				parameters.forEach(q::setParameter);
				return q.executeUpdate();
			}, s -> {
				var q = s.createMutationQuery(hql);
				parameters.forEach(q::setParameter);
				return q.executeUpdate();
			});
		}

		<T> Uni<T> fetch(T value) { return call(s -> s.fetch(value), s -> s.fetch(value)); }
		Uni<Void> persist(Object... rows) { return call(s -> s.persist(rows), s -> s.persistAll(rows)); }
		Uni<Void> refresh(Shelf shelf) { return call(s -> s.refresh(shelf), s -> s.refresh(shelf)); }
		Uni<Void> flush() { return call(Stage.Session::flush, Mutiny.Session::flush); }
	}
}
