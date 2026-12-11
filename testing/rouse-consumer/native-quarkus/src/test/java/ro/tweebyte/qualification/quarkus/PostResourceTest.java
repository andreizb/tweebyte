package ro.tweebyte.qualification.quarkus;

import io.quarkus.test.junit.QuarkusTest;
import io.vertx.mutiny.pgclient.PgPool;
import jakarta.inject.Inject;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.time.Duration;

import static io.restassured.RestAssured.given;
import static org.hamcrest.Matchers.equalTo;
import static org.hamcrest.Matchers.hasSize;
import static org.junit.jupiter.api.Assertions.assertNotNull;

@QuarkusTest
class PostResourceTest {
    private FixtureService fixture;
    private PgPool pool;

    @Inject
    void initializeFixture(FixtureService fixture, PgPool pool) {
        this.fixture = fixture;
        this.pool = pool;
    }

    @BeforeEach
    void resetPostgresFixture() {
        fixture.reset().await().atMost(Duration.ofSeconds(10));
    }

    @Test
    void quarkusBootstrapsReactivePoolAndRepeatableSchemaAgainstPostgres() {
        assertNotNull(pool);
        fixture.bootstrap().await().atMost(Duration.ofSeconds(10));
        given().queryParam("author", "andrei").get("/posts").then().statusCode(200).body("$", hasSize(0));
    }

    @Test
    void httpCrudFilteringOrderingAndOwnerMutationsUseTheRealDatabase() {
        long firstId = create("andrei", "first body", "crud-1");
        long secondId = create("andrei", "second body", "crud-2");
        create("another-user", "unrelated body", "crud-3");

        given().queryParam("author", "andrei").queryParam("limit", 10).get("/posts")
                .then().statusCode(200).body("$", hasSize(2)).body("[0].id", equalTo((int) secondId))
                .body("[1].id", equalTo((int) firstId));
        given().get("/posts/{id}", firstId).then().statusCode(200)
                .body("author", equalTo("andrei")).body("body", equalTo("first body"));

        given().contentType("application/json").body(new PostResource.UpdatePost("another-user", "intruder edit"))
                .put("/posts/{id}", firstId).then().statusCode(403);
        given().get("/posts/{id}", firstId).then().statusCode(200).body("body", equalTo("first body"));

        given().contentType("application/json").body(new PostResource.UpdatePost("andrei", "edited body"))
                .put("/posts/{id}", firstId).then().statusCode(200).body("body", equalTo("edited body"));
        given().queryParam("author", "andrei").queryParam("limit", 1).get("/posts")
                .then().statusCode(200).body("$", hasSize(1)).body("[0].id", equalTo((int) secondId));

        given().queryParam("author", "another-user").delete("/posts/{id}", firstId).then().statusCode(403);
        given().queryParam("author", "andrei").delete("/posts/{id}", firstId).then().statusCode(204);
        given().queryParam("author", "andrei").delete("/posts/{id}", firstId).then().statusCode(404);
        given().get("/posts/{id}", firstId).then().statusCode(404);
    }

    @Test
    void uniqueConstraintFailureRollsBackPriorInsertInReactiveTransaction() {
        create("rollback-user", "existing", "rollback-unique");

        given().contentType("application/json")
                .body(new PostResource.RollbackRequest("rollback-user", "new", "rollback-first", "rollback-unique"))
                .post("/posts/rollback").then().statusCode(409)
                .body("error", equalTo("duplicate idempotency key"));

        given().queryParam("author", "rollback-user").get("/posts")
                .then().statusCode(200).body("$", hasSize(1)).body("[0].idempotencyKey", equalTo("rollback-unique"));
    }

    @Test
    void invalidFilteredQueryIsRejectedWithoutTouchingDatabase() {
        given().queryParam("author", "andrei").queryParam("limit", 101).get("/posts")
                .then().statusCode(400);
        given().get("/posts").then().statusCode(400);
    }

    private static long create(String author, String body, String key) {
        return given().contentType("application/json")
                .body(new PostResource.CreatePost(author, body, key))
                .post("/posts").then().statusCode(201).extract().jsonPath().getLong("id");
    }
}
