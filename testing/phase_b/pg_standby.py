"""Verify physical PostgreSQL replay and service-owned data on a disposable whole-application primary and standby."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import partial
from ipaddress import ip_network
import os
import re
import secrets
import subprocess
import time
from uuid import UUID

from catalog import ROLES, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_gateway_collections import docker, expect, http, launch, mount, store_log
from pg_route_probe import probe, psql
from register import file_sha


STATEMENT = re.compile(r"^tb-route tweebyte-(user|tweet|interaction)-(primary|standby) tb_(\w+) \[\d+@([^\]]+)\] LOG:\s+"
                       r"(?:execute [^:]+|statement):\s*(.*)", re.I)


def wait_value(database, sql, expected, seconds):
    until = time.monotonic() + seconds
    while database.sql(sql) != expected:
        if time.monotonic() >= until:
            raise ValueError(f"PostgreSQL did not reach {expected!r} for {sql}")
        time.sleep(0.1)


def start_standby(stack, primary, edge, dest, synchronous=False):
    subnet = docker("network", "inspect", "-f", "{{(index .IPAM.Config 0).Subnet}}", edge.network)
    subnet = str(ip_network(subnet, strict=True))
    password = secrets.token_hex(24)
    env = {**os.environ, "COLLECTION_REPL_PASSWORD": password}
    docker("exec", "-i", "-e", "COLLECTION_REPL_PASSWORD", primary.container, "psql", "-Xq", "-v", "ON_ERROR_STOP=1",
           "-U", "postgres", "-d", "postgres", env=env,
           data="\\getenv pass COLLECTION_REPL_PASSWORD\nCREATE ROLE tb_replay WITH REPLICATION LOGIN PASSWORD :'pass';\n")
    docker("exec", "-i", "-u", "postgres", primary.container, "sh", "-ec", 'cat >> "$PGDATA/pg_hba.conf"',
           data=f"\nhostssl replication tb_replay {subnet} scram-sha-256\n")
    primary.sql("SELECT pg_reload_conf();")
    if synchronous:
        # Persist the log format before base backup. Only synthetic service databases trace SQL.
        primary.sql("ALTER SYSTEM SET log_line_prefix = 'tb-route %a %d [%p@%h] ';")
        for role in ROLES:
            primary.sql(f"ALTER DATABASE tb_{role} SET log_statement = 'all';")
            primary.sql(f"ALTER DATABASE tb_{role} SET log_parameter_max_length = 0;")
        primary.sql("SELECT pg_reload_conf();")
    path = ROOT / "deployment/collections/pg-standby.sh"
    options = ["--memory", f"{primary.memory_mib}m", *mount(path, "/bootstrap.sh"), *mount(edge.tls / "ca.crt", "/tls/ca.crt"),
               *mount(edge.tls / "postgres-standby.key", "/tls/standby.key"), *mount(edge.tls / "postgres-standby.crt", "/tls/standby.crt"),
               "-e", "PGDATA=/var/lib/postgresql/data/node", "-e", "PGSSLMODE=verify-full", "-e", "PGSSLROOTCERT=/tls/ca.crt",
               "-e", "TWEEBYTE_PRIMARY_HOST=user-service-db", "-e", "TWEEBYTE_REPLICATION_USER=tb_replay",
               "-e", "TWEEBYTE_STANDBY_NAME=tweebyte_standby", "-e", "TWEEBYTE_BACKUP_CHECKPOINT=fast", "-e", "COLLECTION_REPL_PASSWORD"]
    for role in ROLES:
        options += ["--network-alias", role + "-service-standby"]
    if synchronous:
        options += ["-e", "TWEEBYTE_VERIFY_READER_IDENTITY=1"]
    cid = launch(stack, edge.network, "db-standby", IMAGES["postgresql"], options,
                 ["sh", "-ec", "install -o postgres -g postgres -m 0600 /tls/standby.key /tmp/tweebyte.key && "
                  "install -o postgres -g postgres -m 0644 /tls/standby.crt /tmp/tweebyte.crt && exec sh /bootstrap.sh"], env)
    stack.callback(store_log, cid, dest / "postgres-standby.log")
    standby = Server("postgresql", primary.memory_mib)
    standby.container = cid
    standby.password = password
    until = time.monotonic() + 120
    while True:
        try:
            if standby.sql("SELECT pg_is_in_recovery(), current_setting('transaction_read_only');") == "t|on":
                break
        except RuntimeError:
            pass
        if docker("inspect", "-f", "{{.State.Running}}", cid) != "true" or time.monotonic() > until:
            raise ValueError("the PostgreSQL standby did not enter read-only recovery. See postgres-standby.log")
        time.sleep(0.5)
    if synchronous:
        primary.sql("ALTER SYSTEM SET synchronous_standby_names = 'tweebyte_standby';")
        primary.sql("SELECT pg_reload_conf();")
        wait_value(primary, "SELECT state||'|'||sync_state FROM pg_stat_replication WHERE application_name='tweebyte_standby';",
                   "streaming|sync", 60)
        # The independent fixture writer also needs a replayed commit before a subsequent website call.
        for role in ROLES:
            primary.sql(f"ALTER DATABASE tb_{role} SET synchronous_commit = 'remote_apply';")
    return standby


def application_sessions(standby):
    rows = standby.sql("SELECT datname, sessions, numbackends FROM pg_stat_database "
                       "WHERE datname IN ('tb_user','tb_tweet','tb_interaction') ORDER BY datname;")
    result = {}
    for line in rows.splitlines():
        db, sessions, active = line.split("|")
        result[db] = {"sessions": int(sessions), "active": int(active)}
    if set(result) != {"tb_" + r for r in ROLES}:
        raise ValueError("one or more service databases are absent from standby statistics")
    return result


def replay(primary, standby):
    lsn = primary.sql("SELECT pg_current_wal_flush_lsn();")
    if not re.fullmatch(r"[0-9A-F]+/[0-9A-F]+", lsn):
        raise ValueError("the primary returned an invalid WAL position")
    until = time.monotonic() + 60
    observations = []
    while True:
        row = standby.sql(f"SELECT pg_last_wal_replay_lsn(), GREATEST(pg_wal_lsn_diff('{lsn}', pg_last_wal_replay_lsn()),0);")
        applied, lag = row.split("|")
        observed = {"replay_lsn": applied or None, "bytes_to_fence": int(lag) if applied else None}
        if not observations or observations[-1] != observed:
            observations.append(observed)
        if applied and lag == "0":
            break
        if time.monotonic() > until:
            raise ValueError(f"the standby did not replay {lsn}, last observed {applied}")
        time.sleep(0.25)
    stream = primary.sql("SELECT r.state, s.ssl, s.version FROM pg_stat_replication r JOIN pg_stat_ssl s USING(pid) "
                         "WHERE r.usename='tb_replay' AND r.application_name='tweebyte_standby';").split("|")
    if len(stream) != 3 or stream[:2] != ["streaming", "t"] or not stream[2].startswith("TLS"):
        raise ValueError("the named replication connection did not use an encrypted streaming session")
    return {"primary_flush_lsn": lsn, "standby_replay_lsn": applied, "remaining_bytes": int(lag),
            "observations": observations, "replication_tls": stream[2]}


def fingerprints(db, role, tables):
    parts = []
    for table in sorted(tables):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", table):
            raise ValueError("unexpected service-owned SQL table name")
        parts.append(f"""SELECT '{table}' AS relation, COUNT(*) AS rows,
                         encode(sha256(convert_to(COALESCE(string_agg(h,'' ORDER BY h),''),'UTF8')),'hex') AS digest
                         FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') h FROM public."{table}" t) AS hashes""")
    rows = db.sql(" UNION ALL ".join(parts) + " ORDER BY relation;", role)
    result = {}
    for line in rows.splitlines():
        name, count, checksum = line.split("|")
        if not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise ValueError("invalid row fingerprint")
        result[name] = {"rows": int(count), "row_set_sha256": checksum}
    if set(result) != set(tables):
        raise ValueError("the standby verification query did not cover all service tables")
    return result


