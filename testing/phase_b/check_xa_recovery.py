"""Verify stock JDBC XA commit, rollback and coordinator restart on two independent PostgreSQL servers."""
import argparse
import base64
from contextlib import ExitStack
import csv
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from uuid import uuid4
from zipfile import ZipFile

from catalog import ROOT
from check_fixture import IMAGES, Server, VERSION
from check_users import JDK
from register import PINS, file_sha, tree_nodes


MODULE = "testing/phase_b/xa"
WRAPPER = "backend/reactive/user-service"
DRIVER = "org.postgresql:postgresql"
NARAYANA = "org.jboss.narayana.jta:narayana-jta"
ROLES = ("left", "right")
CRASH_CASES = {"after-decision": (2, 0, True), "after-first-commit": (1, 1, True), "before-decision": (2, 0, False)}


def docker(*args):
    return subprocess.check_output(["docker", *map(str, args)], text=True).strip()


def bind(path, target, writable=False):
    return ["--mount", f"type=bind,src={path.resolve()},dst={target}" + ("" if writable else ",readonly")]


def build(revision, dest, cache):
    commit = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"], text=True).strip()
    files = subprocess.check_output(["git", "-C", ROOT, "archive", commit, MODULE, WRAPPER + "/mvnw", WRAPPER + "/.mvn"])
    bundle = dest / "bundle"
    bundle.mkdir()
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        source = Path(folder)
        with tarfile.open(fileobj=io.BytesIO(files)) as archive:
            archive.extractall(source, filter="data")
        mvn = ["/src/" + WRAPPER + "/mvnw", "-B", "-ntp", "-f", "/src/" + MODULE + "/pom.xml"]
        plugin = "org.apache.maven.plugins:maven-dependency-plugin:3.11.0:"
        with (dest / "build.log").open("w") as log:
            subprocess.run(["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
                            "-e", "MAVEN_USER_HOME=/maven", "-e", "MAVEN_OPTS=-Duser.home=/tmp -Dmaven.repo.local=/maven/repository",
                            *bind(source, "/src", True), *bind(cache, "/maven", True), *bind(bundle, "/bundle", True),
                            JDK, *mvn, "package", plugin + "tree", "-Dscope=runtime",
                            "-DoutputType=json", "-DoutputFile=/bundle/runtime-tree.json", plugin + "copy-dependencies",
                            "-DincludeScope=runtime", "-DoutputDirectory=/bundle/lib"], stdout=log, stderr=subprocess.STDOUT, check=True)
        shutil.copyfile(source / MODULE / "target/xa-recovery-1.0.0.jar", bundle / "app.jar")
    return {"source_commit": commit, **runtime_register(bundle)}


def runtime_register(bundle):
    tree = bundle / "runtime-tree.json"
    resolved = {}
    for node in tree_nodes(json.loads(tree.read_bytes())):
        if node["groupId"] == "ro.tweebyte.qualification":
            continue
        coord = node["groupId"] + ":" + node["artifactId"]
        artifact = f"{node['artifactId']}-{node['version']}.jar"
        identity = {"version": node["version"], "jar": artifact, "sha256": file_sha(bundle / "lib" / artifact)}
        if resolved.setdefault(coord, identity) != identity:
            raise ValueError(f"{coord} resolved to different runtime libraries")
    if {j.name for j in (bundle/"lib").iterdir()} != {r["jar"] for r in resolved.values()}:
        raise ValueError("the packaged XA runtime differs from its resolved Maven tree")
    if resolved[NARAYANA]["version"] != "7.3.4.Final" or resolved[DRIVER]["version"] != PINS["drivers"]["postgresql"][DRIVER]:
        raise ValueError("XA coordinator or PostgreSQL driver version mismatch")
    register = {"jdk_image": JDK, "driver": resolved[DRIVER], "coordinator": resolved[NARAYANA],
                "packages": resolved, "tree_sha256": file_sha(tree), "app_sha256": file_sha(bundle / "app.jar")}
    with ZipFile(bundle / "app.jar") as jar:
        versions = [s for s in jar.read("META-INF/MANIFEST.MF").decode().splitlines() if s.startswith("Tweebyte-XA-Evidence:")]
    if versions:
        if versions != ["Tweebyte-XA-Evidence: 2"]:
            raise ValueError("unrecognized XA evidence version in the packaged fixture")
        register["xa_evidence_version"] = 2
    return register


