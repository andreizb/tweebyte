package ro.tweebyte.qualification.quarkus;

import io.quarkus.runtime.annotations.RegisterForReflection;
import io.smallrye.mutiny.Uni;
import io.vertx.pgclient.PgException;
import jakarta.inject.Inject;
import jakarta.ws.rs.Consumes;
import jakarta.ws.rs.DefaultValue;
import jakarta.ws.rs.DELETE;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.PUT;
import jakarta.ws.rs.Path;
import jakarta.ws.rs.PathParam;
import jakarta.ws.rs.Produces;
import jakarta.ws.rs.QueryParam;
import jakarta.ws.rs.core.MediaType;
import jakarta.ws.rs.core.Response;
import org.jboss.resteasy.reactive.server.ServerExceptionMapper;

import java.net.URI;

@Path("/posts")
@Consumes(MediaType.APPLICATION_JSON)
@Produces(MediaType.APPLICATION_JSON)
public class PostResource {
    private final FixtureService fixture;

    @Inject
    public PostResource(FixtureService fixture) {
        this.fixture = fixture;
    }

    @POST
    public Uni<Response> create(CreatePost request) {
        return fixture.create(request.author(), request.body(), request.idempotencyKey())
                .onItem().transform(post -> Response.created(URI.create("/posts/" + post.id())).entity(post).build());
    }

    @GET
    public Uni<Response> findByAuthor(@QueryParam("author") String author,
                                      @QueryParam("limit") @DefaultValue("20") int limit) {
        return fixture.findByAuthor(author, limit).onItem().transform(Response::ok).onItem()
                .transform(Response.ResponseBuilder::build);
    }

    @GET
    @Path("/{id}")
    public Uni<Response> findById(@PathParam("id") long id) {
        return fixture.findById(id).onItem().transform(optional -> optional
                .<Response>map(post -> Response.ok(post).build())
                .orElseGet(() -> Response.status(Response.Status.NOT_FOUND).build()));
    }

    @PUT
    @Path("/{id}")
    public Uni<Response> update(@PathParam("id") long id, UpdatePost request) {
        return fixture.updateBodyOwned(id, request.author(), request.body())
                .onItem().transform(post -> Response.ok(post).build());
    }

    @DELETE
    @Path("/{id}")
    public Uni<Response> delete(@PathParam("id") long id, @QueryParam("author") String author) {
        return fixture.deleteOwned(id, author).onItem().transform(deleted -> deleted
                ? Response.noContent().build()
                : Response.status(Response.Status.NOT_FOUND).build());
    }

    @POST
    @Path("/rollback")
    public Uni<Response> rollback(RollbackRequest request) {
        return fixture.createThenViolateUniqueKey(request.author(), request.body(), request.firstKey(),
                        request.existingKey())
                .onItem().transform(ignored -> Response.status(Response.Status.INTERNAL_SERVER_ERROR).build());
    }

    @ServerExceptionMapper
    public Response mapDuplicateKey(PgException failure) {
        if ("23505".equals(failure.getCode())) {
            return Response.status(Response.Status.CONFLICT).entity(new ErrorResponse("duplicate idempotency key")).build();
        }
        return Response.serverError().entity(new ErrorResponse("database request failed")).build();
    }

    @ServerExceptionMapper
    public Response mapOwnerMismatch(OwnerMismatchException ignored) {
        return Response.status(Response.Status.FORBIDDEN).entity(new ErrorResponse("post owner mismatch")).build();
    }

    @ServerExceptionMapper
    public Response mapNotFound(PostNotFoundException ignored) {
        return Response.status(Response.Status.NOT_FOUND).entity(new ErrorResponse("post not found")).build();
    }

    @ServerExceptionMapper
    public Response mapInvalidRequest(IllegalArgumentException failure) {
        return Response.status(Response.Status.BAD_REQUEST).entity(new ErrorResponse(failure.getMessage())).build();
    }

    public record CreatePost(String author, String body, String idempotencyKey) {
    }

    public record UpdatePost(String author, String body) {
    }

    public record RollbackRequest(String author, String body, String firstKey, String existingKey) {
    }

    @RegisterForReflection
    public record ErrorResponse(String error) {
    }
}
