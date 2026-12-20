"""Qualify Stage and Mutiny shelf transactions using the native provider in a packaged tweet service."""
import argparse
from contextlib import ExitStack
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from uuid import uuid4

from admission import effective_isolation
from catalog import ROOT
from check_fixture import IMAGES, Server, VERSION
from check_gateway_collections import docker, mount
from check_gateway_social import innodb_tls, postgres_tls, sqlserver_tls
from check_quarkus_service import URLS, USERS
from check_users import JDK
import oracle_tls
from plan import LEVELS, isolation
from portable import uuid_text
from register import PINS, VERTX_CLIENTS, file_sha, gateway_libraries, verify
from schema import encoded_uuid, migrations

SOURCE = "backend/reactive/hibernate-persistence/src/test/java/ro/tweebyte/persistence/hibernate/ShelfTransactionProbe.java"
PROBE_PATH = "/src/" + SOURCE.split("/src/test/java/")[1]
ISOLATION_SOURCE = SOURCE.replace("ShelfTransactionProbe", "ShelfIsolationProbe")
ISOLATION_PATH = PROBE_PATH.replace("ShelfTransactionProbe", "ShelfIsolationProbe")
TLS_CONTROLS = {"alias_ca": "accepted", "wrong_host": "rejected", "wrong_root": "rejected"}
PEER_LEVELS = {
    "postgresql": ("READ UNCOMMITTED", "READ COMMITTED"),
    "oracle": ("READ COMMITTED", "SERIALIZABLE"),
    "sqlserver": ("READ UNCOMMITTED", "READ COMMITTED RCSI"),
    "mysql": ("READ UNCOMMITTED", "READ COMMITTED"),
    "mariadb": ("READ UNCOMMITTED", "READ COMMITTED"),
}


def server_certificate(files):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=files, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    for name in ("ca", "unrelated"):
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=Tweebyte test " + name,
                "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", name + ".key", "-out", name + ".crt")
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=database",
            "-keyout", "postgres.key", "-out", "server.csr")
    (files / "server.cnf").write_text("subjectAltName=DNS:database\nbasicConstraints=critical,CA:FALSE\n"
                                      "keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n")
    openssl("x509", "-req", "-in", "server.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial",
            "-days", "1", "-extfile", "server.cnf", "-out", "postgres.crt")


def client_trust(trust):
    location = "/tls/oracle-wallet" if trust.is_dir() else "/tls/ca.crt"
    return [*mount(trust, location), "-e", "DB_CA=" + location]