def verify_passive(primary, standby, initial):
    final = application_sessions(standby)
    if any(initial[k] != {"active": 0, "sessions": 0} or v != initial[k] for k, v in final.items()):
        raise ValueError("a passive standby served an application database connection during the website checks")
    return verify_data(primary, standby, initial, final)


def verify_data(primary, standby, initial, final):
    if primary.sql("SELECT pg_is_in_recovery();") != "f" or standby.sql("SELECT pg_is_in_recovery();") != "t":
        raise ValueError("the two databases did not have distinct primary and recovery roles")
    identity = primary.sql("SELECT system_identifier FROM pg_control_system();")
    if identity != standby.sql("SELECT system_identifier FROM pg_control_system();") or primary.container == standby.container:
        raise ValueError("the standby does not belong to this primary or the two processes are identical")
    result = {"primary_container": primary.container, "standby_container": standby.container, "system_identifier": identity,
              "standby_image": IMAGES["postgresql"], "standby_version": standby.sql(VERSION["postgresql"]),
              "standby_service_sessions_before": initial, "standby_service_sessions_after": final,
              "replay": replay(primary, standby), "data": {}}
    tables_sql = "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename;"
    for role in ROLES:
        tables = primary.sql(tables_sql, role).splitlines()
        if not tables or tables != standby.sql(tables_sql, role).splitlines():
            raise ValueError(role + " table inventory differs on the standby")
        result["data"][role] = fingerprints(primary, role, tables)
        if result["data"][role] != fingerprints(standby, role, tables):
            raise ValueError(role + " independently observed committed rows differ after replay")
    return result


