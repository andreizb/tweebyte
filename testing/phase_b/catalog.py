"""Tweebyte workload and native host inventory. Importing it never starts a service or a load generator."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROLES = ("user", "tweet", "interaction")
ENGINES = ("postgresql", "oracle", "sqlserver", "mysql", "mariadb")
JOOQ_ENGINES = ("postgresql", "mysql", "mariadb")
DIRECT_ORM = ("entity-manager", "hibernate-session")
BLOCKING = ("spring-jpa", *DIRECT_ORM)
REACTIVE_HIBERNATE = ("hibernate-stage", "hibernate-mutiny")
SOCIAL_HOSTS = (*BLOCKING, "spring-r2dbc", *REACTIVE_HIBERNATE, "jooq")


def has_social_target(host, engine):
    return host in SOCIAL_HOSTS and (host != "jooq" or engine in JOOQ_ENGINES)

# API, application, executor, stock provider, allowed caller modes
HOSTS = {
    "spring-jpa": ("Spring Data JPA", "async", "ioExecutor", "Hibernate ORM", ("platform", "virtual")),
    "entity-manager": ("Jakarta EntityManager", "async", "ioExecutor", "Hibernate ORM", ("platform", "virtual")),
    "hibernate-session": ("Hibernate Session", "async", "ioExecutor", "Hibernate ORM", ("platform", "virtual")),
    "spring-r2dbc": ("Spring Data R2DBC / WebFlux", "reactive", "Reactor / driver event loop", "Spring Data R2DBC", ("reactive",)),
    "hibernate-stage": ("Hibernate Reactive Stage", "hibernate-stage", "Vert.x context / CompletionStage", "Hibernate Reactive", ("reactive",)),
    "hibernate-mutiny": ("Hibernate Reactive Mutiny", "hibernate-mutiny", "Vert.x context / Uni", "Hibernate Reactive", ("reactive",)),
    "micronaut": ("Micronaut Data R2DBC in WebFlux", "micronaut", "Reactor / R2DBC driver", "Micronaut Data", ("reactive",)),
    "quarkus-pgpool": ("Quarkus reactive PostgreSQL client", "quarkus", "Vert.x event loop / Mutiny", "Vert.x PostgreSQL client", ("reactive",)),
    "quarkus-orm": ("Quarkus Hibernate Reactive", "collections-quarkus", "Vert.x event loop / Uni", "Hibernate Reactive", ("reactive",)),
    "jooq": ("jOOQ SQL", "jooq", "Reactor / R2DBC driver", "jOOQ", ("reactive",)),
}

# Distinguish the FX of an HTTP request with resident data from a cold fill and dataset installation.
# Values name only application-owned SQL. IdP and Redis are separate systems.
SOCIAL = {
    "dbread-fanout-user-profile": ("jmeter", "user profile and aggregate counts", "user,tweet,interaction", "conditional", "profile reads and fan-out on misses"),
    "dbread-heavy-tweet-search": ("jmeter", "tweet similarity search", "tweet", "read", "rank, creation time and id break ties"),
    "dbwrite-heavy-tweet-update": ("jmeter", "owner-scoped tweet, hashtags and mentions", "tweet,user", "write", "client sends an unconditional edit; reconcile tweet and relations in one transaction"),
    "dbwrite-light-follow-create": ("jmeter", "follow creation", "user,interaction", "write", "live user lookup, follow uniqueness and cache invalidation"),
    "serialize-tweets-bulk": ("jmeter", "user feed with relationships", "tweet,user,interaction", "read", "ordered page and batched enrichment"),
    "throughput-user-summary": ("jmeter", "user summary", "user", "read", "find user by id"),
    "http-fanout-get-tweet": ("k6", "tweet detail and enrichment", "tweet,user,interaction", "conditional", "fan-out and cold-cache reads"),
    "cpu-image-preview": ("k6", "image preview", "user", "conditional", "warm CPU transform and dedup hit; cold source read and first preview write"),
    "blockio-file-download": ("k6", "paced media download", "user", "conditional", "resident blob stream; cold asset read"),
    "cacheread-following": ("k6", "cached following list", "interaction,user", "conditional", "Redis hit; follows and user enrichment on miss"),
}
SOCIAL_GATEWAY_CASES = {
    "dbread-fanout-user-profile": "user-profile",
    "dbread-heavy-tweet-search": "fuzzy-search",
    "dbwrite-heavy-tweet-update": "tweet-edit-race",
    "conditional-tweet-edit": "tweet-edit-race",
    "authenticated-profile-read": "user-profile",
    "ordered-feed-page": "feed",
    "dbwrite-light-follow-create": "follow-create-delete",
    "serialize-tweets-bulk": "feed",
    "throughput-user-summary": "user-summary",
    "http-fanout-get-tweet": "tweet-detail",
    "cpu-image-preview": "image-preview",
    "blockio-file-download": "media-download",
    "cacheread-following": "following-cache",
}
STREAM = {
    "W0-sse": ("W0", "sse", "none", "local token stream"),
    "W1-sse": ("W1", "sse", "none", "model token stream"),
    "W1-buffered": ("W1", "buffered", "none", "same model result buffered"),
    "W2-sse": ("W2", "sse", "read", "midstream user-summary tool call"),
}
COLLECTIONS = {
    "lookup": ("shelf lookup", "read"), "page": ("owner shelves", "read"),
    "catalog": ("bookmark catalog", "read"), "tree": ("shelf hierarchy", "read"),
    "bookmark": ("ordered bookmark append", "write"), "edit": ("conditional shelf rename", "write"),
    "mixed": ("catalog reads and conditional edits", "mixed"),
}


def workloads():
    for name, (tool, feature, owners, access, note) in SOCIAL.items():
        folder = f"testing/performance/{tool}/workloads/{name}"
        entry = "plan.jmx" if tool == "jmeter" else "script.js"
        yield dict(id=name, tool=tool, feature=feature, owners=owners, access=access, behavior=note,
                   entry=f"{folder}/{entry}", launcher=f"{folder}/run.sh", parameters={})
    for name, (workload, transport, access, note) in STREAM.items():
        folder = "testing/performance/k6/workloads/ai-stream-summarize"
        yield dict(id="ai-" + name, tool="k6", feature="AI " + name,
                   owners="user" if access == "read" else "", access=access, behavior=note,
                   entry=f"{folder}/script.js", launcher=f"{folder}/run.sh",
                   parameters={"WORKLOAD": workload, "TRANSPORT": transport})
    for mode, (feature, access) in COLLECTIONS.items():
        yield dict(id="collections-" + mode, tool="k6", feature=feature, owners="tweet",
                   access=access, behavior=feature, entry="testing/collections/load.js",
                   launcher="testing/collections/db_trial.py", parameters={"WORKLOAD": mode})


def gateways():
    root = ROOT / "testing/functional-equivalence/src/test/resources/features"
    return sorted(str(p.relative_to(ROOT)) for p in root.rglob("*.feature"))


def inventory_workloads():
    yield from workloads()
    for name, feature in (("authenticated-profile-read", "authenticated user profile and enriched tweets"),
                          ("ordered-feed-page", "first and second ordered feed pages")):
        yield dict(id=name, tool="k6", feature=feature, owners="user,tweet,interaction",
                   access="conditional" if name == "authenticated-profile-read" else "read",
                   behavior="fixed-rate owner requests, ordered IDs and enrichment checked against independent primary SQL",
                   entry="testing/phase_b/gateway_read.js", launcher="testing/phase_b/read_trial.py",
                   parameters={"workload": name, "prepare": "physical ID, paired block, fixture, owner count, rate, window and VUs"})
    yield dict(id="conditional-tweet-edit", tool="k6", feature="revision-checked tweet edits", owners="tweet,user", access="write",
               behavior="owner-bound conditional PUT with tagged content, batched mentions, HTTP conflicts and primary SQL reconciliation",
               entry="testing/phase_b/conditional_edit.js", launcher="testing/phase_b/conditional_trial.py",
               parameters={"prepare": "physical ID, paired block, fixture, key count, contenders, rate, window and VUs"})


def status(host, engine, arm, workload):
    if host == "quarkus-pgpool" and engine != "postgresql":
        return "inapplicable: PgPool implements the PostgreSQL protocol"
    if host == "jooq" and engine not in JOOQ_ENGINES:
        return "comparison requires a jOOQ edition that includes this dialect"
    if arm != "A":
        return "await published frozen dependency and real adapter/direct integration"
    if workload.startswith(("ai-W0", "ai-W1")):
        return "generation uses no application-owned SQL. Qualify the streaming or buffered launcher separately."
    if host == "quarkus-orm" and workload.startswith("collections-"):
        return "Quarkus 3.40.2 and 4.0.1 passed native gateway commit, rollback, composite bookmark and fetch checks. The load launcher requires qualification."
    if host == "quarkus-orm" and not workload.startswith("collections-"):
        return "native Quarkus ORM currently hosts Collections only"
    if host in (*BLOCKING, "spring-r2dbc") and workload in SOCIAL_GATEWAY_CASES:
        return "attach the packaged social gateway receipt for this caller and engine. The workload launcher needs separate evidence."
    if host in DIRECT_ORM:
        return "direct native store wired. Attach the engine, actual caller and gateway feature evidence for this build."
    if host == "spring-jpa" and workload.startswith("collections-"):
        return "current blocking shelf store calls EntityManager directly"
    if host in ("quarkus-pgpool", "quarkus-orm"):
        return "client source compiles with Vert.x 5; released Quarkus extension fails shared-pin augmentation"
    if host in ("hibernate-stage", "hibernate-mutiny"):
        return "native session transactions verified on this engine. Attach gateway evidence for service SQL forwarding. Entity mapping and workload execution require separate evidence."
    if host == "micronaut" and engine == "postgresql":
        return "native generated reads and SPI rollback verified over TLS; per-workload forwarding trace outstanding"
    if host == "jooq":
        return "attach native jOOQ gateway, transaction and physical driver evidence for this engine and build"
    if host == "micronaut":
        return "configured native Micronaut provider supports PostgreSQL; other engines require a port"
    if engine != "postgresql":
        return "native whole-service SQL, mapping and gateway qualification pending"
    return "native application path requires frozen-build gateway and driver evidence"
