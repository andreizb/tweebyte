"""Exercise the small social fixture in one disposable database server. No load or application is started."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from threading import Barrier
import time
from uuid import uuid4

from catalog import ENGINES, ROLES, ROOT
from edit_graph import verify_graphs
from fixture import generate, initial_tweet_content, stream_hash
from read_witness import FEED, PROFILE, cohort, snapshot
from schema import encoded_uuid
from portable import uuid_text

IMAGES = {
    "postgresql": "postgres@sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea",
    "mysql": "mysql@sha256:0744ee5ef89ce6ccfa13de3e579fe6b9e27f93dd70da9c06d2c908b1b193fb8d",
    "mariadb": "mariadb@sha256:70cc072b29b4a89ae07abb2d4da2c64678a7f2dfe092751bb51c87d67dc1338b",
    "oracle": "gvenzl/oracle-free@sha256:6d61d267a3b978c24c5ac1790e62e927416a0aec446bd86e4b3a1527562757bd",
    "sqlserver": "mcr.microsoft.com/mssql/server@sha256:4402d880dd4c34bfa7d8705e56a86cd6c88da80a1f6bbbe741f999e76264a090",
}
VERSION = {
    "postgresql": "SELECT version();", "mysql": "SELECT VERSION(),@@version_comment;",
    "mariadb": "SELECT VERSION(),@@version_comment;", "oracle": "SELECT banner_full FROM v$version;",
    "sqlserver": "SELECT @@VERSION;",
}


class Server:
    def __init__(self, engine, memory_mib=None):
        self.engine = engine
        self.memory_mib = {"oracle": 4096, "sqlserver": 3072}.get(engine, 512) if memory_mib is None else memory_mib
        if type(self.memory_mib) is not int or self.memory_mib < 1:
            raise ValueError("the functional database memory limit must be a positive number of MiB")
        self.password = secrets.token_hex(18) + "Ax9!"
        self.container = None

    def command(self, args, data=None, environment=None):
        proc = subprocess.run(args, input=data, capture_output=True, text=True,
                              env={**os.environ, **(environment or {})})
        if proc.returncode:
            detail = (proc.stderr + "\n" + proc.stdout).strip().replace(self.password, "[redacted]")
            raise RuntimeError(detail[-2400:] or f"{self.engine} fixture command exited with status {proc.returncode} without output")
        return proc.stdout.strip()

    def start(self):
        names = {"mysql": "MYSQL_ROOT_PASSWORD", "mariadb": "MARIADB_ROOT_PASSWORD", "oracle": "ORACLE_PASSWORD",
                 "postgresql": "POSTGRES_PASSWORD", "sqlserver": "MSSQL_SA_PASSWORD"}
        cmd = ["docker", "run", "-d", "--label", "tweebyte.qualification=phase-b-fixture",
               "--cpus", "1", "--memory", f"{self.memory_mib}m",
               "-e", names[self.engine]]
        if self.engine == "sqlserver":
            cmd += ["--platform", "linux/amd64", "-e", "ACCEPT_EULA=Y", "-e", "MSSQL_PID=Developer"]
        self.container = self.command(cmd + [IMAGES[self.engine]], environment={names[self.engine]: self.password})
        end = time.monotonic() + (420 if self.engine in ("oracle", "sqlserver") else 120)
        while True:
            try:
                if self.engine == "postgresql":
                    # The initialization server accepts Unix sockets before the final TCP server starts.
                    self.command(["docker", "exec", self.container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"])
                self.sql("SELECT 1 FROM dual;" if self.engine == "oracle" else "SELECT 1;")
                break
            except RuntimeError as err:
                state = self.command(["docker", "inspect", "-f", "{{.State.Status}}/{{.State.ExitCode}}", self.container])
                if time.monotonic() > end or state.startswith("exited/"):
                    run = subprocess.run(["docker", "logs", "--tail", "20", self.container], capture_output=True, text=True)
                    log = (run.stdout + run.stderr)[-1800:].replace(self.password, "[redacted]")
                    raise RuntimeError(f"database readiness {state}: {err}\n{log}") from err
                time.sleep(2)

    def sql(self, sql, role=None, *, sqlserver_intent=None):
        if role and role not in ROLES:
            raise ValueError("unknown service role")
        name = "tb_" + role if role else ""
        cmd = ["docker", "exec", "-i"]
        env = {}
        ending = ""
        if self.engine == "postgresql":
            cmd += [self.container, "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", name or "postgres"]
        elif self.engine in ("mysql", "mariadb"):
            env["MYSQL_PWD"] = self.password
            cmd += ["-e", "MYSQL_PWD", self.container, self.engine, "--protocol=TCP", "-h127.0.0.1", "-uroot",
                    "--batch", "--raw", "--skip-column-names"]
            if name:
                cmd.append(name)
        elif self.engine == "sqlserver":
            from db_client import command as vendor_command
            env["SQLCMDPASSWORD"] = self.password
            settings = {"SQLCMDSERVER": "localhost", "SQLCMDDBNAME": name or "master", "SQLCMDUSER": "sa"}
            if sqlserver_intent:
                settings["TWEEBYTE_SQLCMD_INTENT"] = sqlserver_intent
            client, prefix = vendor_command("sqlserver", environ=settings)
            cmd += ["-e", "SQLCMDPASSWORD", self.container, "/opt/mssql-tools18/bin/sqlcmd", "-C", *client[1:]]
            sql = prefix + "GO\n" + sql
            ending = "\nGO"
        else:
            cmd += [self.container, "sqlplus", "-L", "-S", "/nolog"]
            sql = ("WHENEVER OSERROR EXIT FAILURE ROLLBACK\nWHENEVER SQLERROR EXIT FAILURE ROLLBACK\n"
                   f'CONNECT {name or "system"}/"{self.password}"@//127.0.0.1:1521/FREEPDB1\n'
                   "SET SQLBLANKLINES ON\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0 VERIFY OFF DEFINE OFF SERVEROUTPUT ON LINESIZE 32767\n" + sql)
            ending = "\nEXIT SUCCESS COMMIT"
        return self.command(cmd, sql + ending + "\n", env)

    def provision(self, role):
        name = "tb_" + role
        if self.engine == "oracle":
            self.sql(f'CREATE USER {name} IDENTIFIED BY "{self.password}" QUOTA UNLIMITED ON users;\n'
                     f'GRANT CREATE SESSION, CREATE TABLE, CREATE TRIGGER, CREATE VIEW TO {name};')
        else:
            self.sql(f"CREATE DATABASE {name};")

    def close(self):
        if self.container:
            self.command(["docker", "rm", "-fv", self.container])


def verify(server, bundle, role, probes):
    expected = {"ok:" + p for p in probes}
    output = server.sql((bundle / role / "verify.sql").read_text(), role)
    checks = [line.strip() for line in output.splitlines() if re.match(r"^(ok|failed):", line.strip())]
    if set(checks) != expected or len(checks) != len(expected):
        raise ValueError(f"{role} SQL probes disagreed: {checks}")
    return sorted(checks)


def conflict(server):
    engine = server.engine
    uid = encoded_uuid(engine, uuid_text(5, 1))
    owner = encoded_uuid(engine, uuid_text(1, 0))
    update = f"UPDATE reading_shelf SET revision=revision+1 WHERE id={uid} AND owner_id={owner} AND revision=0"
    if engine == "postgresql":
        query = f"WITH edited AS ({update} RETURNING id) SELECT COUNT(*) FROM edited;"
    elif engine == "oracle":
        query = f"BEGIN {update}; DBMS_OUTPUT.PUT_LINE(SQL%ROWCOUNT); END;\n/"
    else:
        count = "@@ROWCOUNT" if engine == "sqlserver" else "ROW_COUNT()"
        query = update + ";\nSELECT " + count + ";"
    barrier = Barrier(2)
    def submit():
        barrier.wait()
        rows = server.sql(query, "tweet").strip().splitlines()
        return int(rows[-1].strip())
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(submit), pool.submit(submit)
        wins = sorted((a.result(), b.result()))
    if wins != [0, 1] or int(server.sql(f"SELECT revision FROM reading_shelf WHERE id={uid};", "tweet")) != 1:
        raise ValueError(f"revision conflict was not one committed winner: {wins}")
    begin = {"sqlserver": "BEGIN TRANSACTION;", "oracle": ""}.get(engine, "BEGIN;")
    server.sql(f"{begin}\nUPDATE reading_shelf SET revision=2 WHERE id={uid};\nROLLBACK;", "tweet")
    if int(server.sql(f"SELECT revision FROM reading_shelf WHERE id={uid};", "tweet")) != 1:
        raise ValueError("rollback changed the committed revision")
    return wins


def check_standby_identity(server, token):
    from external_topology import check, service_read
    engine = server.engine
    clients, stores = {}, {}
    for role in ROLES:
        db = "tb_" + role
        if engine == "oracle":
            endpoint = {"schema": db.upper(), "jdbc": "jdbc:oracle:thin:@//localhost:1521/FREEPDB1"}
            native = {"COLLECTION_ORACLE_WALLET_ALIAS": "FREEPDB1"}
        else:
            endpoint = {"schema": "dbo", "jdbc": "jdbc:sqlserver://localhost:1433;databaseName=" + db}
            native = {"SQLCMDSERVER": "localhost", "SQLCMDDBNAME": db}
        clients[role] = {"primary": native}
        stores[role] = {"primary": endpoint, "standby": endpoint}
    plan = {"engine": engine, "database_topology": "primary", "read_routing": "primary", "stores": stores}

    def native_query(engine, sql, *, environ):
        role = environ["SQLCMDDBNAME"].removeprefix("tb_") if engine == "sqlserver" else None
        return server.sql(sql, role, sqlserver_intent=environ.get("TWEEBYTE_SQLCMD_INTENT"))

    result = {"primary": check(plan, clients, token, native_query), "rejected": {}}
    try:
        check(plan, clients, uuid4(), native_query)
    except ValueError as error:
        if "fixture marker" not in str(error):
            raise
        result["rejected"]["wrong_fixture"] = str(error)
    else:
        raise ValueError("the primary accepted another fixture identity")
    reader = dict(clients["tweet"]["primary"])
    if engine == "sqlserver":
        reader["TWEEBYTE_SQLCMD_INTENT"] = "ReadOnly"
    primary = result["primary"]["roles"]["tweet"]["physical"]["primary"]["identity"]
    try:
        service_read(engine, "tweet", stores["tweet"]["standby"], token, reader, "standby", primary, native_query)
    except ValueError as error:
        if "unexpected" not in str(error):
            raise
        result["rejected"]["primary_reused_as_reader"] = str(error)
    else:
        raise ValueError("the service row probe accepted a writable primary as a standby reader")
    for role in ROLES:
        clients[role]["standby_monitor"] = clients[role]["primary"]
    plan["database_topology"] = "primary-standby"
    try:
        check(plan, clients, token, native_query)
    except ValueError as error:
        if "differ from the selected topology" not in str(error):
            raise
        result["rejected"]["primary_reused_as_standby"] = str(error)
    else:
        raise ValueError("the native role check accepted a single primary as its own standby")
    return result


def qualify(engine, out, check_external_roles=False):
    if check_external_roles and engine not in ("oracle", "sqlserver"):
        raise ValueError("the external standby identity control applies to Oracle and SQL Server")
    out.mkdir(parents=True, exist_ok=False)
    bundle = out / "fixture"
    source = generate(engine, "sample", 4, uuid4(), bundle)
    server = Server(engine)
    evidence = {"image": IMAGES[engine], "engine": engine, "probes": {}}
    try:
        server.start()
        evidence["server_version"] = server.sql(VERSION[engine])
        if check_external_roles:
            evidence["qualification_sha256"] = {path: stream_hash(ROOT / path) for path in
                    ("testing/phase_b/check_fixture.py", "testing/phase_b/external_topology.py",
                     "testing/collections/db_witness.py", "testing/collections/db_client.py")}
            evidence["docker_server_platform"] = server.command(["docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}"])
            evidence["database_architecture"] = server.command(["docker", "exec", server.container, "uname", "-sm"])
            evidence["image_id"] = server.command(["docker", "inspect", "--format", "{{.Image}}", server.container])
        for role in ROLES:
            server.provision(role)
            folder = bundle / role
            for migration in sorted((folder / "migration").glob("V*.sql")):
                server.sql(migration.read_text(), role)
            server.sql((folder / "identity.sql").read_text(), role)
            server.sql((folder / "seed.sql").read_text(), role)
            probes = source["roles"][role]["probes"]
            evidence["probes"][role] = verify(server, bundle, role, probes)
        if check_external_roles:
            evidence["standby_identity"] = check_standby_identity(server, source["fixture_id"])
        keys = cohort(bundle, source["owners"], 2)

        def read_pages():
            return {name: snapshot(engine, source["fixture_id"], name, keys, lambda role, sql: server.sql(sql, role))
                    for name in (PROFILE, FEED)}

        evidence["read_pages"] = read_pages()
        evidence["revision_update_counts"] = conflict(server)
        edit_states = [(uuid_text(1, n), uuid_text(6, n), 0, initial_tweet_content(n, source["owners"]))
                       for n in range(1, source["owners"] + 1)]
        def verify_edits():
            return verify_graphs(engine, source["fixture_id"], edit_states, lambda sql: server.sql(sql, "tweet"))
        evidence["initial_edit_graphs"] = verify_edits()
        server.sql(f"DELETE FROM mentions WHERE tweet_id={encoded_uuid(engine, edit_states[0][1])};", "tweet")
        try:
            verify_edits()
        except ValueError as err:
            if edit_states[0][1] not in str(err):
                raise
            evidence["detected_missing_mention"] = edit_states[0][1]
        else:
            raise ValueError("the independent edit verifier accepted a missing mention")
        for role in ROLES:
            folder = bundle / role
            server.sql((folder / "reset.sql").read_text(), role)
            server.sql((folder / "seed.sql").read_text(), role)
            verify(server, bundle, role, source["roles"][role]["probes"])
        evidence["restored_edit_graphs"] = verify_edits()
        if read_pages() != evidence["read_pages"]:
            raise ValueError("reset and reseed changed the ordered read references")
        evidence["restored_read_pages"] = True
        evidence["reset_and_reseed"] = True
    except Exception as err:
        evidence["error"] = str(err)
        raise
    finally:
        try:
            server.close()
        finally:
            (out / "result.json").write_text(json.dumps(evidence, indent=2) + "\n")
    return evidence


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", required=True, choices=ENGINES)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--check-external-roles", action="store_true", help="read the service fixtures and reject a single primary presented as its own standby")
    opt = cli.parse_args()
    print(json.dumps(qualify(opt.engine, opt.out, opt.check_external_roles), indent=2))
