"""Generate migrations, an isolated deterministic social graph, and SQL acceptance probes. No database is opened."""
import argparse
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import tempfile
from uuid import NAMESPACE_URL, UUID, uuid5

from catalog import ENGINES, ROLES, ROOT
from schema import AVATAR, asset_sql, encoded_uuid, write_migrations
from portable import model as collections_model, uuid_text

SCALES = {"sample": 4, "community": 800, "archive": 8000}
ASSETS = ROOT / "testing/performance/k6/workloads"
PREVIEW = str(uuid5(NAMESPACE_URL, "tweebyte-benchmark-media:image-upload-source"))
DOWNLOAD = str(uuid5(NAMESPACE_URL, "tweebyte-benchmark-media:file-download"))
TABLES = {
    "user": ("media_assets", "users"),
    "tweet": ("tweets", "hashtags", "mentions", "tweet_hashtag", "reading_shelf", "shelf_entry"),
    "interaction": ("follows", "likes", "replies", "retweets"),
}
COLS = {
    "users": "id,user_name,email,biography,password,is_private,birth_date,created_at,profile_picture_id",
    "tweets": "id,user_id,version,content,created_at,media_ids", "hashtags": "id,text",
    "mentions": "id,user_id,text,tweet_id", "tweet_hashtag": "tweet_id,hashtag_id",
    "reading_shelf": "id,owner_id,parent_id,title,revision", "shelf_entry": "shelf_id,tweet_id,slot",
    "follows": "id,follower_id,followed_id,status,created_at",
    "likes": "id,user_id,likeable_id,likeable_type,created_at",
    "replies": "id,tweet_id,user_id,content,created_at,media_ids",
    "retweets": "id,original_tweet_id,retweeter_id,content,created_at,media_ids",
}
STAMP = "2026-01-02 03:04:05"
# Keep the enriched tweet in the measured feed even on engines with a different native UUID sort order.
SOCIAL_TWEET_STAMP = "2026-01-02 03:04:06"