def setup(server, role, network, password):
    server.start()
    server.sql("ALTER SYSTEM SET max_prepared_transactions = 12;")
    docker("restart", server.container)
    for _ in range(90):
        try:
            if server.sql("SHOW max_prepared_transactions;") == "12":
                break
        except RuntimeError:
            pass
        time.sleep(1)
    else:
        raise ValueError(f"{role}: PostgreSQL did not enable prepared transactions")
    docker("network", "connect", "--alias", role, network, server.container)
    server.sql(f"CREATE ROLE xa_writer LOGIN PASSWORD '{password}'; "
               "CREATE TABLE xa_marker (scenario varchar(32) PRIMARY KEY, resource_name varchar(10) NOT NULL); "
               "GRANT INSERT, SELECT ON xa_marker TO xa_writer;")
    return {"version": server.sql(VERSION["postgresql"]), "image": IMAGES["postgresql"],
            "system_identifier": server.sql("SELECT system_identifier FROM pg_control_system();")}


def snapshot(servers):
    result = {}
    for role, server in servers.items():
        rows = server.sql("SELECT scenario || ':' || resource_name FROM xa_marker ORDER BY scenario;").splitlines()
        prepared = server.sql("SELECT gid FROM pg_prepared_xacts WHERE database=current_database() ORDER BY gid;").splitlines()
        result[role] = {"rows": rows, "prepared": prepared}
    return result


def log_record(log, packages):
    text = log.read_text()
    if f"JDK {PINS['jdk']['vendor']} {PINS['jdk']['runtime']}" not in text:
        raise ValueError(f"{log.name}: unexpected JDK build")
    for cls, key in (("com.arjuna.ats.arjuna.recovery.RecoveryManager", "coordinator"), ("org.postgresql.xa.PGXADataSource", "driver")):
        if f"LOADED {cls} file:/bundle/lib/{packages[key]['jar']}" not in text.splitlines():
            raise ValueError(f"{log.name}: missing loaded {cls} from the registered JAR")
    return file_sha(log)


def decisions(store):
    return {str(f.relative_to(store)): file_sha(f) for f in store.glob("**/AtomicAction/*") if f.is_file()}


def postgres_xid(gid):
    parts = gid.split("_")
    if len(parts) != 3 or not re.fullmatch(r"-?\d+", parts[0]):
        raise ValueError("malformed PostgreSQL XA transaction identity")
    return int(parts[0]), base64.b64decode(parts[1], validate=True).hex(), base64.b64decode(parts[2], validate=True).hex()


def named_xids(log, event):
    result = {}
    for line in log.read_text().splitlines():
        if line.startswith("XA_" + event + " "):
            match = re.fullmatch(r"XA_" + event + r" (left|right) (-?\d+) ([0-9a-f]+) ([0-9a-f]+)", line)
            if not match or match[1] in result:
                raise ValueError(f"{log}: invalid or duplicate {event} for a resource")
            result[match[1]] = (int(match[2]), match[3], match[4])
    return result


def confirm_named_writes(case, writer, boundary, recovery=None):
    votes, commits, aborts = (named_xids(writer, e) for e in ("VOTE", "COMMIT", "ROLLBACK"))
    if case == "rollback":
        if votes or commits or set(aborts) != set(ROLES):
            raise ValueError("normal rollback must abort both enlisted resource branches")
        completed = aborts
    else:
        if set(votes) != set(ROLES) or aborts:
            raise ValueError(f"{case}: missing named prepare vote or unexpected writer rollback")
        completed = votes
        prepared = {}
        for role in ROLES:
            branches = [postgres_xid(g) for g in boundary[role]["prepared"]]
            if branches:
                if branches != [votes[role]]:
                    raise ValueError(f"{case}/{role}: prepared XID differs from this server's vote")
                prepared[role] = branches[0]
        if commits != {role: xid for role, xid in votes.items() if role not in prepared}:
            raise ValueError(f"{case}: writer commit acknowledgements differ from the physical branches")
        if recovery is not None:
            decision = "ROLLBACK" if case == "before-decision" else "COMMIT"
            opposite = "COMMIT" if decision == "ROLLBACK" else "ROLLBACK"
            if named_xids(recovery, decision) != prepared or named_xids(recovery, opposite):
                raise ValueError(f"{case}: recovery acknowledgements differ from the outstanding physical branches")
    if len({xid[:2] for xid in completed.values()}) != 1 or len({xid[2] for xid in completed.values()}) != 2:
        raise ValueError(f"{case}: resources must have one XA format and global ID with separate branch qualifiers")


