"""Package the native Quarkus HTTP service and exercise reads, commit and forced rollback on one disposable DB."""
import argparse
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from catalog import ENGINES, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_users import JDK
import quarkus_calls
from register import VERTX_CLIENTS, file_sha
from schema import encoded_uuid, migrations

URLS = {"postgresql": "postgresql://database:5432/tb_tweet", "oracle": "oracle:thin:@database:1521/FREEPDB1",
        "sqlserver": "sqlserver://database:1433/tb_tweet", "mysql": "mysql://database:3306/tb_tweet",
        "mariadb": "mysql://database:3306/tb_tweet"}
USERS = {"postgresql": "postgres", "oracle": "tb_tweet", "sqlserver": "sa", "mysql": "root", "mariadb": "root"}


def command(args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def response(base, method, path, data=None):
    body = None if data is None else json.dumps(data).encode()
    request = Request(base + path, data=body, method=method, headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=15) as reply:
            return reply.status, json.loads(reply.read())
    except HTTPError as err:
        return err.code, err.read().decode(errors="replace")[:1200]


def assert_code(result, expected):
    if result[0] != expected:
        raise ValueError(f"expected HTTP {expected}, got {result!r}")
    return result[1]


QUARKUS_JAR = re.compile(r"\] ([\w.$]+) source: (?:jar:)?file:(?:/+)(?:bundle)/(.+?\.jar)(?:!.*)?$")


def loaded_clients(log, packages, engine):
    coordinate, driver = VERTX_CLIENTS[engine]
    wanted = {"io.vertx:vertx-sql-client": "io.vertx.sqlclient.SqlClient", coordinate: driver}
    sources = {cls: set() for cls in wanted.values()}
    with log.open() as stream:
        for line in stream:
            found = QUARKUS_JAR.search(line.rstrip())
            if found and found[1] in sources:
                sources[found[1]].add(found[2])
    observed = {}
    for coordinate, cls in wanted.items():
        paths = sources[cls]
        if len(paths) != 1:
            raise ValueError(f"{cls} requires one loaded source, found {sorted(paths)}")
        path, = paths
        prefix = coordinate.replace(":", ".")
        version = re.fullmatch(re.escape(prefix) + r"-([0-9][^/]*)\.jar", Path(path).name)
        if not version or path not in packages:
            raise ValueError(f"{cls} loaded outside the packaged {coordinate}")
        observed[coordinate] = {"class": cls, "path": path, "version": version[1], "sha256": packages[path]}
    return observed


def runtime_jars(log, bundle):
    required = {"quarkus-core", "quarkus-hibernate-reactive", "hibernate-core", "hibernate-reactive-core",
                "jakarta.persistence-api", "vertx-core", "mutiny"}
    seen = {}
    for line in log.read_text().splitlines():
        match = QUARKUS_JAR.search(line)
        if not match:
            continue
        cls, name = match.groups()
        seen.setdefault(name, cls)
    jars = []
    for name, cls in sorted(seen.items()):
        path = bundle / name
        if path.is_file():
            jars.append({"path": name, "class": cls, "sha256": file_sha(path)})
    for artifact in required:
        if not any(re.search(r"[./]" + re.escape(artifact) + r"-[0-9]", row["path"]) for row in jars):
            raise ValueError("class loading was not observed for " + artifact)
    return jars


def build_package(revision, args, dest, cache, receipt):
    source = command(["git", "-C", str(ROOT), "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"])
    paths = ["backend/collections-quarkus", "backend/reactive/tweet-service/mvnw", "backend/reactive/tweet-service/.mvn"]
    archive = subprocess.check_output(["git", "-C", str(ROOT), "archive", source, *paths])
    cache = cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as work:
        backend = Path(work) / "backend"
        with tarfile.open(fileobj=io.BytesIO(archive)) as files:
            files.extractall(work, filter="data")
        module = backend / "collections-quarkus"
        wrapper = backend / "reactive/tweet-service"
        receipt.update(source_commit=source, source_inputs={
            str(p.relative_to(module)): file_sha(p) for p in [module / "pom.xml", *sorted((module / "src/main").rglob("*"))]
            if p.is_file()}, wrapper_inputs={
            str(p.relative_to(wrapper)): file_sha(p) for p in [wrapper / "mvnw", *sorted((wrapper / ".mvn").rglob("*"))]
            if p.is_file()}, maven_arguments=args)
        runner = ["docker", "run", "--rm", "--cpus", "1", "--memory", "2048m", "--user", f"{os.getuid()}:{os.getgid()}",
                  "-e", "HOME=/tmp", "-e", "MAVEN_USER_HOME=/maven",
                  "-e", "MAVEN_OPTS=-Xmx800m -Duser.home=/tmp -Dmaven.repo.local=/maven/repository",
                  "--mount", f"type=bind,src={backend},dst=/src/backend",
                  "--mount", f"type=bind,src={cache},dst=/maven",
                  "--mount", f"type=bind,src={dest},dst=/proof", "-w", "/src/backend/collections-quarkus",
                  JDK, "../reactive/tweet-service/mvnw", "-B", "-ntp", *args]
        for name, goals in (("tree", ["dependency:tree", "-Dscope=runtime", "-DoutputType=json", "-DoutputFile=/proof/runtime-tree.json"]),
                            ("build", ["clean", "package"])):
            with (dest / (name + ".log")).open("w") as out:
                subprocess.run(runner + goals, check=True, stdout=out, stderr=subprocess.STDOUT)
        return Path(shutil.copytree(module / "target/quarkus-app", dest / "bundle"))


def reuse_qualification(folder, revision, args, receipt, dest):
    path = folder / "receipt.json"
    prior = json.loads(path.read_bytes())
    source = command(["git", "-C", str(ROOT), "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"])
    if (prior.get("error") or prior["source_commit"] != source or prior["maven_arguments"] != args
            or any(prior[k] != receipt[k] for k in ("engine", "platform", "jdk_image", "image"))
            or prior["http"].get("same_batch_after_constraint_removal") != 200):
        raise ValueError("the earlier Quarkus service qualification differs from the requested build")
    bundle = folder / "bundle"
    files = {f.relative_to(bundle).as_posix(): file_sha(f) for f in bundle.rglob("*") if f.is_file()}
    tree = folder / "runtime-tree.json"
    if (files != prior["bundle_files"] or {k: v for k, v in files.items() if k.endswith(".jar")} != prior["package_sha256"]
            or file_sha(tree) != prior["tree_sha256"]):
        raise ValueError("the Quarkus runtime files or effective dependency tree changed after qualification")
    shutil.copyfile(tree, dest / "runtime-tree.json")
    receipt.update({k: prior[k] for k in ("source_commit", "source_inputs", "wrapper_inputs", "maven_arguments")})
    receipt["qualified_receipt_sha256"] = file_sha(path)
    return bundle.resolve()


def check(engine, platform, shared, dest, cache, candidate=False, latest_3=False, platform_vertx=False, revision="HEAD",
          qualified=None, check_executor=False):
    dest.mkdir(parents=True, exist_ok=False)
    dest = dest.resolve()
    profile = [f"collections-{engine}"] if engine != "postgresql" else []
    if (latest_3 and not candidate) or (platform_vertx and (not shared or platform not in ("4.0.1", "4.0.2"))):
        raise ValueError("use --latest-3 with --candidate or --platform-vertx with --shared on Quarkus 4.0.1 or 4.0.2")
    if shared and candidate:
        raise ValueError("choose the common pins or the Quarkus-specific candidate")
    if candidate:
        if platform != "3.40.2":
            raise ValueError("the narrow candidate was prepared for Quarkus 3.40.2")
        profile.insert(0, "quarkus-native-candidate")
    if shared:
        profile.insert(0, "phase-b")
    args = ["-Dquarkus.version=" + platform, "-DskipTests", "-Dproject.build.outputTimestamp=2024-01-01T00:00:00Z"]
    if latest_3:
        args += ["-Dqualification.orm.version=7.4.15.Final", "-Dqualification.reactive.version=3.4.10.Final"]
    if platform_vertx:
        args.append("-Dqualification.vertx.version=5.2.3")
    if profile:
        args.append("-P" + ",".join(profile))
    server = Server(engine)
    app, network = None, None
    receipt = {"platform": platform, "engine": engine, "shared_pins": shared, "candidate_pins": candidate, "image": IMAGES[engine], "jdk_image": JDK}
    receipt.update(latest_3=latest_3, platform_vertx=platform_vertx)
    try:
        bundle = (reuse_qualification(qualified, revision, args, receipt, dest) if qualified is not None
                  else build_package(revision, args, dest, cache, receipt))
        receipt["package_sha256"] = {str(p.relative_to(bundle)): file_sha(p) for p in sorted(bundle.rglob("*.jar"))}
        receipt["bundle_files"] = {str(p.relative_to(bundle)): file_sha(p) for p in sorted(bundle.rglob("*")) if p.is_file()}
        receipt["tree_sha256"] = file_sha(dest / "runtime-tree.json")
        network = command(["docker", "network", "create", "tb-orm-" + uuid4().hex[:12]])
        server.start()
        server.provision("tweet")
        command(["docker", "network", "connect", "--alias", "database", network, server.container])
        for sql in migrations(engine, "tweet").values():
            server.sql(sql, "tweet")
        receipt["server"] = server.sql(VERSION[engine])
        owner, tweets = str(uuid4()), [str(uuid4()) for _ in range(3)]
        for tweet in tweets:
            server.sql(f"INSERT INTO tweets(id,user_id,version,content,created_at) VALUES "
                       f"({encoded_uuid(engine, tweet)},{encoded_uuid(engine, owner)},0,'Synthetic saved post',CURRENT_TIMESTAMP);", "tweet")
        app = command(["docker", "run", "-d", "--name", "tb-orm-app-" + uuid4().hex[:12], "--cpus", "1", "--memory", "896m",
                       "--network", network, "-p", "127.0.0.1::9092", "--mount", f"type=bind,src={bundle},dst=/bundle,readonly",
                       "--mount", f"type=bind,src={dest},dst=/proof", "-e", "COLLECTION_DB_URL=" + URLS[engine],
                       "-e", "DB_USER=" + USERS[engine], "-e", "DB_PASSWORD", JDK, "java", "-Xmx440m",
                       "-Xlog:class+load=info:file=/proof/classes.log", "-jar", "/bundle/quarkus-run.jar"],
                      env={**os.environ, "DB_PASSWORD": server.password})
        address = command(["docker", "port", app, "9092/tcp"]).splitlines()[0]
        base = "http://" + address + "/collections"
        route = "/owners/" + owner + "/shelves"
        until = time.monotonic() + 120
        while True:
            try:
                result = response(base, "GET", route)
                if result[0] == 200:
                    break
                if result[0] >= 400:
                    raise ValueError(f"packaged service failed real database read: {result}")
            except (URLError, ConnectionError):
                pass
            if time.monotonic() >= until or command(["docker", "inspect", "-f", "{{.State.Running}}", app]) != "true":
                raise ValueError("packaged Quarkus service failed to become ready")
            time.sleep(1)
        if check_executor:
            command(["docker", "exec", app, "jcmd", "1", "JFR.start", "name=callers", "settings=default",
                     "method-trace=" + quarkus_calls.method_filter(platform)])
        shelf = assert_code(response(base, "POST", route, {"title": "Functional shelf", "parentId": None}), 201)["id"]
        path = route + "/" + shelf
        first = assert_code(response(base, "POST", path + "/cards", {"tweetIds": tweets[:1]}), 200)
        renamed = assert_code(response(base, "PUT", path, {"title": "Committed title", "revision": first["revision"]}), 200)
        assert_code(response(base, "PUT", path, {"title": "Stale edit", "revision": first["revision"]}), 409)
        server.sql("ALTER TABLE shelf_entry ADD CONSTRAINT tb_forced_rollback CHECK (slot <> 2);", "tweet")
        failure = response(base, "POST", path + "/cards", {"tweetIds": tweets[1:]})
        if failure[0] != 500:
            raise ValueError(f"the forced SQL constraint failure returned HTTP {failure[0]}, expected 500")
        row = assert_code(response(base, "GET", "/shelves/" + shelf), 200)
        if row != renamed or row["revision"] != 2:
            raise ValueError("gateway-visible state changed after rollback")
        sid = encoded_uuid(engine, shelf)
        for sql in (f"SELECT COUNT(*) FROM reading_shelf WHERE id={sid} AND revision=2 AND title='Committed title';",
                    f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={sid};",
                    f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={sid} AND tweet_id={encoded_uuid(engine, tweets[0])};"):
            if int(server.sql(sql, "tweet")) != 1:
                raise ValueError("committed database rows differ from the HTTP result")
        receipt["http"] = {"read": 200, "create": 201, "append": 200, "rename": 200, "stale": 409, "forced_failure": failure[0]}
        receipt["independent_sql"] = {"shelves": 1, "revision": 2, "committed_bookmarks": 1, "failed_batch_rows": 0}
        # Some drivers redact the name of a failed constraint in batch exceptions.
        # Repeat the identical request after removing only that constraint.
        drop = "DROP CHECK" if engine == "mysql" else "DROP CONSTRAINT"
        server.sql("ALTER TABLE shelf_entry " + drop + " tb_forced_rollback;", "tweet")
        recovered = assert_code(response(base, "POST", path + "/cards", {"tweetIds": tweets[1:]}), 200)
        if recovered["revision"] != 3 or int(server.sql(f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={sid};", "tweet")) != 3:
            raise ValueError("positive control for forced rollback did not commit both rows")
        receipt["http"]["same_batch_after_constraint_removal"] = 200
        if check_executor:
            page = assert_code(response(base, "GET", route + "?limit=1&offset=0"), 200)
            catalog = assert_code(response(base, "GET", "/owners/" + owner + "/catalog?limit=1&offset=0"), 200)
            tree = assert_code(response(base, "GET", "/shelves/" + shelf + "/tree?depth=0&width=1"), 200)
            expected = {"shelf": recovered, "cards": [{"id": tweet, "content": "Synthetic saved post"} for tweet in tweets]}
            if page != [recovered] or catalog != [expected] or tree != [expected]:
                raise ValueError("list, joined catalog or tree differs from the independently committed bookmarks")
            command(["docker", "exec", app, "jcmd", "1", "JFR.stop", "name=callers", "filename=/proof/executors.jfr"])
            receipt["executors"] = quarkus_calls.replay(dest / "executors.jfr", platform)
        receipt["loaded"] = runtime_jars(dest / "classes.log", bundle)
        receipt["loaded_clients"] = loaded_clients(dest / "classes.log", receipt["package_sha256"], engine)
        receipt["java"] = command(["docker", "exec", app, "java", "-version"], stderr=subprocess.STDOUT)
    except Exception as ex:
        receipt["error"] = str(ex)
        raise
    finally:
        if app:
            with (dest / "app.log").open("w") as log:
                subprocess.run(["docker", "logs", app], stdout=log, stderr=subprocess.STDOUT)
            command(["docker", "rm", "-f", app])
        server.close()
        if network:
            command(["docker", "network", "rm", network])
        (dest / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", required=True, choices=ENGINES)
    cli.add_argument("--platform", required=True)
    cli.add_argument("--shared", action="store_true")
    cli.add_argument("--candidate", action="store_true")
    cli.add_argument("--latest-3", action="store_true", help="test Hibernate Reactive 3.4.10.Final on the shared ORM 7.4.15.Final")
    cli.add_argument("--platform-vertx", action="store_true", help="retain the shared ORM/reactive/Jakarta pins but use the Quarkus 4.0.x Vert.x 5.2.3")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--revision", default="HEAD", help="committed Tweebyte source to package")
    cli.add_argument("--qualified-package", type=Path, help="reuse the checked fast-JAR files from an earlier matching service qualification")
    cli.add_argument("--check-executor", action="store_true", help="record actual callers of seven REST routes and the native Mutiny session")
    cli.add_argument("--cache", type=Path, default=ROOT / "testing-results/phase-b-preparation/m2")
    a = cli.parse_args()
    if a.check_executor and a.platform not in quarkus_calls.SESSION:
        cli.error("--check-executor requires a qualified platform: " + ", ".join(sorted(quarkus_calls.SESSION)))
    check(a.engine, a.platform, a.shared, a.out, a.cache, a.candidate, a.latest_3, a.platform_vertx, a.revision,
          a.qualified_package, a.check_executor)