def run_container(args, log, env, timeout):
    with tempfile.TemporaryDirectory(dir=log.parent) as temp, log.open("w") as stream:
        cid = Path(temp, "container.id")
        try:
            return subprocess.run([*args[:2], "--cidfile", str(cid.resolve()), *args[2:]],
                                  stdout=stream, stderr=subprocess.STDOUT, env=env, timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            # Stopping the foreground Docker client can leave its JVM attached to the fixture network.
            identity = cid.read_text().strip() if cid.exists() else ""
            if re.fullmatch(r"[a-f0-9]{64}", identity):
                subprocess.run(["docker", "rm", "-fv", identity], capture_output=True)
            raise


def run_probe(container, certificate, log, env, api, uri, mode, connect_only=False):
    trace = [] if connect_only else ["-Xlog:class+load=info:file=/proof/" + api + "-classes.log"]
    if connect_only and mode == "VERIFY_FULL" and uri.startswith("postgresql:"):
        # The PostgreSQL client wraps both certificate failures as a generic handshake exception.
        trace.append("-Djavax.net.debug=ssl:handshake")
    args = [*container, *client_trust(certificate), JDK, "java", "-Xmx400m", *trace,
            "-cp", "/bundle/app.jar:/bundle/lib/*", PROBE_PATH, "hibernate-" + api, uri, mode]
    if connect_only:
        args.append("connect-only")
    return run_container(args, log, env, timeout=180)


def check_tls_log(label, log):
    evidence = log.read_text()
    expected = {"alias-ca": r"^Connection control passed$",
                "wrong-host": r"No subject alternative DNS name matching alternate|ORA-17965:",
                "wrong-root": r"PKIX path building failed|unable to find valid certification path|ORA-29024:"}
    if not re.search(expected[label], evidence, re.IGNORECASE | re.MULTILINE):
        raise ValueError(f"{log}: missing TLS {label} evidence")


def identity_controls(container, uri, trusted, unrelated, env, out, api):
    results = {}
    for label, server, mode, root, success in (
            ("alias-ca", "alternate", "VERIFY_CA", trusted, True),
            ("wrong-host", "alternate", "VERIFY_FULL", trusted, False),
            ("wrong-root", "database", "VERIFY_FULL", unrelated, False)):
        log = out / (api + "-" + label + ".log")
        result = run_probe(container, root, log, env, api,
                           uri.replace("://database:", "://" + server + ":"), mode, connect_only=True)
        if (result.returncode == 0) != success:
            raise ValueError(f"{api} TLS {label} control returned exit {result.returncode}")
        check_tls_log(label, log)
        results[log.name] = file_sha(log)
    return results


def check_peer_reads(engine, api, output, observations, schema, enabled):
    observed = [line.split("\t")[1:] for line in output if line.startswith("ISO-PEER\t")]
    expected = [r for r in observations if enabled and r["requested"] in PEER_LEVELS[engine]]
    if [parts[0] for parts in observed] != [r["requested"] for r in expected]:
        raise ValueError(f"{api} missing or unexpected uncommitted-peer controls")
    for row, parts in zip(expected, observed, strict=True):
        requested, writer, reader, level, rcsi, snapshot, namespace, before, pending, seen, restored = parts
        if (not writer.isdecimal() or not reader.isdecimal() or min(int(reader), int(writer)) < 1 or writer == reader
                or namespace != schema or level != row["raw_isolation"]
                or rcsi != str(int(row.get("is_read_committed_snapshot_on", 0)))
                or snapshot != str(row.get("snapshot_isolation_state", 0))):
            raise ValueError(f"{api} uncommitted-peer control requires distinct physical sessions at the target isolation")
        exposed = requested == "READ UNCOMMITTED" and engine in ("sqlserver", "mysql", "mariadb")
        if (not before or pending != "uncommitted " + requested or before == pending or restored != before
                or seen != (pending if exposed else before)):
            raise ValueError(f"{api} unexpected uncommitted visibility or rollback at {requested}")
        row["uncommitted_peer"] = dict(writer_session=writer, reader_session=reader, before=before, pending=pending,
                                       observed=seen, after_rollback=restored, visible=exposed)


def isolation_rows(engine, api, log, levels, schema, peer_reads=False):
    observations = []
    output = log.read_text().splitlines()
    fields = ["requested", "session", "isolation", "rcsi", "snapshot", "visibility"]
    headers = [line.split("\t")[1:] for line in output if line.startswith("ISO-FIELDS\t")]
    if headers and headers != [[*fields, "schema"]]:
        raise ValueError(f"{api} unknown isolation witness format")
    lines = [line.split("\t")[1:] for line in output if line.startswith("ISO\t")]
    if [line[0] for line in lines] != list(levels):
        raise ValueError(f"{api} missing physical transaction observations for {levels}")
    for line in lines:
        data = dict(zip(headers[0] if headers else fields, line, strict=True))
        requested, session, raw, rcsi, snapshot, visibility = (data[key] for key in fields)
        if not session.isdigit() or int(session) < 1:
            raise ValueError(f"{api} missing physical transaction session")
        row = dict(requested=requested, session_id=session, raw_isolation=raw, visibility=visibility)
        if headers:
            if data["schema"] != schema:
                raise ValueError(f"{api} physical service schema differs from the target")
            row["schema"] = schema
        if engine == "sqlserver":
            if rcsi not in ("0", "1") or snapshot != "1":
                raise ValueError(f"{api} SQL Server row-versioning options differ from the isolation fixture")
            row.update(is_read_committed_snapshot_on=bool(int(rcsi)), snapshot_isolation_state=int(snapshot))
        if engine == "postgresql":
            expected_read = "new" if requested in ("READ UNCOMMITTED", "READ COMMITTED") else "original"
            if visibility != expected_read:
                raise ValueError(f"{api} PostgreSQL reread at {requested} differs from its committed-peer control")
        elif engine != "oracle" and visibility != "same":
            raise ValueError(f"{api} same-transaction reread changed without a peer commit")
        if engine == "oracle":
            if raw != "behavior" or visibility not in ("new", "original"):
                raise ValueError("missing Oracle two-session visibility witness")
            row.update(effective="READ COMMITTED" if visibility == "new" else "SERIALIZABLE",
                       isolation_source="concurrent committed change")
        else:
            row["effective"] = effective_isolation(engine, row)
        if row["effective"] != isolation(engine, requested)["expected_effective"]:
            raise ValueError(f"{api} observed different isolation: {row}")
        observations.append(row)
    check_peer_reads(engine, api, output, observations, schema, peer_reads)
    return observations


def batches_for(engine):
    if engine == "sqlserver":
        return [[v for v in LEVELS[engine] if v != "READ COMMITTED RCSI"], ["READ COMMITTED RCSI"]]
    return [LEVELS[engine]]


def workload_schema(engine):
    return {"postgresql": "public", "oracle": "TB_TWEET", "sqlserver": "dbo"}.get(engine, "tb_tweet")


def final_isolation_statement(engine, api):
    number = {"stage": 1, "mutiny": 2}[api]
    key = encoded_uuid(engine, uuid_text(2, 100 + number))
    owner = encoded_uuid(engine, uuid_text(1, number))
    edited = engine in ("postgresql", "oracle")
    title = f"hibernate-{api} {LEVELS[engine][-1]}" if edited else "isolation start"
    revision = len(LEVELS[engine]) if edited else 0
    return (f"SELECT COUNT(*) FROM reading_shelf WHERE id={key} AND owner_id={owner} "
            f"AND title='{title}' AND revision={revision};")


def check_levels(engine, server, api, uri, mode, container, trust, probe, env, out, number, peer_reads):
    profile = "hibernate-" + api
    schema = workload_schema(engine)
    identity = uuid_text(2, 100 + number)
    key, owner = encoded_uuid(engine, identity), encoded_uuid(engine, uuid_text(1, number))
    server.sql(f"INSERT INTO reading_shelf (id,owner_id,title,revision) "
               f"VALUES ({key},{owner},'isolation start',0);", "tweet")
    batches = batches_for(engine)
    if engine == "sqlserver":
        server.sql("ALTER DATABASE tb_tweet SET ALLOW_SNAPSHOT_ISOLATION ON;")
        server.sql("ALTER DATABASE tb_tweet SET READ_COMMITTED_SNAPSHOT OFF;")
    observations = []
    for batch_number, levels in enumerate(batches):
        if engine == "sqlserver" and batch_number:
            server.sql("ALTER DATABASE tb_tweet SET READ_COMMITTED_SNAPSHOT ON;")
        args = [*container, *client_trust(trust), *mount(probe, ISOLATION_PATH),
                JDK, "java", "-Xmx400m", "-cp", "/bundle/app.jar:/bundle/lib/*",
                ISOLATION_PATH, profile, uri, mode, identity, ",".join(levels), schema]
        if peer_reads:
            args.append(",".join(PEER_LEVELS[engine]))
        log = out / f"{api}-isolation-{batch_number}.log"
        run_container(args, log, env, timeout=180 + 45 * len(levels)).check_returncode()
        observations.extend(isolation_rows(engine, api, log, levels, schema, peer_reads))
    statement = final_isolation_statement(engine, api)
    kept = server.sql(statement, "tweet")
    if kept != "1":
        raise ValueError(f"{api} independent SQL did not find the expected committed isolation control")
    if peer_reads:
        (out / (api + "-after-rollback.json")).write_text(json.dumps({"sql": statement, "rows": int(kept)}, indent=2) + "\n")
    return observations


def loaded_libraries(profile, engine, register, class_log):
    loaded = {}
    classes = class_log.read_text()
    expected = list(gateway_libraries(profile, engine).values())
    if engine == "oracle":
        expected.append(("com.oracle.database.jdbc:ojdbc11", "oracle.jdbc.driver.T4CConnection"))
    for coordinate, cls in expected:
        lib = register["shared"][coordinate]
        origins = set(re.findall(r"\] " + re.escape(cls) + r" source: (\S+)", classes))
        if origins != {"file:/bundle/" + lib["path"]}:
            raise ValueError(f"{cls} expected in {lib['path']}, observed {sorted(origins)}")
        loaded[cls] = lib
    return loaded


def probe_commit(value):
    return subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "--verify", "--end-of-options", value + "^{commit}"],
                                   text=True).strip()