def logged_statements(lines):
    record = None
    sql = []
    for line in lines:
        if record and line[:1].isspace():
            sql.append(line.strip())
            continue
        if record:
            yield (*record.groups()[:4], " ".join(sql).strip().lower())
        record = STATEMENT.match(line)
        if record:
            sql = [record[5]]
    if record:
        yield (*record.groups()[:4], " ".join(sql).strip().lower())


def website_statements(lines, route, tables, instances):
    observed = {role: {"reads": 0, "writes": 0, "read_tables": set(), "write_tables": set(),
                       "by_instance": dict.fromkeys(instances[role].values(), 0),
                       "read_only_begins": dict.fromkeys(instances[role].values(), 0)} for role in ROLES}
    relation = re.compile(r'\b(?:from|join|into|update)\s+(?:"?\w+"?\.)?"?(\w+)"?', re.I)
    for role, tagged_route, database, client, sql in logged_statements(lines):
        if role != database or tagged_route != route or client not in instances[role]:
            raise ValueError(f"{role} {tagged_route} application connection reached {database} on {route}")
        write = re.match(r"(insert|update|delete|merge|truncate)\b", sql)
        if route == "standby":
            if write or re.search(r"\b(?:insert into|delete from|update\s+[\w.\"]+\s+set|for (?:no key update|update|key share|share))\b", sql):
                raise ValueError("the application sent a write or row lock to the standby")
            if sql.startswith("begin"):
                if "read only" not in sql:
                    raise ValueError("a reader began a transaction without READ ONLY")
                observed[role]["read_only_begins"][instances[role][client]] += 1
            elif sql and not re.match(r"(select|with|show|commit|rollback|set)\b", sql):
                if not (sql.startswith("do $$ begin") and "pg_is_in_recovery()" in sql and "current_setting('cluster_name')" in sql):
                    raise ValueError("unknown application statement on the standby: " + sql.split()[0])
        if not write and not re.match(r"(?:select|with)\b", sql):
            continue
        affected = {name.lower() for name in relation.findall(sql)} & tables[role]
        if affected:
            kind = "write" if write else "read"
            observed[role][kind + "s"] += 1
            observed[role][kind + "_tables"].update(affected)
            observed[role]["by_instance"][instances[role][client]] += 1
    for role, counts in observed.items():
        if (route == "standby" and (not counts["reads"] or not all(counts["read_only_begins"].values()))
                or not counts["writes"] and route == "primary"
                or not all(counts["by_instance"].values())):
            raise ValueError(f"no application-owned {'read' if route == 'standby' else 'write'} for {role} on {route}: {counts}")
        for key in ("read_tables", "write_tables"):
            counts[key] = sorted(counts[key])
    return observed


