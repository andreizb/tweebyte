package ro.tweebyte.persistence.hibernate;

import java.net.URI;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

import io.smallrye.mutiny.Uni;
import jakarta.persistence.Tuple;
import ro.tweebyte.persistence.spi.SqlSettings;

/** Source-launched from a registered tweet-service bundle, which contributes the Shelf mapping. */
public final class ShelfIsolationProbe {
	private static final String READ = "select s.title from Shelf s where s.id = :id";
	private static final String EDIT = "update Shelf s set s.title = :title, s.revision = s.revision + 1 where s.id = :id";

	public static void main(String[] args) throws Exception {
		String api = args[0];
		URI uri = URI.create(args[1]);
		UUID id = UUID.fromString(args[3]);
		System.out.println("ISO-FIELDS\trequested\tsession\tisolation\trcsi\tsnapshot\tvisibility\tschema");
		for (String requested : args[4].split(",")) {
			String level = "READ COMMITTED RCSI".equals(requested) ? "READ COMMITTED" : requested;
			SqlSettings settings = new SqlSettings(uri, System.getenv("DB_USER"), System.getenv("DB_PASSWORD"),
				2, args[2], System.getenv("DB_CA"), level, args[5]);
			try (HibernateProvider provider = (HibernateProvider) new HibernateProviderFactory().open(api, settings)) {
				String sql = witness(uri.getScheme());
				boolean interleave = "oracle".equals(uri.getScheme()) || "postgresql".equals(uri.getScheme());
				// The scalar HQL projection rereads the database even while the parent session remains open.
				String newTitle = api + " " + requested;
				Supplier<CompletionStage<Integer>> writer = () -> provider.mappedSession(true,
					stage -> stage.createMutationQuery(EDIT).setParameter("id", id).setParameter("title", newTitle).executeUpdate(),
					mutiny -> mutiny.createMutationQuery(EDIT).setParameter("id", id).setParameter("title", newTitle).executeUpdate())
					.subscribeAsCompletionStage();
				String observation = provider.mappedSession(true,
					stage -> observe(() -> stage.createNativeQuery(sql, Tuple.class).getSingleResult(),
						() -> stage.createSelectionQuery(READ, String.class).setParameter("id", id).getSingleResult(),
						writer, interleave, level, newTitle),
					mutiny -> Uni.createFrom().completionStage(() -> observe(
						() -> mutiny.createNativeQuery(sql, Tuple.class).getSingleResult().subscribeAsCompletionStage(),
						() -> mutiny.createSelectionQuery(READ, String.class).setParameter("id", id).getSingleResult().subscribeAsCompletionStage(),
						writer, interleave, level, newTitle)))
					.subscribeAsCompletionStage().toCompletableFuture().get(45, TimeUnit.SECONDS);
				System.out.println("ISO\t" + requested + "\t" + observation);
				if (args.length == 7 && java.util.List.of(args[6].split(",")).contains(requested)) {
					checkUncommittedPeer(provider, sql, id, requested);
				}
			}
		}
	}

	private record Snapshot(String session, String isolation, String rcsi, String snapshot, String schema, String title) {}
	private record PeerRead(Snapshot before, Snapshot reader) {}

	private static CompletionStage<Snapshot> snapshot(Supplier<CompletionStage<Tuple>> witness,
			Supplier<CompletionStage<String>> title) {
		return witness.get().thenCompose(row -> title.get().thenApply(value -> new Snapshot(
			row.get(0).toString(), row.get(1).toString(), row.get(2).toString(), row.get(3).toString(),
			row.get(4).toString(), value)));
	}

	private static void checkUncommittedPeer(HibernateProvider provider, String sql, UUID id, String requested) throws Exception {
		String pending = "uncommitted " + requested;
		Supplier<CompletionStage<Snapshot>> peer = () -> provider.mappedSession(true,
			stage -> snapshot(() -> stage.createNativeQuery(sql, Tuple.class).getSingleResult(),
				() -> stage.createSelectionQuery(READ, String.class).setParameter("id", id).getSingleResult()),
			mutiny -> Uni.createFrom().completionStage(() -> snapshot(
				() -> mutiny.createNativeQuery(sql, Tuple.class).getSingleResult().subscribeAsCompletionStage(),
				() -> mutiny.createSelectionQuery(READ, String.class).setParameter("id", id).getSingleResult().subscribeAsCompletionStage())))
			.subscribeAsCompletionStage();
		PeerRead observation = provider.mappedSession(true,
			stage -> holdWrite(
				() -> stage.createNativeQuery(sql, Tuple.class).getSingleResult(),
				() -> stage.createSelectionQuery(READ, String.class).setParameter("id", id).getSingleResult(),
				() -> stage.createMutationQuery(EDIT).setParameter("id", id).setParameter("title", pending).executeUpdate(),
				peer, () -> stage.currentTransaction().markForRollback(), pending),
			mutiny -> Uni.createFrom().completionStage(() -> holdWrite(
				() -> mutiny.createNativeQuery(sql, Tuple.class).getSingleResult().subscribeAsCompletionStage(),
				() -> mutiny.createSelectionQuery(READ, String.class).setParameter("id", id).getSingleResult().subscribeAsCompletionStage(),
				() -> mutiny.createMutationQuery(EDIT).setParameter("id", id).setParameter("title", pending).executeUpdate().subscribeAsCompletionStage(),
				peer, () -> mutiny.currentTransaction().markForRollback(), pending)))
			.subscribeAsCompletionStage().toCompletableFuture().get(45, TimeUnit.SECONDS);
		Snapshot before = observation.before(), reader = observation.reader();
		Snapshot restored = peer.get().toCompletableFuture().get(45, TimeUnit.SECONDS);
		if (!before.title().equals(restored.title())) throw new IllegalStateException("rollback did not restore the original shelf");
		System.out.println(String.join("\t", "ISO-PEER", requested, before.session(), reader.session(), reader.isolation(),
			reader.rcsi(), reader.snapshot(), reader.schema(), before.title(), pending, reader.title(), restored.title()));
	}

