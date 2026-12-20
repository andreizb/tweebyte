"""Exercise the real Spring Data R2DBC user repository and verify its committed state separately."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from catalog import ENGINES, JOOQ_ENGINES, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_users import JDBC, JDK, extract_user_source
from register import file_sha, PINS
from schema import encoded_uuid, migrations

URLS = {"postgresql": "r2dbc:postgresql://127.0.0.1:5432/tb_user", "mysql": "r2dbc:mysql://127.0.0.1:3306/tb_user?sslMode=DISABLED&allowPublicKeyRetrieval=true",
        "mariadb": "r2dbc:mariadb://127.0.0.1:3306/tb_user", "oracle": "r2dbc:oracle://127.0.0.1:1521/FREEPDB1",
        "sqlserver": "r2dbc:mssql://127.0.0.1:1433/tb_user?ssl=true&trustServerCertificate=true"}


def qualified(engine, dest, cache, host, observer):
    if host == "jooq" and engine not in JOOQ_ENGINES:
        raise ValueError(f"the packaged jOOQ edition does not include {engine}")
    dest.mkdir(parents=True, exist_ok=False)
    observer = observer.resolve()
    if not observer.is_file():
        raise ValueError("build the qualification observer first")
    server = Server(engine)
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    receipt = {"engine": engine, "host": host, "image": IMAGES[engine], "jdk_image": JDK, "source_commit": revision,
               "observer_sha256": file_sha(observer)}
    snapshot = tempfile.TemporaryDirectory(dir=dest)
    try:
        sources = ("backend/reactive/jooq-persistence/src/main",) if host == "jooq" else ()
        module = extract_user_source(revision, snapshot.name, "reactive", sources)
        server.start()
        server.provision("user")
        for sql in migrations(engine, "user").values():
            server.sql(sql, "user")
        generated_id = "ae108361-dc20-453d-8417-a893b868b115"
        if host == "jooq":
            key_type = "UUID" if engine == "postgresql" else "BINARY(16)"
            source = encoded_uuid(engine, "ae108361-dc20-453d-8417-a893b868b116")
            server.sql(f"CREATE TABLE jooq_value_check (id {key_type} PRIMARY KEY,label varchar(40),document JSON);\n"
                       f"INSERT INTO jooq_value_check VALUES ({source},'json-source','[\"{generated_id}\",\"{generated_id}\"]');", "user")
        receipt["version"] = server.sql(VERSION[engine])
        cmd = ["docker", "run", "--rm", "--cpus", "1", "--memory", "1792m", "--network", "container:" + server.container,
               "--mount", f"type=bind,src={module.parent},dst=/src", "--mount", f"type=bind,src={cache.resolve()},dst=/root/.m2",
               "--mount", f"type=bind,src={dest.resolve()},dst=/proof", "-w", "/src/user-service", "-e", "MAVEN_OPTS=-Xmx640m",
               "--mount", f"type=bind,src={observer},dst=/qualification.jar,readonly",
               "-e", "TWEEBYTE_USER_R2DBC_URL=" + URLS[engine], "-e", "TWEEBYTE_USER_DB_USER=" + JDBC[engine][1],
               "-e", "TWEEBYTE_USER_DB_PASSWORD", "-e", "TWEEBYTE_DATABASE_ENGINE=" + engine, "-e", "TWEEBYTE_BINARY_UUID=" + str(engine in ("oracle", "mysql", "mariadb")).lower(),
               "-e", "TWEEBYTE_USER_PROVIDER=" + host, JDK]
        profile = "-Pphase-b,jooq" if host == "jooq" else "-Pphase-b"
        command = [*cmd, "./mvnw", "-B", "-ntp", profile, "-Dtest=NativeReactiveUserDatabaseTests",
                   "-DargLine=-javaagent:/qualification.jar -XX:StartFlightRecording=filename=/proof/entry.jfr,settings=profile,dumponexit=true -Xlog:class+load=info:file=/proof/classes.log", "test"]
        env = {**os.environ, "TWEEBYTE_USER_DB_PASSWORD": server.password}
        with (dest / "functional.log").open("w") as out:
            if subprocess.run(command, stdout=out, stderr=subprocess.STDOUT, env=env).returncode:
                raise ValueError("native R2DBC repository check failed; see functional.log")
        xml, = (module / "target/surefire-reports").glob("TEST-*.NativeReactiveUserDatabaseTests.xml")
        shutil.copyfile(xml, dest / "tests.xml")
        receipt["report_sha256"] = file_sha(dest / "tests.xml")
        suite = ET.parse(xml).getroot()
        if suite.get("tests") != "1" or any(int(suite.get(k, 0)) for k in ("errors", "failures", "skipped")):
            raise ValueError("reactive repository test was skipped or failed")
        data = subprocess.check_output([*cmd, "jfr", "print", "--json", "--events", "ro.tweebyte.PhaseBCall", "/proof/entry.jfr"], env=env)
        events = [row["values"] for row in json.loads(data)["recording"]["events"]]
        calls = [e for e in events if e["layer"] == "repository" and e["method"] == "save"
                 and e["threadName"].startswith("native-user") and not e["virtual"]]
        driver, = [key for key in PINS["drivers"][engine] if "r2dbc" in key]
        artifact = driver.split(":")[1]
        version = PINS["drivers"][engine][driver]
        repository = cache.resolve() / "repository"
        if host == "jooq":
            jooq = PINS["shared"]["org.jooq:jooq"]
            provider = Path("org/jooq/jooq") / jooq / ("jooq-" + jooq + ".jar")
            entries = [e for e in events if e["layer"] == "jooq" and e["owner"] == "org.jooq.impl.DefaultDSLContext"]
            methods = Counter(e["method"] for e in entries)
            forwarded = sum(e["layer"] == "store" and e["owner"] == "ro.tweebyte.persistence.jooq.JooqStatement"
                            and e["method"] == "execute" for e in events)
            if not forwarded or not {"query", "resultQuery"} <= methods.keys() or any(
                    not e["jar"].endswith("/" + provider.as_posix()) for e in entries):
                raise ValueError("the jOOQ statement, read, write or pinned provider is missing from the trace")
            receipt["jooq"] = {"coordinate": "org.jooq:jooq", "version": jooq, "sha256": file_sha(repository / provider),
                               "methods": dict(methods), "forwarded_statements": forwarded}
        active = [e for e in events if e["layer"] == "driver" and ("/" + artifact + "/") in e["jar"]]
        if not calls or not active:
            raise ValueError("missing Netty repository entry or native R2DBC driver trace")
        jar = repository.joinpath(*driver.split(":")[0].split("."), artifact, version, f"{artifact}-{version}.jar")
        if any(not e["jar"].endswith("/" + jar.relative_to(repository).as_posix()) for e in active):
            raise ValueError("R2DBC driver trace resolved a different runtime version")
        repository_threads = sorted({e["threadName"] for e in events if e["layer"] == "repository"})
        if "main" in repository_threads:
            raise ValueError("a repository call entered on the test runner thread")
        receipt["repository_threads"] = repository_threads
        receipt["repository_caller"] = sorted({e["threadName"] for e in calls})
        receipt["r2dbc_driver"] = {"coordinate": driver, "version": version, "sha256": file_sha(jar),
                                   "threads": sorted({e["threadName"] for e in active}),
                                   "classes": sorted({e["owner"] for e in active})}
        receipt["independent_user_count"] = int(server.sql("SELECT COUNT(*) FROM users;", "user"))
        receipt["independent_committed_user"] = int(server.sql(
            "SELECT COUNT(*) FROM users WHERE user_name='reactiveuser' AND biography='committed' AND id="
            + encoded_uuid(engine, "ae108361-dc20-453d-8417-a893b868b113") + ";", "user"))
        if host == "jooq":
            receipt["independent_returned_key"] = int(server.sql(
                f"SELECT COUNT(*) FROM jooq_value_check WHERE id={encoded_uuid(engine, generated_id)} AND label='returned';", "user"))
            if receipt["independent_returned_key"] != 1:
                raise ValueError("the returned row is absent from the committed database")
        if receipt["independent_user_count"] != 1 or receipt["independent_committed_user"] != 1:
            raise ValueError("independent SQL could not verify commit, rollback and delete")
    except Exception as ex:
        receipt["error"] = str(ex)
        raise
    finally:
        try:
            server.close()
        finally:
            snapshot.cleanup()
            (dest / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", required=True, choices=ENGINES)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--host", choices=("spring-r2dbc", "jooq"), default="spring-r2dbc")
    cli.add_argument("--observer", type=Path, default=ROOT / "testing/phase_b/observer/target/phase-b-observer-1.0.0.jar")
    cli.add_argument("--cache", type=Path, default=ROOT / "testing-results/phase-b-preparation/m2")
    a = cli.parse_args()
    qualified(a.engine, a.out, a.cache, a.host, a.observer)