def replayed_edit(primary, standby, edge):
    owner = edge.ids["owner"]
    base = edge.edge + "/tweet-service/tweets/"
    token = edge.tokens["owner"]
    initial = "Replica visibility before edit"
    edited = "Replica visibility after edit"
    created = expect(http(base + owner, "POST", token, {"content": initial}, edge.trust), 200)
    tweet = str(UUID(created["id"]))
    sql = f"SELECT version,content FROM tweets WHERE id='{tweet}'"
    if standby.sql(sql, "tweet") != "0|" + initial:
        raise ValueError("a successful website create did not reach the standby before the response")
    url = base + owner + "/" + tweet
    with ThreadPoolExecutor(max_workers=1) as pool:
        standby.sql("SELECT pg_wal_replay_pause();")
        try:
            wait_value(standby, "SELECT pg_get_wal_replay_pause_state();", "paused", 5)
            pending = pool.submit(http, url, "PUT", token, {"content": edited, "revision": 0}, edge.trust)
            until = time.monotonic() + 6
            while primary.sql("SELECT count(*) FROM pg_stat_activity WHERE application_name='tweebyte-tweet-primary' "
                              "AND datname='tb_tweet' AND wait_event='SyncRep';") == "0":
                if pending.done() or time.monotonic() >= until:
                    raise ValueError("the gateway edit did not wait for synchronous replication on its application connection")
                time.sleep(0.05)
            old = standby.sql(sql, "tweet")
            lag = int(primary.sql("SELECT pg_wal_lsn_diff(pg_current_wal_flush_lsn(), replay_lsn)::bigint FROM pg_stat_replication "
                                  "WHERE application_name='tweebyte_standby' AND sync_state='sync';"))
            if old != "0|" + initial or lag <= 0 or pending.done():
                raise ValueError("paused replay did not hold the old revision and the unacknowledged website edit")
        finally:
            standby.sql("SELECT pg_wal_replay_resume();")
        expect(pending.result(), 200)
    observed = expect(http(base + tweet, token=token, context=edge.trust), 200)
    if (observed.get("revision") != 1 or observed.get("content") != edited
            or any(db.sql(sql, "tweet") != "1|" + edited for db in (primary, standby))):
        raise ValueError("the first post-commit website read or a physical server missed the new revision")
    expect(http(url, "DELETE", token, context=edge.trust), 204)
    if any(db.sql(sql, "tweet") for db in (primary, standby)):
        raise ValueError("the acknowledged delete left a row on one of the servers")
    return {"wait_event": "SyncRep", "paused_revision": 0, "paused_lag_bytes": lag,
            "gateway_after_commit": 1, "primary_after_commit": 1, "standby_after_commit": 1,
            "delete_on_both": True}


def application_log(db, path):
    with path.open("x") as retained, subprocess.Popen(["docker", "logs", db.container], stdout=subprocess.PIPE,
                                                       stderr=subprocess.STDOUT, text=True) as proc:
        selected = False
        for line in proc.stdout:
            if not line[:1].isspace():
                selected = STATEMENT.match(line) is not None
            if selected:
                retained.write(line)
        if proc.wait():
            raise ValueError("could not read PostgreSQL application statement logs")