	private static CompletionStage<PeerRead> holdWrite(Supplier<CompletionStage<Tuple>> witness, Supplier<CompletionStage<String>> read,
			Supplier<CompletionStage<Integer>> edit, Supplier<CompletionStage<Snapshot>> peer, Runnable rollback, String pending) {
		return snapshot(witness, read).thenCompose(before -> edit.get().thenCompose(count -> {
			if (count != 1 || pending.equals(before.title())) throw new IllegalStateException("expected one new pending shelf update");
			return read.get();
		}).thenCompose(own -> {
			if (!pending.equals(own)) throw new IllegalStateException("writer could not reread its uncommitted update");
			// The writer stays inside withTransaction while the independent mapped session runs its scalar query.
			return peer.get();
		}).thenApply(reader -> {
			if (reader.session().equals(before.session()) || !reader.schema().equals(before.schema())
					|| !reader.isolation().equals(before.isolation()) || !reader.rcsi().equals(before.rcsi())
					|| !reader.snapshot().equals(before.snapshot())) {
				throw new IllegalStateException("the peer requires a second physical session with the same isolation and schema");
			}
			rollback.run();
			return new PeerRead(before, reader);
		}));
	}

	private static String witness(String engine) {
		return switch (engine) {
			case "postgresql" -> "SELECT pg_backend_pid() AS sid, current_setting('transaction_isolation') AS lvl, 0 AS rcsi, 0 AS snap, current_schema() AS workload_schema";
			case "mysql" -> "SELECT CONNECTION_ID() AS sid, @@session.transaction_isolation AS lvl, 0 AS rcsi, 0 AS snap, DATABASE() AS workload_schema";
			case "mariadb" -> "SELECT CONNECTION_ID() AS sid, @@session.tx_isolation AS lvl, 0 AS rcsi, 0 AS snap, DATABASE() AS workload_schema";
			case "oracle" -> "SELECT SYS_CONTEXT('USERENV','SID') AS sid, 'behavior' AS lvl, 0 AS rcsi, 0 AS snap, SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS workload_schema FROM dual";
			case "sqlserver" -> "SELECT @@SPID AS sid, s.transaction_isolation_level AS lvl, CAST(d.is_read_committed_snapshot_on AS int) AS rcsi, "
				+ "d.snapshot_isolation_state AS snap, SCHEMA_NAME() AS workload_schema FROM sys.dm_exec_sessions s JOIN sys.databases d "
				+ "ON d.database_id=DB_ID() WHERE s.session_id=@@SPID";
			default -> throw new IllegalArgumentException("Unknown database: " + engine);
		};
	}

	private static CompletionStage<String> observe(Supplier<CompletionStage<Tuple>> witness,
			Supplier<CompletionStage<String>> read, Supplier<CompletionStage<Integer>> writer,
			boolean interleave, String level, String newTitle) {
		return witness.get().thenCompose(first -> read.get().thenCompose(before -> {
			if (before == null || before.equals(newTitle)) throw new IllegalStateException("missing independent starting value");
			CompletionStage<Integer> changed = interleave ? writer.get() : CompletableFuture.completedFuture(0);
			return changed.thenCompose(count -> {
				if (interleave && count != 1) throw new IllegalStateException("independent writer did not update one shelf");
				return read.get();
			}).thenCompose(after -> {
				boolean fresh = interleave && (level.equals("READ COMMITTED") || level.equals("READ UNCOMMITTED"));
				if (!Objects.equals(after, fresh ? newTitle : before)) {
					throw new IllegalStateException(level + " reread " + after + " after independently committing " + newTitle);
				}
				return witness.get().thenApply(last -> {
					if (!java.util.Arrays.equals(first.toArray(), last.toArray())) {
						throw new IllegalStateException("database session or isolation changed during the mapped transaction");
					}
					String visibility = interleave ? (fresh ? "new" : "original") : "same";
					return first.get(0) + "\t" + first.get(1) + "\t" + first.get(2) + "\t" + first.get(3)
						+ "\t" + visibility + "\t" + first.get(4);
				});
			});
		}));
	}
}