def check(engine, builds, out, check_isolation=False, peer_reads=False, isolation_revision=None):
    out.mkdir(parents=True, exist_ok=False)
    bundle = builds / "hibernate-stage-tweet"
    revision = (builds.parent / "source-commit.txt").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise ValueError("missing full bundle source revision")
    evidence = {"source_commit": revision, "engine": engine, "db_image": IMAGES[engine], "jdk_image": JDK, "profiles": {},
                "qualification_sha256": {name: file_sha(Path(__file__).with_name(name))
                                         for name in ("check_standalone_shelves.py", "plan.py", "register.py")}}
    if engine == "oracle":
        evidence["qualification_sha256"]["oracle_tls.py"] = file_sha(Path(oracle_tls.__file__))
    try:
        with tempfile.TemporaryDirectory(dir=out) as temp, ExitStack() as stack:
            files = Path(temp)
            probe = files / "ShelfTransactionProbe.java"
            probe.write_bytes(subprocess.check_output(["git", "-C", str(ROOT), "show", revision + ":" + SOURCE]))
            evidence["probe_sha256"] = file_sha(probe)
            if check_isolation:
                isolation_revision = probe_commit(isolation_revision or revision)
                evidence["isolation_probe_commit"] = isolation_revision
                evidence["check_uncommitted"] = peer_reads
                isolation_probe = files / "ShelfIsolationProbe.java"
                isolation_probe.write_bytes(subprocess.check_output(["git", "-C", str(ROOT), "show", isolation_revision + ":" + ISOLATION_SOURCE]))
                evidence["isolation_probe_sha256"] = file_sha(isolation_probe)
            server_certificate(files)
            network = docker("network", "create", "tb-standalone-" + uuid4().hex[:12])
            stack.callback(docker, "network", "rm", network)
            server = Server(engine)
            stack.callback(server.close)
            server.start()
            docker("network", "connect", "--alias", "database", "--alias", "alternate", network, server.container)
            tls_setup = {"postgresql": postgres_tls, "mysql": innodb_tls, "mariadb": innodb_tls, "sqlserver": sqlserver_tls}
            if engine in tls_setup:
                tls_setup[engine](server, files)
            trust, unrelated = files / "ca.crt", files / "unrelated.crt"
            if engine == "oracle":
                oracle_tls.install(server, files, files)
                trust = oracle_tls.pem_wallet(files / "oracle-wallet", trust)
                unrelated = oracle_tls.pem_wallet(files / "unrelated-wallet", unrelated)
                evidence["wallet_utility_sha256"] = oracle_tls.PKI_SHA256
            mode = "VERIFY_FULL"
            evidence["db_version"] = server.sql(VERSION[engine])
            server.provision("tweet")
            for sql in migrations(engine, "tweet").values():
                server.sql(sql, "tweet")
            uri = {"mariadb": "mariadb://database:3306/tb_tweet", "oracle": "oracle://database:2484/FREEPDB1"}.get(engine, URLS[engine])
            env = {**os.environ, "DB_PASSWORD": server.password}
            container = ["docker", "run", "--rm", "--network", network, "--cpus", "1", "--memory", "896m",
                         *mount(bundle, "/bundle"), *mount(probe, PROBE_PATH),
                         "--mount", f"type=bind,src={out.resolve()},dst=/proof",
                         "-e", "DB_USER=" + USERS[engine], "-e", "DB_PASSWORD"]
            for n, api in enumerate(("stage", "mutiny"), 1):
                profile = "hibernate-" + api
                register = verify(bundle, bundle / "runtime-tree.json", profile, engine, "tweet")
                (out / (api + "-register.json")).write_text(json.dumps(register, indent=2, sort_keys=True) + "\n")
                key = encoded_uuid(engine, uuid_text(2, n))
                owner = encoded_uuid(engine, uuid_text(1, n))
                server.sql(f"INSERT INTO reading_shelf (id,owner_id,title,revision) VALUES "
                           f"({key},{owner},'{profile} original',0);", "tweet")
                log = out / (api + ".log")
                run_probe(container, trust, log, env, api, uri, mode).check_returncode()
                measured = log.read_text().splitlines()
                transport, = (line.split(": ", 1)[1] for line in measured if line.startswith("Transport: "))
                jdk, = (line[5:] for line in measured if line.startswith("JDK: "))
                if jdk != PINS["jdk"]["vendor"] + " " + PINS["jdk"]["runtime"]:
                    raise ValueError("workload JDK mismatch: " + jdk)
                kept = server.sql(f"SELECT COUNT(*) FROM reading_shelf WHERE id={key} AND owner_id={owner} "
                                  f"AND title='{profile} committed' AND revision=1;", "tweet")
                rolled_back = server.sql(f"SELECT COUNT(*) FROM reading_shelf WHERE title IN ('stale edit','{profile} transient');", "tweet")
                if (kept, rolled_back) != ("1", "0"):
                    raise ValueError(f"independent SQL disagrees with {profile} commit or rollback")
                class_log = out / (api + "-classes.log")
                loaded = loaded_libraries(profile, engine, register, class_log)
                evidence["profiles"][api] = {"jdk": jdk, "requested_tls_mode": mode, "server_transport": transport, "loaded": loaded, "committed_revision": 1,
                                             "stale_or_rolled_back_rows": 0, "class_log_sha256": file_sha(class_log),
                                             "register_sha256": file_sha(out / (api + "-register.json"))}
                evidence["profiles"][api]["control_logs"] = identity_controls(container, uri, trust, unrelated, env, out, api)
                evidence["profiles"][api]["identity_controls"] = TLS_CONTROLS
                if check_isolation:
                    evidence["profiles"][api]["isolation"] = check_levels(
                        engine, server, api, uri, mode, container, trust, isolation_probe, env, out, n, peer_reads)
                    if peer_reads:
                        evidence["profiles"][api]["after_rollback_sha256"] = file_sha(out / (api + "-after-rollback.json"))
            if engine == "oracle":
                evidence["stock_transport"] = oracle_tls.stock_controls(container, trust, unrelated, env, out)
    except Exception as exc:
        evidence["error"] = str(exc)
        raise
    finally:
        (out / "receipt.json").write_text(json.dumps(evidence, indent=2) + "\n")