def verify_crash(case, before, state, log, store):
    count, partial, decided = CRASH_CASES[case]
    branches = re.findall(r"^PREPARED ([0-9a-f]+) ([0-9a-f]+)$", log.read_text(), re.M)
    if len(branches) != 2 or len({t for t, _ in branches}) != 1 or len({b for _, b in branches}) != 2:
        raise ValueError(f"{case}: the two resource branches did not vote for the same global transaction")
    gids = [gid for v in state.values() for gid in v["prepared"]]
    physical = [postgres_xid(g)[1:] for g in gids]
    if len(set(physical)) != count or len(gids) != count or not set(physical) <= set(branches):
        raise ValueError(f"{case}: PostgreSQL prepared branches differ from the actual XA votes")
    visible = 0
    for role in ROLES:
        original, now = set(before[role]["rows"]), set(state[role]["rows"])
        additions = now - original
        if original - now or additions - {case + ":" + role} or (bool(additions) == bool(state[role]["prepared"])):
            raise ValueError(f"{case}/{role}: incorrect marker visibility at the process boundary")
        visible += len(additions)
    records = decisions(store)
    if visible != partial or len(records) != int(decided) or ("CRASH " + case) not in log.read_text().splitlines():
        raise ValueError(f"{case}: crash position or durable coordinator decision differed")
    return records


def expected_rows(before, case, committed):
    return {role: {"rows": sorted([*before[role]["rows"], *([case + ":" + role] if committed else [])]), "prepared": []}
            for role in ROLES}


def check_case(case, servers, network, dest, env, packages):
    folder = dest / case
    folder.mkdir()
    store, control = folder / "store", folder / "control"
    store.mkdir()
    control.mkdir()
    base = ["docker", "run", "--network", network, "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
            *bind(dest/"bundle", "/bundle"), *bind(store, "/store", True),
            *bind(control, "/control"), "-e", "XA_PASSWORD_LEFT", "-e", "XA_PASSWORD_RIGHT"]
    java = [JDK, "java", "-Xmx192m", "-cp", "/bundle/app.jar:/bundle/lib/*", "ro.tweebyte.qualification.XaRecovery"]
    before = snapshot(servers)
    log = folder / "writer.log"
    with log.open("w") as stream:
        writer = subprocess.run([*base, "--rm", *java, case], stdout=stream, stderr=subprocess.STDOUT, env=env)
    crash = case in CRASH_CASES
    if writer.returncode != (86 if crash else 0):
        raise ValueError(f"{case}: writer exited {writer.returncode}; see {log}")
    state = snapshot(servers)
    (folder / "writer-boundary.json").write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    result = {"before": before, "after_writer": state, "writer_exit": writer.returncode, "writer_log_sha256": log_record(log, packages)}
    expected = expected_rows(before, case, case not in ("rollback", "before-decision"))
    if crash:
        result["durable_decision_files"] = verify_crash(case, before, state, log, store)
        for name in result["durable_decision_files"]:
            saved = folder / "decision-at-crash" / name
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(store / name, saved)
        recovery = subprocess.check_output([*base, "-d", *java, "recover"], env=env, text=True).strip()
        recovery_log = folder / "recovery.log"
        try:
            for _ in range(90):
                if snapshot(servers) == expected and not any(p.is_file() for p in store.glob("**/AtomicAction/*")):
                    break
                if docker("inspect", "-f", "{{.State.Running}}", recovery) != "true":
                    raise ValueError(f"{case}: recovery JVM exited before both resource managers resolved")
                time.sleep(1)
            else:
                raise ValueError(f"{case}: periodic recovery left an incorrect row, prepared branch or coordinator decision")
            (control / "stop").touch()
            exit_code = subprocess.check_output(["docker", "wait", recovery], text=True, timeout=30).strip()
            if exit_code != "0":
                raise ValueError(f"{case}: recovery exited {exit_code}")
        finally:
            with recovery_log.open("w") as stream:
                subprocess.run(["docker", "logs", recovery], stdout=stream, stderr=subprocess.STDOUT, check=True)
            docker("rm", "-fv", recovery)
        if "PERIODIC_RECOVERY_STARTED" not in recovery_log.read_text().splitlines():
            raise ValueError(f"{case}: the fresh recovery JVM did not start periodic scans")
        result["recovery_log_sha256"] = log_record(recovery_log, packages)
    result["after"] = snapshot(servers)
    (folder / "final-sql.json").write_text(json.dumps(result["after"], indent=2, sort_keys=True) + "\n")
    result["outstanding_decisions"] = decisions(store)
    if packages.get("xa_evidence_version") == 2:
        confirm_named_writes(case, log, state, folder / "recovery.log" if crash else None)
    if result["after"] != expected or result["outstanding_decisions"]:
        raise ValueError(f"{case}: committed rows, prepared branches or coordinator journal differ from the expected final state")
    return result