def verify_synchronous(primary, standby, initial, edge, instances, eligible, directory):
    if eligible:
        final = application_sessions(standby)
        if any(initial[k] != {"active": 0, "sessions": 0} or v["sessions"] < 1 for k, v in final.items()):
            raise ValueError("expected fresh and subsequently used standby databases for all three services")
        result = verify_data(primary, standby, initial, final)
    else:
        result = verify_passive(primary, standby, initial)
    visibility = replayed_edit(primary, standby, edge)
    result.update(replay_control=visibility, sql_routes={}, application_clients=instances, statement_logs={})
    for route, db in (("primary", primary), ("standby", standby)):
        path = directory / f"postgresql-{route}-application.log"
        application_log(db, path)
        result["statement_logs"][route] = {"file": path.name, "sha256": file_sha(path)}
        with path.open() as statements:
            if route == "standby" and not eligible:
                if any(logged_statements(statements)):
                    raise ValueError("the primary-only routing control sent application SQL to its standby")
                result["sql_routes"]["standby"] = {}
            else:
                result["sql_routes"][route] = website_statements(statements, route, {r: set(v) for r, v in result["data"].items()}, instances)
        tls = db.sql("SELECT DISTINCT a.datname,host(a.client_addr),s.ssl,s.version,s.cipher FROM pg_stat_activity a "
                     f"JOIN pg_stat_ssl s USING(pid) WHERE a.application_name='tweebyte-'||substr(a.datname,4)||'-{route}';")
        sessions = {}
        for line in tls.splitlines():
            database, client, encrypted, version, cipher = line.split("|")
            name = instances[database.removeprefix("tb_")][client]
            if encrypted != "t" or not version.startswith("TLS") or not cipher:
                raise ValueError(f"{name} connected to {route} without verified TLS")
            sessions[name] = {"client": client, "version": version, "cipher": cipher}
        expected = {name for addresses in instances.values() for name in addresses.values()} if eligible or route == "primary" else set()
        if set(sessions) != expected:
            raise ValueError(f"missing live {route} TLS sessions for one or more data processes: {sorted(sessions)}")
        result.setdefault("application_tls", {})[route] = sessions
    return result


def check_resume(primary, standby):
    """Exercise the external monitoring client and its rejection paths on this disposable pair."""
    plan = {"engine": "postgresql", "database_topology": "primary-standby", "postgresql_replication_ack": "remote_apply",
            "stores": {r: {k: {"jdbc": f"jdbc:postgresql://{r}-service-{suffix}:5432/tb_{r}"} for k, suffix in
                           (("primary", "db"), ("standby", "standby"))} for r in ROLES}}
    password = secrets.token_hex(24)
    env = {**os.environ, "PGPASSWORD": password}
    docker("exec", "-i", "-e", "PGPASSWORD", primary.container, "psql", "-Xq", "-v", "ON_ERROR_STOP=1",
           "-U", "postgres", "-d", "postgres", env=env, data="\\getenv pass PGPASSWORD\nSET synchronous_commit=remote_apply;\n"
           "CREATE ROLE tb_routing_probe LOGIN PASSWORD :'pass';\nGRANT pg_monitor TO tb_routing_probe;\n")
    prefix = ["docker", "exec", "-i", "-e", "PGUSER=tb_routing_probe", "-e", "PGSSLROOTCERT=/tls/ca.crt",
              "-e", "PGPASSWORD", standby.container]
    query = partial(psql, prefix=prefix, env=env)
    result = {"initial": probe(plan, query), "rejected": {}}

    def rejected(name, target, reason):
        try:
            probe(target, query)
        except ValueError as error:
            if reason not in str(error):
                raise
            result["rejected"][name] = reason
            return
        raise ValueError("the live routing probe accepted " + name)

    standby.sql("SELECT pg_wal_replay_pause();")
    try:
        wait_value(standby, "SELECT pg_get_wal_replay_pause_state();", "paused", 5)
        rejected("paused replay", plan, "not actively replaying")
    finally:
        standby.sql("SELECT pg_wal_replay_resume();")
    primary.sql("ALTER SYSTEM RESET synchronous_standby_names;\nSELECT pg_reload_conf();")
    try:
        wait_value(primary, "SHOW synchronous_standby_names;", "", 5)
        rejected("asynchronous replication", plan, "single registered synchronous")
    finally:
        primary.sql("ALTER SYSTEM SET synchronous_standby_names='tweebyte_standby';\nSELECT pg_reload_conf();")
    wait_value(primary, "SELECT state||'|'||sync_state FROM pg_stat_replication WHERE application_name='tweebyte_standby';",
               "streaming|sync", 15)
    wrong = deepcopy(plan)
    wrong["stores"]["user"]["standby"]["jdbc"] = "jdbc:postgresql://db-standby:5432/tb_user"
    rejected("standby TLS hostname mismatch", wrong, 'does not match host name')
    result["restored"] = probe(plan, query)
    return result
