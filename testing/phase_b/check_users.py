"""Qualify user and media persistence on both callers with a real migrated database and a JFR trace per API."""
import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from zlib import crc32

from catalog import ENGINES, ROOT
from check_fixture import IMAGES, Server, VERSION
from register import file_sha
from schema import migrations

JDK = "eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125"
JDBC = {
    "postgresql": ("jdbc:postgresql://127.0.0.1:5432/tb_user", "postgres"),
    "oracle": ("jdbc:oracle:thin:@//127.0.0.1:1521/FREEPDB1", "tb_user"),
    "sqlserver": ("jdbc:sqlserver://127.0.0.1:1433;databaseName=tb_user;encrypt=true;trustServerCertificate=true", "sa"),
    "mysql": ("jdbc:mysql://127.0.0.1:3306/tb_user?allowPublicKeyRetrieval=true&sslMode=DISABLED", "root"),
    "mariadb": ("jdbc:mariadb://127.0.0.1:3306/tb_user", "root"),
}


APIS = ("spring-jpa", "entity-manager", "hibernate-session")
MEDIA_METHODS = {"save", "findById", "existsById", "findByChecksum", "findStaleIds",
                 "findReferencedSourceMediaIds", "deleteAllByIdInBatch"}
JDBC_PACKAGES = {"postgresql": "org.postgresql.", "oracle": "oracle.jdbc.", "sqlserver": "com.microsoft.sqlserver.jdbc.",
                 "mysql": "com.mysql.cj.", "mariadb": "org.mariadb.jdbc."}


def caller_entries(events, engine, api, caller):
    name = f"qualification-{api}-{caller}"
    selected = [event for event in events if event["threadName"] == name]
    if not selected or any(event["virtual"] != (caller == "virtual") for event in selected):
        raise ValueError(f"{name} did not use the requested caller at persistence entry")
    methods = {}
    drivers = set()
    for event in selected:
        if event["layer"] == "driver":
            if not event["owner"].startswith(JDBC_PACKAGES[engine]):
                raise ValueError(f"{name} used an unexpected JDBC driver: {event['owner']}")
            drivers.add((event["owner"], event["jar"], event["isolation"]))
        elif event["layer"] in ("store", "repository"):
            owner = event["owner"].rsplit(".", 1)[-1]
            methods.setdefault((event["layer"], owner), set()).add(event["method"])
    if api == "spring-jpa":
        required = {("repository", "MediaAssetRepository"): MEDIA_METHODS,
                    ("repository", "UserRepository"): {"save", "findByEmail", "searchUsers", "deleteById"}}
        unexpected = {owner for layer, owner in methods if layer == "store"}
    else:
        prefix = "Hibernate" if api == "hibernate-session" else "EntityManager"
        required = {("store", "OrmMediaAssetStore"): MEDIA_METHODS,
                    ("store", prefix + "MediaAssetStore"): {"select", "find", "persist", "merge", "deleteIds"},
                    ("store", prefix + "UserStore"): {"select", "find", "persist", "merge", "remove"}}
        unexpected = {owner for layer, owner in methods if layer == "repository" or
                      owner not in ("OrmUserStore", "OrmMediaAssetStore", prefix + "UserStore", prefix + "MediaAssetStore")}
    missing = {owner: sorted(needed - methods.get((layer, owner), set())) for (layer, owner), needed in required.items()
               if not needed <= methods.get((layer, owner), set())}
    if not drivers or unexpected or missing:
        raise ValueError(f"{name} trace mismatch: missing={missing}, unexpected={sorted(unexpected)}, drivers={len(drivers)}")
    return {"thread": name, "virtual": caller == "virtual", "entries": [
        {"layer": layer, "class": owner, "methods": sorted(names)} for (layer, owner), names in sorted(methods.items())],
        "driver": [{"class": owner, "jar": jar, "isolation": level} for owner, jar, level in sorted(drivers)]}


def verify_media(server, api, caller):
    label = f"qualification-{api}-{caller}"
    original, preview = (f"{label}-{suffix}".encode() for suffix in ("original", "preview"))
    def hex_data(alias):
        column = alias + ".data"
        return {"postgresql": f"UPPER(encode({column},'hex'))", "oracle": f"RAWTOHEX(DBMS_LOB.SUBSTR({column},2000,1))",
                "sqlserver": f"CONVERT(varchar(max),{column},2)"}.get(server.engine, f"HEX({column})")
    match = server.sql(f"SELECT COUNT(*) FROM media_assets p JOIN media_assets o ON p.source_media_id=o.id "
                       f"WHERE o.checksum={crc32(original)} AND p.checksum={crc32(preview)} "
                       f"AND p.content_type='application/octet-stream' AND o.size_bytes={len(original)} "
                       f"AND p.size_bytes={len(preview)} AND {hex_data('o')}='{original.hex().upper()}' "
                       f"AND {hex_data('p')}='{preview.hex().upper()}';", "user")
    if int(match) != 1:
        raise ValueError(f"independent SQL did not find the committed media bytes and source reference for {label}")
    return {"original_crc32": crc32(original), "preview_crc32": crc32(preview), "verified_pairs": int(match)}