def download_data():
    # The canonical workload owns the payload generator. Importing it performs no I/O against a service.
    spec = importlib.util.spec_from_file_location("file_download_fixture", ASSETS / "blockio-file-download/prepare.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._payload()


def sql_text(text):
    return "'" + text.replace("'", "''") + "'"


def literal(engine, column, value):
    if value is None:
        return "NULL"
    if column == "media_ids":
        if engine == "postgresql":
            return "ARRAY[" + ",".join(sql_text(i) for i in value) + "]::uuid[]"
        return sql_text(json.dumps(value, separators=(",", ":")))
    if column == "id" or column.endswith("_id"):
        return encoded_uuid(engine, value)
    if column == "is_private":
        return "0" if engine == "sqlserver" else "FALSE"
    if column == "created_at" and engine in ("postgresql", "oracle"):
        return "TIMESTAMP " + sql_text(value)
    if column == "birth_date" and engine in ("postgresql", "oracle"):
        return "DATE " + sql_text(value)
    return sql_text(value) if isinstance(value, str) else str(value)


def initial_tweet_content(number, owners):
    return f"Native search item {number} #topic{number} @reader{number % owners + 1}"


def rows(role, owners, writers):
    if role == "user":
        for i in range(owners + 1):
            for kind, prefix in ((1, "reader"), (8, "writer")):
                name = f"{prefix}{i}"
                yield "users", (uuid_text(kind, i), name, f"{name}@example.invalid", "Synthetic profile",
                                "!fixture-no-login", False, "2000-01-01", STAMP, AVATAR)
    if role == "tweet":
        for table, records in collections_model(owners, writers):
            for row in records:
                if table == "tweets":
                    n = int(row[0][-12:])
                    row = (row[0], uuid_text(1, (n - 1) // 256 + 1), 0, row[1], STAMP, None)
                yield table, row
        for n in range(1, owners + 1):
            owner, tweet, tag = uuid_text(1, n), uuid_text(6, n), uuid_text(7, n)
            mentioned = n % owners + 1
            yield "tweets", (tweet, owner, 0, initial_tweet_content(n, owners), SOCIAL_TWEET_STAMP, [PREVIEW])
            yield "hashtags", (tag, "topic" + str(n))
            yield "tweet_hashtag", (tweet, tag)
            yield "mentions", (uuid_text(9, n), uuid_text(1, mentioned), "reader" + str(mentioned), tweet)
    if role == "interaction":
        for n in range(1, owners + 1):
            owner, other, tweet = uuid_text(1, n), uuid_text(1, n % owners + 1), uuid_text(6, n)
            yield "follows", (uuid_text(2, n), owner, other, "ACCEPTED", STAMP)
            yield "likes", (uuid_text(3, n), other, tweet, "TWEET", STAMP)
            yield "replies", (uuid_text(4, n), tweet, other, "Synthetic reply", STAMP, [PREVIEW])
            yield "retweets", (uuid_text(5, n), tweet, other, "Synthetic quote", STAMP, [PREVIEW])


def stream_hash(path):
    with path.open("rb") as stream:
        return sha256_stream(stream)


def sha256_stream(stream):
    digest = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def workload_inputs(dest, owners):
    inputs = dest / "inputs"
    inputs.mkdir()
    with (inputs / "users.csv").open("w") as users, (inputs / "follow-cohort.csv").open("w") as cohort, \
         (inputs / "updates.csv").open("w") as updates, (inputs / "tweet-keys.txt").open("w") as tweets, \
         (inputs / "user-keys.txt").open("w") as keys:
        users.write("id\n")
        cohort.write("id\n")
        updates.write("user_id,tweet_id,content\n")
        for n in range(1, owners + 1):
            uid, tweet = uuid_text(1, n), uuid_text(6, n)
            users.write(uid + "\n")
            keys.write(uid + "\n")
            cohort.write(uuid_text(8, n) + "\n")
            tweets.write(tweet + "\n")
            updates.write(f"{uid},{tweet},Edited graph #edited{n} #shared @reader{n} @reader{(n + 1) % owners + 1}\n")
            updates.write(f"{uid},{tweet},Restored graph #topic{n} @reader{n % owners + 1}\n")
    (inputs / "search.csv").write_text("searchTerm\nNative search\n#topic1\nabsent-token\n")


def sql_checks(engine, role, counts, token):
    fence = f"fixture_id='{token}' AND service_role='{role}'"
    checks = {"identity": f"(SELECT COUNT(*) FROM tweebyte_fixture WHERE {fence})=1"}
    checks.update({f"{table}-count": f"(SELECT COUNT(*) FROM {table})={count}" for table, count in counts.items()})
    uid = lambda kind, n: encoded_uuid(engine, uuid_text(kind, n))
    if role == "user":
        checks["user-avatar"] = (f"(SELECT COUNT(*) FROM users u JOIN media_assets a ON a.id=u.profile_picture_id "
                                 f"WHERE u.id={uid(1, 1)} AND a.checksum=1779100626)=1")
        length = {"oracle": "DBMS_LOB.GETLENGTH(data)", "sqlserver": "DATALENGTH(data)"}.get(engine, "OCTET_LENGTH(data)")
        checks["download-bytes"] = (f"(SELECT COUNT(*) FROM media_assets WHERE id={encoded_uuid(engine, DOWNLOAD)} "
                                    f"AND size_bytes=262144 AND {length}=262144)=1")
    if role == "tweet":
        checks["tweet-media-references"] = f"(SELECT COUNT(*) FROM tweet_media_references WHERE media_id='{PREVIEW}')=1"
        checks["tweet-relations"] = (f"(SELECT COUNT(*) FROM tweets t JOIN mentions m ON m.tweet_id=t.id "
            f"JOIN tweet_hashtag th ON th.tweet_id=t.id JOIN hashtags h ON h.id=th.hashtag_id "
            f"WHERE t.id={uid(6, 1)} AND t.user_id={uid(1, 1)} AND t.version=0 AND h.text='topic1' "
            f"AND m.user_id={uid(1, 2)} AND m.text='reader2')=1")
        checks["feed-enriched-root"] = (f"EXISTS (SELECT 1 FROM tweets t WHERE t.id={uid(6, 1)} "
            f"AND NOT EXISTS (SELECT 1 FROM tweets peer WHERE peer.user_id=t.user_id AND peer.id<>t.id "
            f"AND peer.created_at>=t.created_at))")
        checks["bookmark-edges"] = ("(SELECT COUNT(*) FROM shelf_entry e JOIN reading_shelf s ON s.id=e.shelf_id "
                                    f"JOIN tweets t ON t.id=e.tweet_id WHERE s.revision=0)={counts['shelf_entry']}")
    if role == "interaction":
        for source in ("reply", "retweet"):
            checks[source + "-media-references"] = f"(SELECT COUNT(*) FROM {source}_media_references WHERE media_id='{PREVIEW}')=1"
        checks["follow-owner"] = (f"(SELECT COUNT(*) FROM follows WHERE follower_id={uid(1, 1)} "
                                  f"AND followed_id={uid(1, 2)} AND status='ACCEPTED')=1")
        checks["interaction-targets"] = (f"(SELECT COUNT(*) FROM likes l JOIN replies r ON r.tweet_id=l.likeable_id "
            f"JOIN retweets q ON q.original_tweet_id=r.tweet_id WHERE l.user_id=r.user_id "
            f"AND q.retweeter_id=l.user_id AND l.likeable_id={uid(6, 1)} AND l.likeable_type='TWEET')=1")
    dual = " FROM dual" if engine == "oracle" else ""
    return {key: f"SELECT CASE WHEN {predicate} THEN 'ok:{key}' ELSE 'failed:{key}' END{dual};"
            for key, predicate in checks.items()}


def generate(engine, scale, writers, token, dest):
    owners = SCALES[scale]
    if writers < 1:
        raise ValueError("writers must be positive")
    token = str(UUID(str(token)))
    dest = dest.resolve()
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "bundle"
        write_migrations(engine, stage)
        logical = sha256()
        def record_logical(value):
            logical.update((json.dumps(value, separators=(",", ":"), sort_keys=True) + "\n").encode())
        specs = {}
        for role in ROLES:
            folder = stage / role
            counts = {table: 0 for table in TABLES[role]}
            identity = ("CREATE TABLE tweebyte_fixture (slot integer PRIMARY KEY CHECK (slot=1), "
                        "fixture_id varchar(36) NOT NULL, service_role varchar(16) NOT NULL);\n"
                        f"INSERT INTO tweebyte_fixture VALUES (1,'{token}','{role}');\n")
            (folder / "identity.sql").write_text(identity)
            with (folder / "seed.sql").open("w") as out:
                if role == "user":
                    for aid, mime, data in ((PREVIEW, "image/jpeg", (ASSETS / "cpu-image-preview/synthetic-256.jpg").read_bytes()),
                                            (DOWNLOAD, "text/plain", download_data())):
                        out.write(asset_sql(engine, aid, mime, data, STAMP))
                        record_logical([role, "media_assets", aid, mime, STAMP, sha256(data).hexdigest()])
                    counts["media_assets"] = 3  # Includes the application's permanent avatar.
                for table, record in rows(role, owners, writers):
                    record_logical([role, table, record])
                    columns = COLS[table]
                    values = ",".join(literal(engine, c, value) for c, value in zip(columns.split(","), record, strict=True))
                    out.write(f"INSERT INTO {table} ({columns}) VALUES ({values});\n")
                    counts[table] += 1
            guarded = f"EXISTS (SELECT 1 FROM tweebyte_fixture WHERE slot=1 AND fixture_id='{token}' AND service_role='{role}')"
            with (folder / "reset.sql").open("w") as reset:
                if role == "tweet":
                    reset.write(f"UPDATE reading_shelf SET parent_id=NULL WHERE {guarded};\n")
                if role == "user":
                    reset.write(f"UPDATE media_assets SET source_media_id=NULL WHERE source_media_id IS NOT NULL AND {guarded};\n")
                for table in reversed(TABLES[role]):
                    extra = f" AND id<>{encoded_uuid(engine, AVATAR)}" if table == "media_assets" else ""
                    reset.write(f"DELETE FROM {table} WHERE {guarded}{extra};\n")
            checks = sql_checks(engine, role, counts, token)
            (folder / "verify.sql").write_text("\n".join(checks.values()) + "\n")
            specs[role] = {"tables": counts, "probes": sorted(checks)}
        workload_inputs(stage, owners)
        files = {str(f.relative_to(stage)): stream_hash(f) for f in sorted(stage.rglob("*")) if f.is_file()}
        record_logical({name: digest for name, digest in files.items() if name.startswith("inputs/")})
        manifest = {"format": 2, "fixture_id": token, "engine": engine, "scale": scale, "logical_seed_sha256": logical.hexdigest(),
                    "owners": owners, "writers": writers, "roles": specs, "sha256": files}
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        stage.rename(dest)
    return manifest


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", choices=ENGINES, required=True)
    cli.add_argument("--scale", choices=SCALES, default="sample")
    cli.add_argument("--writers", type=int, default=64)
    cli.add_argument("--fixture-id", type=UUID, required=True)
    cli.add_argument("--out", type=Path, required=True)
    a = cli.parse_args()
    generate(a.engine, a.scale, a.writers, a.fixture_id, a.out)
