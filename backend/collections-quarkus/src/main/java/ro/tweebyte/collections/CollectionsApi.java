package ro.tweebyte.collections;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import io.smallrye.mutiny.Uni;
import jakarta.inject.Inject;
import jakarta.validation.Valid;
import jakarta.validation.constraints.*;
import jakarta.ws.rs.*;
import jakarta.ws.rs.core.Context;
import jakarta.ws.rs.core.HttpHeaders;
import jakarta.ws.rs.core.MediaType;
import jakarta.ws.rs.core.Response;
import org.hibernate.LockMode;
import org.hibernate.reactive.mutiny.Mutiny;
import org.jboss.resteasy.reactive.RestResponse;

/** Same shelf HTTP contract, using the Quarkus-managed reactive entity session. */
@Path("/collections")
@Produces(MediaType.APPLICATION_JSON)
@Consumes(MediaType.APPLICATION_JSON)
public class CollectionsApi {
    public record Header(UUID id, UUID ownerId, UUID parentId, String title, long revision) {}
    public record Card(UUID id, String content) {}
    public record Detail(Header shelf, List<Card> cards) {}
    public record Create(@NotBlank @Size(max = 120) String title, UUID parentId) {}
    public record Rename(@NotBlank @Size(max = 120) String title, @NotNull @PositiveOrZero Long revision) {}
    public record Add(@NotEmpty @Size(max = 64) List<@NotNull UUID> tweetIds) {}

    @Inject Mutiny.SessionFactory sessions;
    @Inject StorageRoutes storage;
    @Context HttpHeaders headers;

    private Mutiny.SessionFactory reads() {
        return storage.forRead(headers.getHeaderString("X-Tweebyte-Read-Preference"));
    }

    @GET @Path("/diagnostics/storage")
    public Uni<StorageRoutes.Evidence> databaseRole() {
        return storage.probe(headers.getHeaderString("X-Tweebyte-Read-Preference"));
    }

    private static ClientErrorException conflict() {
        return new ClientErrorException(Response.Status.CONFLICT);
    }

    private static Uni<Shelf> find(Mutiny.Session s, UUID id) {
        return s.find(Shelf.class, id).onItem().ifNull().failWith(NotFoundException::new);
    }

    private static Uni<Shelf> owned(Mutiny.Session s, UUID owner, UUID id) {
        return s.find(Shelf.class, id, LockMode.PESSIMISTIC_WRITE).map(shelf -> {
            if (shelf == null || !owner.equals(shelf.ownerId)) throw new NotFoundException();
            return shelf;
        });
    }

    @GET @Path("/shelves/{id}")
    public Uni<Header> one(@PathParam("id") UUID id) {
        return reads().withSession(s -> find(s, id).map(Shelf::header));
    }

    private static final String ROOTS = "from Shelf s where s.ownerId=:owner and s.parentId is null order by s.id";

    @GET @Path("/owners/{owner}/shelves")
    public Uni<List<Header>> page(@PathParam("owner") UUID owner,
            @QueryParam("offset") @DefaultValue("0") @Min(0) @Max(5000000) int offset,
            @QueryParam("limit") @DefaultValue("12") @Min(1) @Max(64) int limit) {
        return reads().withSession(s -> s.createSelectionQuery(ROOTS, Shelf.class).setParameter("owner", owner)
                .setFirstResult(offset).setMaxResults(limit).getResultList()
                .map(rows -> rows.stream().map(Shelf::header).toList()));
    }

    @GET @Path("/owners/{owner}/catalog")
    public Uni<List<Detail>> catalog(@PathParam("owner") UUID owner,
            @QueryParam("offset") @DefaultValue("0") @Min(0) @Max(5000000) int offset,
            @QueryParam("limit") @DefaultValue("12") @Min(1) @Max(64) int limit) {
        return reads().withTransaction((s, tx) -> s.createSelectionQuery("select s.id " + ROOTS, UUID.class)
                .setParameter("owner", owner).setFirstResult(offset).setMaxResults(limit).getResultList()
                .flatMap(ids -> ids.isEmpty() ? Uni.createFrom().item(List.<Detail>of())
                        : s.createSelectionQuery("""
                                select distinct s from Shelf s left join fetch s.bookmarks b left join fetch b.tweet
                                where s.id in :ids order by s.id
                                """, Shelf.class).setParameter("ids", ids).getResultList().map(rows -> rows.stream()
                                .map(root -> new Detail(root.header(), root.bookmarks.stream().map(b -> b.tweet.card()).toList()))
                                .toList())));
    }

    @GET @Path("/shelves/{id}/tree")
    public Uni<List<Detail>> tree(@PathParam("id") UUID id,
            @QueryParam("depth") @DefaultValue("1") @Min(0) @Max(3) int depth,
            @QueryParam("width") @DefaultValue("4") @Min(1) @Max(5) int width) {
        return reads().withTransaction((s, tx) -> find(s, id).flatMap(root -> {
            List<Detail> output = new ArrayList<>();
            return visit(s, root, depth, width, output).replaceWith(output);
        }));
    }