def extract_user_source(revision, directory, stack="async", extra=()):
    module = f"backend/{stack}/user-service"
    archive = subprocess.check_output(["git", "-C", str(ROOT), "archive", revision, module, *extra])
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(directory, filter="data")
    return Path(directory).resolve() / module


def qualified(engine, dest, cache, observer):
    dest.mkdir(parents=True, exist_ok=False)
    observer = observer.resolve()
    if not observer.is_file():
        raise ValueError("build the qualification observer first")
    server = Server(engine)
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    receipt = {"engine": engine, "image": IMAGES[engine], "jdk_image": JDK, "source_commit": revision,
               "observer_sha256": file_sha(observer)}
    snapshot = tempfile.TemporaryDirectory(dir=dest)
    try:
        source = extract_user_source(revision, snapshot.name)
        server.start()
        server.provision("user")
        for sql in migrations(engine, "user").values():
            server.sql(sql, "user")
        receipt["version"] = server.sql(VERSION[engine])
        jdbc, user = JDBC[engine]
        env = {**os.environ, "TWEEBYTE_USER_DB_PASSWORD": server.password}
        cmd = ["docker", "run", "--rm", "--network", "container:" + server.container, "--cpus", "1", "--memory", "1792m",
               "--mount", f"type=bind,src={source},dst=/src",
               "--mount", f"type=bind,src={cache.resolve()},dst=/root/.m2",
               "--mount", f"type=bind,src={observer},dst=/qualification.jar,readonly",
               "--mount", f"type=bind,src={dest.resolve()},dst=/proof", "--workdir", "/src",
               "-e", "MAVEN_OPTS=-Xmx640m", "-e", "TWEEBYTE_USER_DB_PASSWORD", "-e", "TWEEBYTE_USER_JDBC_URL=" + jdbc,
               "-e", "TWEEBYTE_USER_DB_USER=" + user]
        if engine in ("mysql", "mariadb", "oracle"):
            cmd += ["-e", "TWEEBYTE_USER_UUID_TYPE=BINARY"]
        command = [*cmd, JDK, "./mvnw", "-B", "-ntp", "-Pphase-b", "-Dtest=NativeUserStoreDatabaseTests",
                   "-DargLine=-javaagent:/qualification.jar -XX:StartFlightRecording=filename=/proof/entry.jfr,settings=profile,dumponexit=true",
                   "test"]
        with (dest / "functional.log").open("w") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env)
        report = source / "target/surefire-reports/TEST-ro.tweebyte.userservice.repository.NativeUserStoreDatabaseTests.xml"
        if report.is_file():
            (dest / "tests.xml").write_bytes(report.read_bytes())
            receipt["report_sha256"] = file_sha(report)
            suite = ET.parse(report).getroot()
            receipt["tests"] = {k: int(suite.get(k, 0)) for k in ("tests", "failures", "errors", "skipped")}
        if (dest / "entry.jfr").is_file():
            receipt["jfr_sha256"] = file_sha(dest / "entry.jfr")
        if result.returncode:
            raise RuntimeError("native store functional check failed; see functional.log")
        if receipt.get("tests") != {"tests": 1, "failures": 0, "errors": 0, "skipped": 0}:
            raise ValueError("missing or skipped real-server native store test")
        data = subprocess.check_output([*cmd, JDK, "jfr", "print", "--json", "--events", "ro.tweebyte.PhaseBCall",
                                       "/proof/entry.jfr"], env=env)
        events = [e["values"] for e in json.loads(data)["recording"]["events"]]
        receipt["observed"] = {caller: {api: caller_entries(events, engine, api, caller) for api in APIS}
                               for caller in ("platform", "virtual")}
        receipt["committed_media"] = {caller: {api: verify_media(server, api, caller) for api in APIS}
                                      for caller in ("platform", "virtual")}
        if int(server.sql("SELECT COUNT(*) FROM users;", "user")) != 0 or int(
                server.sql("SELECT COUNT(*) FROM media_assets;", "user")) != 13:
            raise ValueError("independent SQL found unexpected rows after the user and media transactions")
        receipt["independent_user_count"] = 0
        receipt["independent_media_count"] = 13
    except Exception as err:
        receipt["error"] = str(err)
        raise
    finally:
        try:
            server.close()
        finally:
            snapshot.cleanup()
            (dest / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", choices=ENGINES, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--observer", type=Path, default=ROOT / "testing/phase_b/observer/target/phase-b-observer-1.0.0.jar")
    cli.add_argument("--cache", type=Path, default=ROOT / "testing-results/phase-b-preparation/m2")
    args = cli.parse_args()
    qualified(args.engine, args.out, args.cache, args.observer)