def inventory(builds, paths, require_peer_reads=False):
    source = (builds.parent / "source-commit.txt").read_text().strip()
    bundle = builds / "hibernate-stage-tweet"
    transaction_sha = sha256(subprocess.check_output(["git", "-C", str(ROOT), "show", source + ":" + SOURCE])).hexdigest()
    probe_revisions = set()
    seen = set()
    rows = []
    for path in paths:
        receipt = json.loads(path.read_bytes())
        engine = receipt["engine"]
        iso_revision = receipt.get("isolation_probe_commit", source)
        if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", iso_revision):
            raise ValueError(f"{path}: invalid isolation-probe commit")
        probe_revisions.add(iso_revision)
        iso_sha = sha256(subprocess.check_output(["git", "-C", str(ROOT), "show", iso_revision + ":" + ISOLATION_SOURCE])).hexdigest()
        peer_reads = receipt.get("check_uncommitted", False)
        if (engine in seen or engine not in VERTX_CLIENTS or receipt.get("error") or receipt["source_commit"] != source
                or set(receipt["profiles"]) != {"stage", "mutiny"} or receipt["db_image"] != IMAGES[engine]
                or not receipt["db_version"] or receipt["jdk_image"] != JDK or receipt["probe_sha256"] != transaction_sha
                or receipt["isolation_probe_sha256"] != iso_sha or type(peer_reads) is not bool
                or (require_peer_reads and not peer_reads) or len(probe_revisions) != 1):
            raise ValueError(f"{path}: missing or mismatched native database, application or probe")
        seen.add(engine)
        digest = file_sha(path)
        for api, proof in sorted(receipt["profiles"].items()):
            host = "hibernate-" + api
            reg = verify(bundle, bundle / "runtime-tree.json", host, engine, "tweet")
            reg_path = path.with_name(api + "-register.json")
            log = path.with_name(api + "-classes.log")
            loaded = loaded_libraries(host, engine, reg, log)
            class_sha = file_sha(log)
            run = path.with_name(api + ".log").read_text().splitlines()
            jdk = PINS["jdk"]["vendor"] + " " + PINS["jdk"]["runtime"]
            if (reg != json.loads(reg_path.read_bytes()) or file_sha(reg_path) != proof["register_sha256"] or loaded != proof["loaded"]
                    or proof.get("class_log_sha256", class_sha) != class_sha or proof["jdk"] != jdk or "JDK: " + jdk not in run
                    or "Transport: " + proof["server_transport"] not in run or proof["requested_tls_mode"] != "VERIFY_FULL"
                    or (proof["committed_revision"], proof["stale_or_rolled_back_rows"]) != (1, 0)
                    or proof.get("identity_controls") != TLS_CONTROLS):
                raise ValueError(f"{path}: missing or mismatched {api} package, class, transaction or TLS evidence")
            controls = {}
            for label in ("alias-ca", "wrong-host", "wrong-root"):
                control = path.with_name(api + "-" + label + ".log")
                check_tls_log(label, control)
                controls[control.name] = file_sha(control)
            if controls != proof["control_logs"]:
                raise ValueError(f"{path}: {api} certificate control log changed")
            rollback_sha = ""
            if peer_reads:
                statement = path.with_name(api + "-after-rollback.json")
                rollback_sha = file_sha(statement)
                if (rollback_sha != proof["after_rollback_sha256"] or
                        json.loads(statement.read_bytes()) != {"sql": final_isolation_statement(engine, api), "rows": 1}):
                    raise ValueError(f"{path}: independent SQL after rollback changed")
            observed = []
            for i, batch in enumerate(batches_for(engine)):
                raw = path.with_name(f"{api}-isolation-{i}.log")
                group = isolation_rows(engine, api, raw, batch, workload_schema(engine), peer_reads)
                raw_digest = file_sha(raw)
                observed.extend(group)
                for setting in group:
                    rows.append({"engine": engine, "api": host, "requested": setting["requested"], "effective": setting["effective"],
                                 "database_session": setting["session_id"], "schema": setting["schema"], "reread": setting["visibility"],
                                 "raw_isolation": setting["raw_isolation"], "read_committed_snapshot_on": setting.get("is_read_committed_snapshot_on", ""),
                                 "snapshot_isolation_state": setting.get("snapshot_isolation_state", ""), "transport": proof["server_transport"],
                                 "committed_revision": proof["committed_revision"], "stale_or_rolled_back_rows": proof["stale_or_rolled_back_rows"],
                                 "database": receipt["db_version"], "database_image": receipt["db_image"], "jdk": jdk, "application_commit": source,
                                 "application_sha256": reg["packages"]["app.jar"], "tree_sha256": reg["tree_sha256"],
                                 "loaded": json.dumps(loaded, sort_keys=True), "class_log_sha256": class_sha,
                                 "tls_control_logs": json.dumps(controls, sort_keys=True), "isolation_log_sha256": raw_digest,
                                 "isolation_probe_commit": iso_revision, "isolation_probe_sha256": iso_sha,
                                 "uncommitted_peer": json.dumps(setting["uncommitted_peer"], sort_keys=True) if "uncommitted_peer" in setting else "",
                                 "after_rollback_sha256": rollback_sha,
                                 "receipt": str(path), "receipt_sha256": digest})
            if observed != proof.get("isolation"):
                raise ValueError(f"{path}: {api} isolation observations differ from the original transaction logs")
    if seen != set(VERTX_CLIENTS):
        raise ValueError("the isolation inventory needs one receipt for each of the five engines")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--engine", choices=VERTX_CLIENTS)
    modes.add_argument("--inventory", type=Path, nargs="+", help="recheck all five engine receipts and print one row per API and isolation")
    parser.add_argument("--bundles", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--check-isolation", action="store_true", help="check the live isolation inside mapped Stage and Mutiny transactions")
    parser.add_argument("--check-uncommitted", action="store_true", help="also check a live peer read during a rolled-back write on two physical sessions per API")
    parser.add_argument("--isolation-probe-revision", help="use the isolation test from this commit with the original registered application packages")
    args = parser.parse_args()
    if args.inventory:
        if args.out or args.check_isolation or args.isolation_probe_revision:
            parser.error("--inventory reads the existing isolation receipts and writes its CSV to standard output")
        try:
            result = inventory(args.bundles, args.inventory, args.check_uncommitted)
        except (KeyError, OSError, ValueError) as err:
            parser.error(str(err))
        writer = csv.DictWriter(sys.stdout, fieldnames=result[0])
        writer.writeheader()
        writer.writerows(result)
    else:
        if not args.out:
            parser.error("--engine needs a fresh --out directory")
        if args.isolation_probe_revision and not (args.check_isolation or args.check_uncommitted):
            parser.error("--isolation-probe-revision requires an isolation check")
        check(args.engine, args.bundles, args.out, args.check_isolation or args.check_uncommitted,
              args.check_uncommitted, args.isolation_probe_revision)
