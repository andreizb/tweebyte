"""Exercise Spring Data R2DBC composite IDs against the tweet service's migrated bookmark table."""
import argparse
from collections import Counter
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from zipfile import ZipFile

from catalog import ENGINES, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_gateway_collections import mount
from check_gateway_social import loaded_profile
from check_reactive_users import URLS
from check_users import JDBC, JDK
from portable import uuid_text
from register import PINS, file_sha, verify
from schema import encoded_uuid, migrations

PROBE = ROOT / "testing/phase_b/r2dbc/BookmarkKeyProbe.java"
KEYS = [uuid_text(2, n) for n in (1, 2)] + [uuid_text(3, n) for n in (1, 2)]
CLASSPATH = "/probe:/bundle/BOOT-INF/classes:/bundle/BOOT-INF/lib/*"


def committed_slots(server, ids):
    a, b, x, y = ids
    expected = {(a, x): 0, (a, y): 2, (b, y): 1}
    for (shelf, tweet), slot in expected.items():
        count = server.sql(f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={shelf} AND tweet_id={tweet} AND slot={slot};", "tweet")
        if int(count) != 1:
            raise ValueError(f"{server.engine}: independent SQL differs for a committed bookmark at slot {slot}")
    if int(server.sql("SELECT COUNT(*) FROM shelf_entry;", "tweet")) != 3:
        raise ValueError("the composite-key delete left the wrong number of bookmarks")
    return [{"shelf": KEYS[i], "tweet": KEYS[j], "slot": slot} for i, j, slot in ((0, 2, 0), (0, 3, 2), (1, 3, 1))]


def run_engine(engine, dest, files, observer, reg, base):
    dest.mkdir()
    server = Server(engine)
    proof = {**base, "engine": engine, "db_image": IMAGES[engine]}
    try:
        server.start()
        server.provision("tweet")
        for migration in migrations(engine, "tweet").values():
            server.sql(migration, "tweet")
        proof["db_version"] = server.sql(VERSION[engine])
        ids = [encoded_uuid(engine, key) for key in KEYS]
        a, b, x, y = ids
        owner = encoded_uuid(engine, uuid_text(1, 1))
        statements = [f"INSERT INTO reading_shelf(id,owner_id,title,revision) VALUES ({s},{owner},'Compound key',0);" for s in (a, b)]
        statements += [f"INSERT INTO tweets(id,user_id,version,content,created_at) VALUES ({t},{owner},0,'Synthetic post',CURRENT_TIMESTAMP);" for t in (x, y)]
        statements += [f"INSERT INTO shelf_entry(shelf_id,tweet_id,slot) VALUES ({s},{t},{slot});" for s, t, slot in ((a, x, 0), (a, y, 1), (b, x, 0))]
        server.sql("\n".join(statements), "tweet")
        command = ["docker", "run", "--rm", "--network", "container:" + server.container, "--cpus", "1",
                   *mount(files, "/bundle"), *mount(files / "probe", "/probe"), *mount(observer, "/observer.jar"),
                   "--mount", f"type=bind,src={dest.resolve()},dst=/proof", "-e", "SPRING_R2DBC_PASSWORD",
                   "-e", "SPRING_R2DBC_URL=" + URLS[engine].replace("tb_user", "tb_tweet"),
                   "-e", "SPRING_R2DBC_USERNAME=" + JDBC[engine][1].replace("tb_user", "tb_tweet"),
                   JDK, "java", "-Xmx384m", "-Dspring.config.name=bookmark-key-control",
                   "-Dtweebyte.database.engine=" + engine, "-Dtweebyte.database.binary-uuid=" + str(engine in ("oracle", "mysql", "mariadb")).lower(),
                   "-javaagent:/observer.jar", "-XX:StartFlightRecording=filename=/proof/operations.jfr,settings=profile",
                   "-Xlog:class+load=info:file=/proof/classes.log", "-cp", CLASSPATH, "ro.tweebyte.verification.BookmarkKeyProbe", *KEYS]
        log = dest / "operations.log"
        with log.open("w") as stream:
            subprocess.run(command, env={**os.environ, "SPRING_R2DBC_PASSWORD": server.password}, stdout=stream, stderr=subprocess.STDOUT, check=True)
        messages = log.read_text().splitlines()
        if ("Composite bookmark operations passed" not in messages
                or "JDK " + PINS["jdk"]["vendor"] + " " + PINS["jdk"]["runtime"] not in messages):
            raise ValueError("the expected JDK or completed bookmark checks are missing")
        proof["committed_bookmarks"] = committed_slots(server, ids)
        proof["loaded"] = loaded_profile("spring-r2dbc", engine, dest / "classes.log", reg)
        recording = dest / "operations.jfr"
        raw = subprocess.check_output(["docker", "run", "--rm", "--network", "none", *mount(recording, "/operations.jfr"),
            "--entrypoint", "jfr", JDK, "print", "--json", "--stack-depth", "1", "--events", "ro.tweebyte.PhaseBCall", "/operations.jfr"])
        events = [entry["values"] for entry in json.loads(raw)["recording"]["events"]]
        calls = [ev for ev in events if ev["layer"] == "repository" and ev["owner"] == "org.springframework.data.repository.reactive.ReactiveCrudRepository"]
        counts = Counter(ev["method"] for ev in calls)
        driver = Path(proof["loaded"]["driver"]["path"]).name
        physical = [ev for ev in events if ev["layer"] == "driver" and ev["jar"].endswith("/" + driver)]
        if (set(counts) != {"findAllById", "existsById", "save", "findById", "deleteById"} or not physical
                or not any(ev["method"] == "findAllById" and ev["threadName"].startswith("bookmark-key") for ev in calls)):
            raise ValueError(f"generated repository caller or physical driver missing: {dict(counts)}, {len(physical)} driver calls")
        proof.update(status="passed", jdk=PINS["jdk"], methods=dict(counts), physical_driver_calls=len(physical),
                     repository_threads=sorted({ev["threadName"] for ev in calls}), jfr_sha256=file_sha(recording))
    except Exception as error:
        proof.update(status="failed", error=str(error))
        raise
    finally:
        try:
            server.close()
        finally:
            (dest / "receipt.json").write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")


def export_register(engines, dest):
    rows = []
    for engine in engines:
        path = dest / engine / "receipt.json"
        r = json.loads(path.read_bytes())
        if r["engine"] != engine:
            raise ValueError(f"{path}: wrong engine")
        loaded = r.get("loaded", {})
        if r["status"] == "passed" and file_sha(path.parent / "operations.jfr") != r["jfr_sha256"]:
            raise ValueError(f"{path}: composite-key recording changed")
        rows.append((engine, r["status"], r.get("db_version"), r["db_image"], r["source_commit"], r["tweet_jar_sha256"],
                     r["tree_sha256"], r["probe_sha256"], json.dumps(loaded, sort_keys=True), json.dumps(r.get("methods"), sort_keys=True),
                     json.dumps(r.get("committed_bookmarks"), sort_keys=True), r.get("jfr_sha256"), str(path), file_sha(path), r.get("error")))
    with (dest / "register.csv").open("x", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(("engine", "status", "db_version", "db_image", "application_commit", "tweet_jar_sha256", "tree_sha256",
                         "probe_sha256", "loaded_provider_and_driver", "repository_methods", "independent_bookmarks", "jfr_sha256",
                         "receipt", "receipt_sha256", "error"))
        writer.writerows(rows)


def check(engines, build, observer, dest):
    if len(set(engines)) != len(engines):
        raise ValueError("choose each engine once")
    bundle = build / "bundles/spring-r2dbc-tweet"
    jar, tree = bundle / "app.jar", bundle / "runtime-tree.json"
    regs = {engine: verify(jar, tree, "spring-r2dbc", engine, "tweet") for engine in engines}
    revision = (build / "source-commit.txt").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise ValueError("the tweet service package needs its source commit")
    base = {"source_commit": revision, "tweet_jar_sha256": file_sha(jar), "tree_sha256": file_sha(tree), "jdk_image": JDK,
            "probe_sha256": file_sha(PROBE), "observer_sha256": file_sha(observer), "checker_sha256": file_sha(Path(__file__))}
    dest.mkdir(parents=True, exist_ok=False)
    failures = []
    with tempfile.TemporaryDirectory(dir=dest) as temp, ZipFile(jar) as app:
        files = Path(temp)
        for member in app.namelist():
            if member.startswith(("BOOT-INF/classes/", "BOOT-INF/lib/")):
                app.extract(member, files)
        (files / "probe").mkdir()
        subprocess.run(["docker", "run", "--rm", "--network", "none", *mount(files, "/bundle"), *mount(PROBE, "/src/BookmarkKeyProbe.java"),
                        "--mount", f"type=bind,src={files.resolve()}/probe,dst=/probe", JDK, "javac", "-parameters", "-proc:none",
                        "-cp", CLASSPATH, "-d", "/probe", "/src/BookmarkKeyProbe.java"], check=True)
        for engine in engines:
            try:
                run_engine(engine, dest / engine, files, observer, regs[engine], base)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                failures.append(engine + ": " + str(error))
    export_register(engines, dest)
    if failures:
        raise ValueError("failed composite bookmark cases: " + ", ".join(failures))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", choices=ENGINES, action="append", help="repeat to select engines, defaults to all five")
    cli.add_argument("--build", required=True, type=Path)
    cli.add_argument("--observer", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    check(args.engine or ENGINES, args.build, args.observer, args.out)
