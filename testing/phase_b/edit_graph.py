"""Reconcile a committed synthetic edit against the primary using service-owned tables."""
import re
from uuid import UUID

from fixture import sql_text, uuid_text
from schema import encoded_uuid


def exact_text(engine, column, value):
    literal = sql_text(value)
    if engine in ("mariadb", "mysql"):
        return f"BINARY {column}=BINARY {literal}"
    if engine == "sqlserver":
        return f"{column} COLLATE Latin1_General_100_BIN2={literal} AND DATALENGTH({column})=DATALENGTH(CAST({literal} AS nvarchar(max)))"
    return f"{column}={literal}"


def graph_match(engine, owner, tweet, version, content):
    tid = encoded_uuid(engine, str(UUID(tweet)))
    uid = encoded_uuid(engine, str(UUID(owner)))
    if type(version) is not int or version < 0:
        raise ValueError("invalid expected tweet revision")
    tags = sorted(set(re.findall(r"#([a-z0-9_]+)", content)))
    mentions = sorted(set(re.findall(r"@([A-Za-z0-9_]+)", content)))
    if any(not re.fullmatch(r"reader[0-9]+", name) for name in mentions):
        raise ValueError("edit fixture contains an unknown mention")
    required = [
        f"(SELECT COUNT(*) FROM tweets t WHERE t.id={tid} AND t.user_id={uid} AND t.version={version} AND {exact_text(engine, 't.content', content)})=1",
        f"(SELECT COUNT(*) FROM tweet_hashtag WHERE tweet_id={tid})={len(tags)}",
        f"(SELECT COUNT(*) FROM mentions WHERE tweet_id={tid})={len(mentions)}",
    ]
    for tag in tags:
        required.append(f"(SELECT COUNT(*) FROM tweet_hashtag th JOIN hashtags h ON th.hashtag_id=h.id "
                        f"WHERE th.tweet_id={tid} AND {exact_text(engine, 'h.text', tag)})=1")
    for name in mentions:
        target = encoded_uuid(engine, uuid_text(1, int(name.removeprefix("reader"))))
        required.append(f"(SELECT COUNT(*) FROM mentions m WHERE m.tweet_id={tid} AND m.user_id={target} "
                        f"AND {exact_text(engine, 'm.text', name)})=1")
    return " AND ".join(required)


def verify_primary_fixture(engine, fixture_id, role, query):
    if role not in ("user", "tweet", "interaction"):
        raise ValueError("unrecognized fixture role")
    primary = {
        "postgresql": "NOT pg_is_in_recovery() AND current_setting('transaction_read_only')='off'",
        "mysql": "@@global.read_only=0", "mariadb": "@@global.read_only=0",
        "oracle": "SYS_CONTEXT('USERENV','DATABASE_ROLE')='PRIMARY'",
        "sqlserver": "COALESCE(sys.fn_hadr_is_primary_replica(DB_NAME()),1)=1 AND DATABASEPROPERTYEX(DB_NAME(),'Updateability')='READ_WRITE'",
    }[engine]
    dual = " FROM dual" if engine == "oracle" else ""
    fence = f"(SELECT COUNT(*) FROM tweebyte_fixture WHERE slot=1 AND fixture_id='{UUID(fixture_id)}' AND service_role='{role}')=1"
    if query(f"SELECT CASE WHEN {fence} AND {primary} THEN 1 ELSE 0 END{dual};").strip() != "1":
        raise ValueError(f"independent SQL did not reach the tagged {role} fixture on its primary")


def verify_graphs(engine, fixture_id, states, query):
    verify_primary_fixture(engine, fixture_id, "tweet", query)
    dual = " FROM dual" if engine == "oracle" else ""
    for start in range(0, len(states), 16):
        batch = states[start:start + 16]
        checks = []
        expected = set()
        for owner, tweet, version, content in batch:
            predicate = graph_match(engine, owner, tweet, version, content)
            checks.append(f"SELECT CASE WHEN {predicate} THEN 'ok:{tweet}' ELSE 'mismatch:{tweet}' END AS result{dual}")
            expected.add("ok:" + tweet)
        actual = [line.strip() for line in query(" UNION ALL\n".join(checks) + ";").splitlines() if line.strip()]
        if len(expected) != len(batch) or len(actual) != len(batch) or set(actual) != expected:
            missing = sorted(expected - set(actual))
            raise ValueError(f"committed tweet, owner, revision, hashtag or mention differs for {missing}")
    return len(states)