def check(revision, dest, cache):
    dest.mkdir(parents=True)
    receipt = {"cases": {}}
    try:
        receipt.update(build(revision, dest, cache))
        with ExitStack() as stack:
            network = "tb-xa-" + uuid4().hex[:12]
            docker("network", "create", "--internal", network)
            stack.callback(docker, "network", "rm", network)
            servers, identities, env = {}, {}, os.environ.copy()
            for role in ROLES:
                server = Server("postgresql")
                stack.callback(server.close)
                servers[role] = server
                password = secrets.token_hex(24)
                env["XA_PASSWORD_" + role.upper()] = password
                identities[role] = setup(server, role, network, password)
            if identities["left"]["system_identifier"] == identities["right"]["system_identifier"]:
                raise ValueError("the two XA resources share a PostgreSQL system identifier")
            receipt["databases"] = identities
            for case in ("commit", "rollback", *CRASH_CASES):
                receipt["cases"][case] = check_case(case, servers, network, dest, env, receipt)
    except Exception as error:
        receipt["error"] = str(error)
        raise
    finally:
        (dest/"receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")


def inventory(path):
    root = path.parent
    r = json.loads(path.read_bytes())
    if r.get("error") or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", r["source_commit"]):
        raise ValueError(f"{path}: incomplete or unidentified native recovery run")
    packages = runtime_register(root / "bundle")
    if r.get("xa_evidence_version") != packages.get("xa_evidence_version") or any(r.get(key) != value for key, value in packages.items()):
        raise ValueError(f"{path}: package or runtime Maven tree changed")
    servers = r["databases"]
    cases = ("commit", "rollback", *CRASH_CASES)
    if (set(r["cases"]) != set(cases) or set(servers) != set(ROLES)
            or len({servers[role]["system_identifier"] for role in ROLES}) != 2
            or any(not v["version"].startswith("PostgreSQL ") or v["image"] != IMAGES["postgresql"] for v in servers.values())):
        raise ValueError(f"{path}: missing case or distinct PostgreSQL instance identity")
    previous = {role: {"rows": [], "prepared": []} for role in ROLES}
    for case in cases:
        c, folder = r["cases"][case], root / case
        log = folder / "writer.log"
        state = json.loads((folder/"writer-boundary.json").read_bytes())
        final = json.loads((folder/"final-sql.json").read_bytes())
        crash = case in CRASH_CASES
        expected = expected_rows(previous, case, case not in ("rollback", "before-decision"))
        if (c["before"] != previous or c["after_writer"] != state or c["after"] != final or final != expected
                or c["writer_exit"] != (86 if crash else 0) or (not crash and state != expected)
                or c.get("outstanding_decisions") != {} or decisions(folder/"store")
                or log_record(log, r) != c["writer_log_sha256"]):
            raise ValueError(f"{case}: independent SQL, journal or writer evidence differs")
        previous = final
        if crash:
            saved = verify_crash(case, c["before"], state, log, folder/"decision-at-crash")
            recovery = folder / "recovery.log"
            if (saved != c["durable_decision_files"] or log_record(recovery, r) != c["recovery_log_sha256"]
                    or "PERIODIC_RECOVERY_STARTED" not in recovery.read_text().splitlines()):
                raise ValueError(f"{case}: coordinator log, resource votes or recovery JVM differs")
        if r.get("xa_evidence_version") == 2:
            confirm_named_writes(case, log, state, folder / "recovery.log" if crash else None)
        yield {"engine": "postgresql", "feature": "distributed XA transaction", "case": case,
               "framework_api": "Jakarta Transactions / JDBC XADataSource", "caller": "synchronous JTA writer",
               "recovery": "fresh JVM, Narayana periodic scans" if crash else "", "provider": "PostgreSQL JDBC",
               "coordinator_version": r["coordinator"]["version"], "coordinator_sha256": r["coordinator"]["sha256"],
               "driver_version": r["driver"]["version"], "driver_sha256": r["driver"]["sha256"], "jdk_image": r["jdk_image"],
               "databases": json.dumps(servers, sort_keys=True), "application_sha256": r["app_sha256"], "tree_sha256": r["tree_sha256"],
               "source_commit": r["source_commit"], "prepared_at_writer_exit": sum(len(x["prepared"]) for x in state.values()),
               "rows_committed_by_writer": sum(len(x["rows"]) - len(c["before"][role]["rows"]) for role, x in state.items()),
               "new_committed_rows_after_recovery": sum(len(x["rows"]) - len(c["before"][role]["rows"]) for role, x in final.items()),
               "named_resource_acknowledgements": r.get("xa_evidence_version") == 2,
               "prepared_after": 0, "outstanding_coordinator_decisions": 0,
               "receipt": str(path), "receipt_sha256": file_sha(path)}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--revision", default="HEAD")
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="fresh functional evidence directory")
    mode.add_argument("--inventory", type=Path, help="recheck the retained evidence and export one CSV row per native XA case")
    cli.add_argument("--cache", type=Path, default=ROOT / "testing-results/phase-b-preparation/m2")
    args = cli.parse_args()
    if args.inventory:
        rows = list(inventory(args.inventory))
        writer = csv.DictWriter(sys.stdout, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    else:
        check(args.revision, args.out.resolve(), args.cache.resolve())
