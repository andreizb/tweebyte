"""Verify service-owned fixtures and native database roles on provisioned Oracle or SQL Server endpoints."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from uuid import UUID

from catalog import ROLES
from fixture import encoded_uuid, uuid_text
from db_client import execute
from db_witness import client_environment, identity, require_topology, snapshot


TABLE = {"user": ("users", 1), "tweet": ("tweets", 6), "interaction": ("follows", 2)}


def fixture_sql(engine, role, schema, fixture_id):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", schema):
        raise ValueError("the plan contains an invalid service schema")
    table, kind = TABLE[role]
    key = encoded_uuid(engine, uuid_text(kind, 1))
    owner = f'"{schema.upper()}"' if engine == "oracle" else f"[{schema}]"
    return (f"SELECT COUNT(*) FROM {owner}.tweebyte_fixture f WHERE f.slot=1 AND f.fixture_id='{UUID(str(fixture_id))}' "
            f"AND f.service_role='{role}' AND EXISTS (SELECT 1 FROM {owner}.{table} t WHERE t.id={key})")


def database_name(store):
    match = re.search(r";databaseName=([A-Za-z][A-Za-z0-9_]*)(?:;|$)", store["jdbc"], re.I)
    if not match:
        raise ValueError("the SQL Server plan must identify its service database")
    return match[1]


def service_read(engine, role, store, fixture_id, env, side, expected_identity, query):
    # A listener can route successive connections to different members. Read identity and data in one statement.
    marker = fixture_sql(engine, role, store["schema"], fixture_id)
    if engine == "oracle":
        sql = ("SELECT database_role||'|'||dbid||'|'||upper(db_unique_name)||'|'||open_mode||'|'||"
               f"sys_context('USERENV','CON_NAME')||'|'||({marker}) FROM v$database;")
        observed = [value.strip() for value in query(engine, sql, environ=env).strip().split("|")]
        if (len(observed) != 6 or observed[:3] != [expected_identity[k] for k in ("role", "databaseId", "uniqueName")]
                or observed[0] != ("PRIMARY" if side == "primary" else "PHYSICAL STANDBY")
                or observed[3] != ("READ WRITE" if side == "primary" else "READ ONLY WITH APPLY") or not observed[4]):
            raise ValueError(role + " Oracle service read reached an unexpected Data Guard database or open mode")
        server = dict(zip(("role", "database_id", "database", "open_mode", "container"), observed[:-1], strict=True))
    else:
        db = database_name(store)
        sql = ("SELECT CONCAT(DB_NAME(),'|',CONVERT(nvarchar(128),SERVERPROPERTY('ServerName')),'|',"
               "COALESCE(CONVERT(varchar(36),d.group_database_id),'-'),'|',"
               "COALESCE(CONVERT(varchar(1),sys.fn_hadr_is_primary_replica(DB_NAME())),'-'),'|',"
               f"CONVERT(varchar(16),DATABASEPROPERTYEX(DB_NAME(),'Updateability')),'|',({marker})) "
               "FROM sys.databases d WHERE d.database_id=DB_ID();")
        observed = [value.strip() for value in query(engine, sql, environ=env).strip().split("|")]
        if (len(observed) != 6 or observed[0] != db or observed[1] != expected_identity["serverName"] or observed[2:4] !=
                [expected_identity["groupDatabase"], expected_identity["primary"]]
                or observed[4] != ("READ_WRITE" if side == "primary" else "READ_ONLY")
                or side == "standby" and observed[3] != "0"):
            raise ValueError(role + " SQL Server service read reached an unexpected availability database or updateability")
        server = dict(zip(("database", "server", "group_database_id", "primary", "updateability"), observed[:-1], strict=True))
    if observed[-1] != "1":
        raise ValueError(f"{role} {side} lacks its fixture marker or deterministic application row")
    return {"server": server, "schema": store["schema"], "table": TABLE[role][0],
            "row_id": uuid_text(TABLE[role][1], 1), "fixture_id": str(fixture_id)}


def check(plan, clients, fixture_id, query=execute):
    engine = plan["engine"]
    if engine not in ("oracle", "sqlserver") or set(clients) != set(ROLES):
        raise ValueError("supply the Oracle or SQL Server client settings for all three data services")
    paired = plan["database_topology"] == "primary-standby"
    eligible = plan["read_routing"] == "eligible"
    if plan["database_topology"] not in ("primary", "primary-standby") or plan["read_routing"] not in ("primary", "eligible") or eligible and not paired:
        raise ValueError("invalid physical topology or read routing")
    needed = {"primary"} | ({"standby_monitor"} if paired else set()) | ({"reader"} if eligible else set())
    result = {"engine": engine, "database_topology": plan["database_topology"], "read_routing": plan["read_routing"],
              "fixture_id": str(UUID(str(fixture_id))), "roles": {}}
    for role in ROLES:
        available = set(clients[role])
        if not needed <= available or available - needed - {"primary_monitor"}:
            raise ValueError(f"{role} requires these native client endpoints: {sorted(needed)}")
        stores = plan["stores"][role]
        endpoints = {key: client_environment(engine, settings) for key, settings in clients[role].items()}
        primary_env = endpoints["primary"]
        rows = {}
        for side, env in (("primary", endpoints.get("primary_monitor", primary_env)), ("standby", endpoints.get("standby_monitor"))):
            if env is None:
                continue
            if engine == "sqlserver":
                env["COLLECTION_WITNESS_DATABASE"] = database_name(stores[side])
            rows[side] = snapshot(engine, side, env, query) if paired else {}
            rows[side]["identity"] = identity(engine, env, query)
        require_topology(engine, rows["primary"], rows.get("standby"))
        reads = {"primary": service_read(engine, role, stores["primary"], fixture_id, primary_env, "primary", rows["primary"]["identity"], query)}
        if eligible:
            reader = endpoints["reader"]
            if engine == "sqlserver":
                reader["TWEEBYTE_SQLCMD_INTENT"] = "ReadOnly"
            reads["standby"] = service_read(engine, role, stores["standby"], fixture_id, reader, "standby", rows["standby"]["identity"], query)
        result["roles"][role] = {"physical": rows, "service_reads": reads}
    return result


def check_live(plan, clients, fixture_id, registered, query=execute):
    observed = check(plan, clients, fixture_id, query)
    member = "uniqueName" if plan["engine"] == "oracle" else "serverName"
    for role in ROLES:
        for side, sample in observed["roles"][role]["physical"].items():
            if sample["identity"][member] != registered[role].get(side + "_id"):
                raise ValueError(f"{role} {side} is a different server from the application's runtime register")
    return observed


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--plan", type=Path, required=True)
    cli.add_argument("--clients", type=Path, required=True, help="host-local JSON settings for each role's native SQL clients")
    cli.add_argument("--fixture-id", type=UUID, required=True)
    args = cli.parse_args()
    try:
        print(json.dumps(check(json.loads(args.plan.read_bytes()), json.loads(args.clients.read_bytes()), args.fixture_id), indent=2))
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        cli.exit(2, f"{error}\n")
