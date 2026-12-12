"""Read the independent, engine-ordered expectations from the three service-owned primary schemas."""
from collections import Counter
import csv
from functools import partial
from uuid import UUID

from catalog import ROLES
from edit_graph import verify_primary_fixture
from fixture import uuid_text
from db_client import execute
from db_dataset import key_sql
from db_witness import client_environment
from schema import encoded_uuid

PROFILE = "authenticated-profile-read"
FEED = "ordered-feed-page"
PAGE_SIZE = 10
PAGE_COUNT = {PROFILE: 1, FEED: 2}


def cohort(fixture, owners, count):
    if not 1 <= count <= owners:
        raise ValueError("the read cohort must fit the seeded owners")
    with (fixture / "inputs/users.csv").open(newline="") as stream:
        rows = csv.DictReader(stream)
        keys = []
        for n in range(1, count + 1):
            owner = uuid_text(1, n)
            if next(rows, {}).get("id") != owner:
                raise ValueError("the selected owner is absent from the seeded user list")
            keys.append({"owner": owner, "peer": uuid_text(1, n % owners + 1), "handle": f"reader{n}"})
    return keys


def vendor_query(engine, settings):
    if set(settings) != set(ROLES):
        raise ValueError("supply native primary client settings for user, tweet and interaction")
    clients = {role: partial(execute, engine, environ=client_environment(engine, settings[role])) for role in ROLES}
    return lambda role, sql: clients[role](sql)


def uuid_rows(raw):
    return [str(UUID(row.strip())) for row in raw.splitlines() if row.strip()]


def feed_relations(engine, in_page, posts, query):
    joins = (("hashtags", "tweet_hashtag th JOIN hashtags h ON th.hashtag_id=h.id", "th.tweet_id", ("h.id",), "h.text"),
             ("mentions", "mentions m", "m.tweet_id", ("m.id", "m.user_id"), "m.text"))
    for field, table, root, identifiers, text in joins:
        # Vendor clients print one string per row. Each UUID occupies exactly 32 hex characters.
        columns = [key_sql(engine, column) for column in (root, *identifiers)] + [text, "'|#'"]
        projection = ("CONCAT(" + ",".join(columns) + ")" if engine in ("mysql", "mariadb", "sqlserver")
                      else "||".join(columns))
        raw = query("tweet", f"SELECT {projection} FROM {table} WHERE {root} IN ({in_page});")
        for post in posts.values():
            post[field] = []
        seen = set()
        for line in raw.splitlines():
            row = line.rstrip()
            if not row:
                continue
            if not row.endswith("|#"):
                raise ValueError(f"incomplete {field} relation in the primary SQL projection")
            row = row[:-2]
            width = 32 * (1 + len(identifiers))
            root_id, *ids = [str(UUID(hex=row[i:i+32])) for i in range(0, width, 32)]
            identity = (root_id, ids[0]) if field == "hashtags" else ids[0]
            if root_id not in posts or identity in seen or not row[width:]:
                raise ValueError(f"invalid or duplicate {field} relation in the primary SQL projection")
            seen.add(identity)
            item = {"id": ids[0], "text": row[width:]}
            if field == "mentions":
                item["user_id"] = ids[1]
            posts[root_id][field].append(item)
        for post in posts.values():
            post[field].sort(key=lambda row: row["id"])


def snapshot(engine, fixture_id, workload, keys, query):
    for role in ROLES:
        verify_primary_fixture(engine, fixture_id, role, partial(query, role))
    expected = []
    limit = PAGE_SIZE * PAGE_COUNT[workload]
    for key in keys:
        owner = encoded_uuid(engine, key["owner"])
        handle = query("user", f"SELECT user_name FROM users WHERE id={owner};").strip()
        followed = uuid_rows(query("interaction", f"SELECT {key_sql(engine, 'followed_id')} FROM follows "
                                   f"WHERE follower_id={owner} AND status='ACCEPTED';"))
        if handle != key["handle"] or followed != [key["peer"]]:
            raise ValueError("the selected profile or its accepted follow differs from the seeded cohort")
        followers = int(query("interaction", f"SELECT COUNT(*) FROM follows WHERE followed_id={owner} AND status='ACCEPTED';"))
        if followers != 1:
            raise ValueError("the selected profile has a different follower count from the seeded cohort")
        author = key["owner"] if workload == PROFILE else followed[0]
        author_sql = encoded_uuid(engine, author)
        ids = uuid_rows(query("tweet", f"SELECT {key_sql(engine, 'p.id')} FROM (SELECT id, ROW_NUMBER() "
                              f"OVER (ORDER BY created_at DESC,id DESC) AS position_in_page FROM tweets "
                              f"WHERE user_id={author_sql}) p WHERE p.position_in_page<={limit} ORDER BY p.position_in_page;"))
        if len(set(ids)) != limit or len(ids) != limit:
            raise ValueError("independent SQL did not return the expected full, distinct pages")
        in_page = ",".join(encoded_uuid(engine, value) for value in ids)
        posts = {value: {"id": value} for value in ids}
        if workload == FEED:
            feed_relations(engine, in_page, posts, query)
            if not any(post["hashtags"] and post["mentions"] for post in posts.values()):
                raise ValueError("the selected feed must include a committed tweet with both a hashtag and a mention")
        for field, table, column, predicate in (("likes_count", "likes", "likeable_id", " AND likeable_type='TWEET'"),
                                                ("replies_count", "replies", "tweet_id", ""),
                                                ("retweets_count", "retweets", "original_tweet_id", "")):
            rows = query("interaction", f"SELECT {key_sql(engine, column)} FROM {table} WHERE {column} IN ({in_page}){predicate};")
            counts = Counter(uuid_rows(rows))
            if counts.keys() - posts.keys():
                raise ValueError("independent SQL returned an interaction outside the selected page")
            for value, post in posts.items():
                post[field] = counts[value]
        ordered = list(posts.values())
        expected.append({"owner": key["owner"], "handle": handle, "author": author, "following": len(followed),
                         "followers": followers, "pages": [ordered[i:i + PAGE_SIZE] for i in range(0, limit, PAGE_SIZE)]})
    return expected