    private static Uni<Void> visit(Mutiny.Session s, Shelf node, int depth, int width, List<Detail> output) {
        List<Card> cards = new ArrayList<>();
        return s.fetch(node.bookmarks).flatMap(links -> {
            Uni<Void> sequence = Uni.createFrom().voidItem();
            for (Bookmark link : links) {
                sequence = sequence.chain(() -> s.fetch(link.tweet).invoke(post -> cards.add(post.card())).replaceWithVoid());
            }
            return sequence;
        }).invoke(() -> output.add(new Detail(node.header(), cards))).chain(() -> {
            if (depth == 0) return Uni.createFrom().voidItem();
            return s.createSelectionQuery("from Shelf s where s.parentId=:parent order by s.id", Shelf.class)
                    .setParameter("parent", node.id).setMaxResults(width).getResultList().flatMap(children -> {
                        Uni<Void> sequence = Uni.createFrom().voidItem();
                        for (Shelf child : children) sequence = sequence.chain(() -> visit(s, child, depth - 1, width, output));
                        return sequence;
                    });
        });
    }

    @POST @Path("/owners/{owner}/shelves")
    public Uni<RestResponse<Header>> create(@PathParam("owner") UUID owner, @Valid Create body) {
        return sessions.withTransaction((s, tx) -> {
            Shelf row = new Shelf();
            row.id = UUID.randomUUID();
            row.ownerId = owner;
            row.parentId = body.parentId();
            row.title = body.title().strip();
            Uni<Void> parent = row.parentId == null ? Uni.createFrom().voidItem() : owned(s, owner, row.parentId).replaceWithVoid();
            return parent.chain(() -> s.persist(row)).map(ignored -> RestResponse.status(Response.Status.CREATED, row.header()));
        });
    }

    @PUT @Path("/owners/{owner}/shelves/{id}")
    public Uni<Header> rename(@PathParam("owner") UUID owner, @PathParam("id") UUID id, @Valid Rename body) {
        return sessions.withTransaction((s, tx) -> s.createMutationQuery("""
                update Shelf s set s.title=:title, s.revision=s.revision+1
                where s.id=:id and s.ownerId=:owner and s.revision=:rev
                """).setParameter("title", body.title().strip()).setParameter("id", id).setParameter("owner", owner)
                .setParameter("rev", body.revision()).executeUpdate().flatMap(n -> n == 1
                        ? find(s, id).map(Shelf::header)
                        : owned(s, owner, id).flatMap(ignored -> Uni.createFrom().failure(conflict()))));
    }

    @POST @Path("/owners/{owner}/shelves/{id}/cards")
    public Uni<Header> append(@PathParam("owner") UUID owner, @PathParam("id") UUID id, @Valid Add body) {
        if (body.tweetIds().stream().distinct().count() != body.tweetIds().size()) throw conflict();
        return sessions.withTransaction((s, tx) -> owned(s, owner, id).flatMap(shelf ->
                s.createSelectionQuery("select coalesce(max(b.slot),-1) + 1 from Bookmark b where b.shelf=:s", Integer.class)
                    .setParameter("s", shelf).getSingleResult().flatMap(next -> {
                        if (next + body.tweetIds().size() > 64) throw conflict();
                        return s.createSelectionQuery("select count(p) from SavedTweet p where p.id in :ids", Long.class)
                                .setParameter("ids", body.tweetIds()).getSingleResult()
                                .invoke(n -> { if (n != body.tweetIds().size()) throw conflict(); })
                                .chain(() -> s.createSelectionQuery("select count(b) from Bookmark b where b.shelf=:s and b.tweet.id in :ids",
                                        Long.class).setParameter("s", shelf).setParameter("ids", body.tweetIds()).getSingleResult())
                                .invoke(n -> { if (n != 0) throw conflict(); })
                                .chain(() -> {
                                    List<Bookmark> rows = new ArrayList<>();
                                    for (UUID tweet : body.tweetIds()) {
                                        Bookmark b = new Bookmark();
                                        b.id = new Bookmark.Key(id, tweet);
                                        b.shelf = shelf;
                                        b.tweet = s.getReference(SavedTweet.class, tweet);
                                        b.slot = next + rows.size();
                                        rows.add(b);
                                    }
                                    return s.persistAll(rows.toArray()).chain(s::flush);
                                })
                                .chain(() -> s.createMutationQuery("update Shelf s set s.revision=s.revision+1 where s.id=:id")
                                        .setParameter("id", id).executeUpdate())
                                .chain(() -> s.refresh(shelf)).map(ignored -> shelf.header());
                    })));
    }
}
