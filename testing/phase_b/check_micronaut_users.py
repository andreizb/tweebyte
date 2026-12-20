"""Package the native Micronaut user directory once and qualify its HTTP and database contracts."""
import argparse
import csv
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from uuid import uuid4
from zipfile import ZipFile

from catalog import ENGINES, ROOT
from check_fixture import IMAGES, Server, VERSION, verify as verify_fixture
from check_gateway_collections import Gateway, docker, expect, http, image_tls, image_user, launch, mount, ready, store_log
from check_gateway_social import diagnostic, jvm_build, recorded_calls
from check_gateway_social import postgres_tls, sqlserver_tls
from check_reactive_users import URLS
from check_users import JDBC, JDK
from fixture import STAMP, generate
from innodb_standby import install_tls
from import_images import install as install_images
from portable import uuid_text
from plan import LEVELS, isolation
from register import DRIVER_CLASSES, PINS, file_sha, verify
from schema import encoded_uuid, migrations
import oracle_tls
import workload_isolation


def write_json(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")


def build(revision, dest, cache):
    dest.mkdir(parents=True, exist_ok=False)
    dest, cache = dest.resolve(), cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "--verify", "--end-of-options",
                                      revision + "^{commit}"], text=True).strip()
    paths = ["backend/micronaut/user-service", "backend/reactive/user-service/mvnw",
             "backend/reactive/user-service/.mvn", "testing/phase_b/observer"]
    archive = subprocess.check_output(["git", "-C", str(ROOT), "archive", commit, *paths])
    with tempfile.TemporaryDirectory(dir=dest) as work:
        source = Path(work)
        with tarfile.open(fileobj=io.BytesIO(archive)) as files:
            files.extractall(source, filter="data")
        mvn = ["docker", "run", "--rm", "--cpus", "1", "--memory", "1536m", "--user", f"{os.getuid()}:{os.getgid()}",
               "-e", "HOME=/tmp", "-e", "MAVEN_USER_HOME=/maven",
               "-e", "MAVEN_OPTS=-Xmx640m -Duser.home=/tmp -Dmaven.repo.local=/maven/repository",
               "--mount", f"type=bind,src={source},dst=/src", "--mount", f"type=bind,src={cache},dst=/maven",
               "--mount", f"type=bind,src={dest},dst=/proof", JDK, "/src/backend/reactive/user-service/mvnw", "-B", "-ntp"]
        module = "backend/micronaut/user-service"
        target = source / module / "target"
        dependency = "org.apache.maven.plugins:maven-dependency-plugin:3.11.0:"
        for label, pom, goals in [
                ("service", module, ["package", dependency + "tree", "-Dscope=runtime", "-DoutputType=json",
                                     "-DoutputFile=/proof/runtime-tree.json", dependency + "copy-dependencies",
                                     "-DincludeScope=runtime", "-DoutputDirectory=/proof/bundle/lib"]),
                ("observer", "testing/phase_b/observer", ["package", "-Dproject.build.outputTimestamp=2024-01-01T00:00:00Z"])]:
            with (dest / (label + ".log")).open("w") as log:
                subprocess.run([*mvn, "-f", "/src/" + pom + "/pom.xml", *goals], stdout=log, stderr=subprocess.STDOUT, check=True)
        shutil.copyfile(target / "micronaut-user-service-1.0.0.jar", dest / "bundle/app.jar")
        shutil.copytree(target / "test-classes", dest / "controls")
        shutil.copyfile(source / "testing/phase_b/observer/target/phase-b-observer-1.0.0.jar", dest / "observer.jar")
    registered = verify(dest / "bundle", dest / "runtime-tree.json", "micronaut-native", "postgresql", "user")
    with ZipFile(dest / "observer.jar") as jar:
        generated_entry = "ro/tweebyte/qualification/Observer$GeneratedRepositoryCall.class" in jar.namelist()
    write_json(dest / "build.json", {"format": 2, "source": commit, "jdk_image": JDK, "tree": registered["tree_sha256"],
                                    "generated_entry_observer": generated_entry,
                                    "packages": registered["packages"], "observer": file_sha(dest / "observer.jar"),
                                    "controls": {str(p.relative_to(dest / "controls")): file_sha(p)
                                                 for p in (dest / "controls").rglob("*.class")}})


def admission(engine, package):
    frozen = json.loads((package / "build.json").read_text())
    if frozen.get("format") != 2:
        raise ValueError("use a native user bundle with selectable pool isolation (register format 2)")
    reg = verify(package / "bundle", package / "runtime-tree.json", "micronaut-native", engine, "user")
    controls = {str(p.relative_to(package / "controls")): file_sha(p) for p in (package / "controls").rglob("*") if p.is_file()}
    if (frozen["packages"] != reg["packages"] or frozen["tree"] != reg["tree_sha256"] or frozen["jdk_image"] != JDK
            or file_sha(package / "observer.jar") != frozen["observer"] or controls != frozen["controls"] or not controls):
        raise ValueError("the Micronaut service, dependency tree, observer or transaction control differs from its register")
    return reg


def database_url(server, edge, work):
    engine = server.engine
    address = URLS[engine].replace("127.0.0.1", "user-service-db").split("?")[0]
    if engine == "postgresql":
        postgres_tls(server, edge.tls)
        return address + "?sslMode=VERIFY_FULL&sslRootCert=/etc/tweebyte/tls/ca.crt", "verified TLS"
    if engine in ("mysql", "mariadb"):
        install_tls(server, edge.tls)
        verify_tls = ("sslMode=VERIFY_IDENTITY&sslCa=" if engine == "mysql" else "sslMode=verify-full&serverSslCert=")
        return address + "?" + verify_tls + "/etc/tweebyte/tls/ca.crt", "verified TLS"
    if engine == "sqlserver":
        sqlserver_tls(server, edge.tls)
        return address + "?ssl=true&trustServerCertificate=false", "verified TLS"
    if engine == "oracle":
        oracle_tls.install(server, edge.tls, work)
        oracle_tls.observe_logins(server)
        return "r2dbcs:oracle://user-service-db:2484/FREEPDB1?oracle.net.ssl_server_dn_match=true", "verified TCPS"
    raise ValueError(f"unknown database engine {engine}")


def directory_checks(edge, app, owner, peer):
    base = edge.edge + "/user-service/users"
    token = edge.tokens["owner"]
    def call(path, method="GET", body=None, code=200):
        return expect(http(base + path, method, token, body, edge.trust), code)

    def summary(number):
        return {"id": uuid_text(1, number), "user_name": "reader" + str(number), "is_private": False,
                "created_at": STAMP.replace(" ", "T")}

    missing = uuid_text(1, 999)
    ready(lambda: http(base + "/summary/" + owner, token=token, context=edge.trust), app, "Micronaut user directory")
    diagnostic(app, "jcmd", "1", "JFR.start", "name=directory", "settings=profile")
    if call("/summary/" + owner) != summary(1) or call("/summary/name/reader2") != summary(2):
        raise ValueError("the ID or name route returned a different user summary")
    if call("/search/eAdEr?page=1&size=2") != [summary(2), summary(3)]:
        raise ValueError("case-insensitive substring search or stable pagination differs")
    if call("/search/reader?page=-1&size=0") != [summary(0)] or call("/search/absent-user") != []:
        raise ValueError("empty search or page normalization differs")
    for path, error in (("/summary/" + missing, "User not found for id: " + missing),
                        ("/summary/name/missing-reader", "User not found for name: missing-reader")):
        body = json.loads(call(path, code=404))
        if (body.get("path") != "/users" + path or body.get("status") != 404 or body.get("errors") != [error]
                or not body.get("timestamp")):
            raise ValueError("user lookup 404 envelope differs")
    reads = recorded_calls(app, "directory", "directory.jfr")
    diagnostic(app, "jcmd", "1", "JFR.start", "name=batch", "settings=profile")
    batch = call("/summaries", "POST", [peer, owner, owner, missing])
    if sorted(batch, key=lambda row: row["id"]) != [summary(1), summary(2)]:
        raise ValueError("batch did not return precisely the two distinct known users")
    batched = recorded_calls(app, "batch", "batch.jfr", stack_depth=48)
    diagnostic(app, "jcmd", "1", "JFR.start", "name=empty", "settings=profile")
    if call("/summaries", "POST", []) != []:
        raise ValueError("empty batch response differs")
    return reads, batched, recorded_calls(app, "empty", "empty.jfr")


def classify_batch(calls, engine):
    selects, begins = 0, 0
    for call in calls:
        frames = {(f["method"]["type"]["name"].replace("/", "."), f["method"]["name"])
                  for f in call["stackTrace"]["frames"]}
        if ("io.micronaut.data.r2dbc.operations.DefaultR2dbcRepositoryOperations", "executeAndMapEachRowNullable") in frames:
            selects += 1
        elif (engine == "oracle" and ("oracle.r2dbc.impl.OracleConnectionImpl", "beginTransaction") in frames
              and ("io.micronaut.data.r2dbc.transaction.DefaultR2dbcReactorTransactionOperations", "beginTransaction") in frames):
            begins += 1
        else:
            raise ValueError("unaccounted physical driver statement in the user batch")
    if selects != 1 or begins > 1:
        raise ValueError(f"batch issued {selects} user reads and {begins} transaction setup statements")
    return selects, begins


def verify_bypass(network, config, env, package, dest, owner, engine, reg):
    control = "ro.tweebyte.micronaut.users.UserBatchBypassControl"
    if not (package / "controls" / (control.replace(".", "/") + ".class")).is_file():
        raise ValueError("the selected directory build lacks its direct-read control")
    args = ["docker", "run", "--rm", "--cpus", "1", "--network", network, *config, *mount(package / "bundle", "/bundle"),
            *mount(package / "controls", "/controls"), *mount(package / "observer.jar", "/observer.jar"),
            "--mount", f"type=bind,src={dest},dst=/proof", JDK, "java", "@/jdk.args", "-Xmx256m", "-javaagent:/observer.jar",
            "-cp", "/controls:/bundle/app.jar:/bundle/lib/*", control, owner, "/proof/bypass.jfr"]
    with (dest / "bypass.log").open("w") as log:
        subprocess.run(args, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    raw = docker("run", "--rm", "--network", "none", *mount(dest / "bypass.jfr", "/probe.jfr"), JDK, "jfr", "print",
                 "--json", "--stack-depth", "48", "--events", "ro.tweebyte.PhaseBCall", "/probe.jfr")
    events = [e["values"] for e in json.loads(raw)["recording"]["events"]]
    coord, = (c for c in PINS["drivers"][engine] if "r2dbc" in c)
    suffix = "/bundle/" + reg["shared"][coord]["path"]
    calls = [e for e in events if e["layer"] == "driver" and e["jar"].endswith(suffix)]
    rogue = [e for e in calls if any(f["method"]["type"]["name"].replace("/", ".") == control
                                     and f["method"]["name"] == "directCount" for f in e["stackTrace"]["frames"])]
    generated = [e for e in events if e["layer"] == "generated-entry" and e["method"] == "findByIdIn"]
    if len(rogue) != 1 or len(generated) != 1:
        raise ValueError("the trace did not contain exactly one generated batch and one direct application read")
    # Prove the ordinary batch passes with the same connection setup, then present the complete physical trace.
    selects, begins = classify_batch([e for e in calls if e is not rogue[0]], engine)
    try:
        classify_batch(calls, engine)
    except ValueError as error:
        if str(error) != "unaccounted physical driver statement in the user batch":
            raise
        return {"generated_reads": selects, "transaction_starts": begins, "direct_reads_rejected": 1,
                "extra_driver_class": rogue[0]["owner"], "trace_sha256": file_sha(dest / "bypass.jfr")}
    raise ValueError("the extra physical read escaped the generated-batch check")


def loaded_libraries(reg, engine, classes, app_root):
    provider = "io.micronaut.data:micronaut-data-r2dbc"
    driver, = (c for c in PINS["drivers"][engine] if "r2dbc" in c)
    expected = {provider: "io.micronaut.data.r2dbc.operations.DefaultR2dbcRepositoryOperations",
                driver: DRIVER_CLASSES[engine][1], "io.r2dbc:r2dbc-pool": "io.r2dbc.pool.ConnectionPool",
                "io.micronaut:micronaut-http-server-netty": "io.micronaut.http.server.netty.NettyHttpServer",
                "io.netty:netty-transport": "io.netty.channel.EventLoop", "io.projectreactor:reactor-core": "reactor.core.publisher.Flux",
                "io.projectreactor.netty:reactor-netty-core": "reactor.netty.resources.ConnectionProvider"}
    sources = {c: set() for c in expected.values()}
    with classes.open() as stream:
        for line in stream:
            classname, separator, source = line.rstrip().rpartition("] ")[2].partition(" source: ")
            if separator and classname in sources:
                sources[classname].add(source)
    loaded = {}
    for coordinate, classname in expected.items():
        jar = reg["shared"][coordinate]
        if coordinate == "io.projectreactor.netty:reactor-netty-core" and engine == "oracle" and not sources[classname]:
            continue
        if sources[classname] != {"file:" + app_root + "/" + jar["path"]}:
            raise ValueError(f"{classname} loaded sources {sorted(sources[classname])} differ from the registered {jar['path']}")
        loaded[coordinate] = {"class": classname, **jar}
    return loaded


def check_trace(events, batch, empty, reg, engine, classes, app_root, generated_entry):
    loaded = loaded_libraries(reg, engine, classes, app_root)
    driver, = (c for c in PINS["drivers"][engine] if "r2dbc" in c)
    driver_jar = app_root + "/" + reg["shared"][driver]["path"]
    def physical(records):
        return [r for r in records if r["layer"] == "driver" and r["jar"].endswith(driver_jar)]
    def at(layer):
        return [r for r in [*events, *batch] if r["layer"] == layer and r["owner"].endswith("$Intercepted")
                and r["jar"].endswith(app_root + "/app.jar")]
    advice = at("repository")
    entry = at("generated-entry") if generated_entry else advice
    methods = sorted({r["method"] for r in entry})
    threads = sorted({r["threadName"] for r in entry})
    if (set(methods) != {"findById", "findByUserName", "findByIdIn", "search"} or not threads
            or any("eventloop" not in name.lower() for name in threads) or any(r["virtual"] for r in entry)):
        raise ValueError(f"generated repository methods or Netty callers differed: {methods}, {threads}")
    if set(methods) != {r["method"] for r in advice} or any(r["virtual"] or r["threadName"] == "main" for r in advice):
        raise ValueError("Micronaut Data advice did not observe the generated repository methods on reactive workers")
    batch_calls = physical(batch)
    selects, begins = classify_batch(batch_calls, engine)
    if not physical(events) or physical(empty) or any(r["layer"] in ("repository", "generated-entry") for r in empty):
        raise ValueError("missing directory reads or unexpected database access for the empty batch")
    return {"loaded": loaded, "methods": methods, "threads": threads, "thread_observation": "generated proxy" if generated_entry else "data advice",
            "data_advice_threads": sorted({r["threadName"] for r in advice}), "batch_statements": selects,
            "batch_transaction_starts": begins, "batch_physical_statements": len(batch_calls), "empty_batch_statements": 0}


def check(engine, package, gateway, dest, requested, image_register=None, image_digest=None, image_platform=None,
          shared_gateway=None, bypass_control=False):
    level = isolation(engine, requested)
    reg = admission(engine, package)
    if bool(image_register) != bool(image_digest):
        raise ValueError("supply the OCI register and its SHA-256 together")
    if image_platform and not image_register:
        raise ValueError("select the portable OCI register when choosing its platform")
    image = None
    if image_register:
        if file_sha(image_register) != image_digest:
            raise ValueError("the selected directory OCI register differs from its digest")
        images = json.loads(image_register.read_bytes())
        if (images.get("component") != "user-directory" or images.get("package_register_sha256") != file_sha(package / "build.json")
                or images["roles"]["user"]["app_sha256"] != reg["packages"]["app.jar"]
                or images["roles"]["user"]["tree_sha256"] != reg["tree_sha256"]):
            raise ValueError("OCI image does not contain the selected native directory release")
        image = install_images(image_register, image_digest)["user"]
    dest.mkdir(parents=True, exist_ok=False)
    dest = dest.resolve()
    owner, peer = uuid_text(1, 1), uuid_text(1, 2)
    server = Server(engine)
    proof = {"engine": engine, "db_image": IMAGES[engine], "host": "micronaut-native", "jdk_image": JDK,
             "service_source": json.loads((package / "build.json").read_text())["source"], "gateway_sha256": file_sha(gateway),
             "package_register_sha256": file_sha(package / "build.json"), "service_sha256": reg["packages"]["app.jar"],
             "qualification_code_sha256": file_sha(Path(__file__)), "tree_sha256": reg["tree_sha256"],
             "isolation_requested": requested}
    try:
        with ExitStack() as stack:
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=dest.parent)))
            edge = shared_gateway or Gateway(stack, temp, gateway, dest, {"owner": owner, "peer": peer}, pki_for_service_image=bool(image))
            stack.callback(server.close)
            server.start()
            docker("network", "connect", "--alias", "user-service-db", edge.network, server.container)
            url, proof["database_transport"] = database_url(server, edge, temp)
            # SQL Server restarts to install the test certificate. Create its service database after restart.
            server.provision("user")
            options = workload_isolation.database_options(server, "user", requested)
            proof["server"] = server.sql(VERSION[engine])
            fixture = temp / "fixture"
            manifest = generate(engine, "sample", 1, str(uuid4()), fixture)
            shutil.copyfile(fixture / "manifest.json", dest / "fixture-manifest.json")
            for sql in migrations(engine, "user").values():
                server.sql(sql, "user")
            for name in ("identity.sql", "seed.sql"):
                server.sql((fixture / "user" / name).read_text(), "user")
            verify_fixture(server, fixture, "user", manifest["roles"]["user"]["probes"])
            proof["fixture_sha256"] = file_sha(fixture / "manifest.json")
            flags = temp / "jdk.args"
            flags.write_text("-Djavax.net.ssl.trustStore=/etc/tweebyte/tls/truststore.p12\n"
                             "-Djavax.net.ssl.trustStoreType=PKCS12\n-Djavax.net.ssl.trustStorePassword=" + edge.password + "\n")
            env = {**os.environ, "DB_PASSWORD": server.password, "TWEEBYTE_TLS_KEYSTORE_PASSWORD": edge.password,
                   "TWEEBYTE_TLS_TRUSTSTORE_PASSWORD": edge.password}
            platform_options = ["--platform", image_platform] if image_platform else []
            config = [*platform_options, "--memory", "896m", *image_tls(edge.tls, "user"),
                      *mount(flags, "/jdk.args"), "-e", "USER_R2DBC_URL=" + url, "-e", "DB_USER=" + JDBC[engine][1],
                      "-e", "DB_POOL_SIZE=4", "-e", "DB_ISOLATION=" + level["setting"], "-e", "HTTP_WORKERS=2",
                      "-e", "TWEEBYTE_DATABASE_ENGINE=" + engine, "-e", "DB_PASSWORD",
                      "-e", "TWEEBYTE_TLS_KEYSTORE_PASSWORD", "-e", "TWEEBYTE_TLS_TRUSTSTORE_PASSWORD"]
            opts = ["@/jdk.args", "-Xmx384m", "-javaagent:/observer.jar", "-Xlog:class+load=info:file=/proof/classes.log"]
            app_files = mount(package / "bundle", "/bundle")
            run = ["java", *opts, "-jar", "/bundle/app.jar"]
            if image:
                app_files = [*image_user(dest), "-e", "JDK_JAVA_OPTIONS=" + " ".join(opts)]
                run = []
                proof.update(oci_reference=image, oci_register_sha256=image_digest)
            app = launch(stack, edge.network, "user-service", image or JDK,
                         [*config, *app_files, "-e", "SERVICE_PORT=" + str(edge.ports["user"]),
                          *mount(package / "observer.jar", "/observer.jar"), "--mount", f"type=bind,src={dest},dst=/proof"], run, env)
            stack.callback(store_log, app, dest / "service.log")
            reads, batch, empty = directory_checks(edge, app, owner, peer)
            if engine == "oracle":
                proof["oracle_tcps"] = {"wallet_utility_sha256": oracle_tls.PKI_SHA256,
                                        "helper_sha256": file_sha(Path(oracle_tls.__file__)),
                                        "application_logins": oracle_tls.application_sessions(server, edge.network, app, "user")}
            proof["recordings"] = {p.name: file_sha(p) for p in dest.glob("*.jfr")}
            generated_entry = json.loads((package / "build.json").read_bytes()).get("generated_entry_observer", False)
            proof["directory"] = check_trace(reads, batch, empty, reg, engine, dest / "classes.log",
                                             "/app" if image else "/bundle", generated_entry)
            coord, = (c for c in PINS["drivers"][engine] if "r2dbc" in c)
            filename = Path(reg["shared"][coord]["path"]).name
            proof["workload_isolation"] = workload_isolation.observed(
                [*reads, *batch], filename, "micronaut-native", engine, level["expected_effective"], options)
            proof["jdk"] = jvm_build(app)
            os_arch, = (line.split("=", 1)[1] for line in diagnostic(app, "jcmd", "1", "VM.system_properties").splitlines()
                        if line.startswith("os.arch="))
            proof["jvm_platform"] = "linux/" + {"aarch64": "arm64", "amd64": "amd64"}[os_arch]
            if image_platform and proof["jvm_platform"] != image_platform:
                raise ValueError("the running service JVM differs from the selected OCI platform")
            with (dest / "transaction.log").open("w") as log:
                subprocess.run(["docker", "run", "--rm", "--cpus", "1", "--network", edge.network, *config,
                                *mount(package / "bundle", "/bundle"), *mount(package / "controls", "/controls"),
                                JDK, "java", "@/jdk.args", "-Xmx256m",
                                "-cp", "/controls:/bundle/app.jar:/bundle/lib/*", "ro.tweebyte.micronaut.users.UserTransactionControl", owner],
                               check=True, stdout=log, stderr=subprocess.STDOUT, env=env)
            key = encoded_uuid(engine, owner)
            committed = int(server.sql(f"SELECT COUNT(*) FROM users WHERE id={key} AND user_name='nativecommitted';", "user"))
            aborted = int(server.sql("SELECT COUNT(*) FROM users WHERE user_name='nativeaborted';", "user"))
            reread = expect(http(edge.edge + "/user-service/users/summary/" + owner, token=edge.tokens["owner"], context=edge.trust), 200)
            proof["transaction"] = {"committed": committed, "rolled_back_rows": aborted, "post_commit_gateway": reread["user_name"]}
            if (committed, aborted, reread["user_name"]) != (1, 0, "nativecommitted"):
                raise ValueError(f"transaction control expected one commit and zero aborted rows, observed {proof['transaction']}")
            if bypass_control:
                proof["bypass_control"] = verify_bypass(edge.network, config, env, package, dest, owner, engine, reg)
        # JVM shutdown can load more classes after the last gateway call.
        proof["class_log_sha256"] = file_sha(dest / "classes.log")
        proof["status"] = "passed"
    except Exception as error:
        proof.update(status="failed", error=str(error))
        raise
    finally:
        write_json(dest / "receipt.json", proof)


def matrix(engines, all_levels, package, gateway, dest, bypass_control):
    from directory_inventory import isolation_register

    if len(engines) != len(set(engines)):
        raise ValueError("specify each selected engine once")
    for engine in engines:
        admission(engine, package)
    dest.mkdir(parents=True, exist_ok=False)
    receipts, failures = [], {}
    with ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=dest.parent)))
        edge = Gateway(stack, temp, gateway, dest, {"owner": uuid_text(1, 1), "peer": uuid_text(1, 2)})
        for engine in engines:
            for level in LEVELS[engine] if all_levels else ("READ COMMITTED",):
                name = engine + "-" + level.lower().replace(" ", "-")
                case = dest / name
                try:
                    check(engine, package, gateway, case, level, shared_gateway=edge, bypass_control=bypass_control)
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                    failures[name] = str(error)
                if (case / "receipt.json").is_file():
                    receipts.append(case / "receipt.json")
    with (dest / "isolation.csv").open("x", newline="") as out:
        isolation_register(csv.writer(out), receipts, package, all_levels and set(engines) == set(ENGINES))
    if failures:
        write_json(dest / "failures.json", failures)
        raise ValueError("native directory cases failed: " + ", ".join(sorted(failures)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    ops = cli.add_subparsers(dest="action", required=True)
    package = ops.add_parser("package")
    package.add_argument("--revision", default="HEAD")
    package.add_argument("--out", type=Path, required=True)
    package.add_argument("--cache", type=Path, default=ROOT / "testing-results/phase-b-preparation/m2")
    qualify = ops.add_parser("check")
    qualify.add_argument("--engine", choices=ENGINES, required=True)
    qualify.add_argument("--package", type=Path, required=True)
    qualify.add_argument("--gateway", type=Path, required=True)
    qualify.add_argument("--out", type=Path, required=True)
    qualify.add_argument("--isolation", default="READ COMMITTED")
    qualify.add_argument("--image-register", type=Path, help="qualify the offline user-service image through its entry point")
    qualify.add_argument("--image-register-sha256")
    qualify.add_argument("--image-platform", choices=("linux/amd64", "linux/arm64"))
    qualify.add_argument("--bypass-control", action="store_true", help="prove the trace rejects an extra direct read")
    suite = ops.add_parser("matrix", help="reuse the gateway and start a fresh service and database for each functional case")
    suite.add_argument("--engine", choices=ENGINES, action="append", help="repeat to select engines (default: all five)")
    suite.add_argument("--all-levels", action="store_true", help="exercise every supported isolation setting per selected engine")
    suite.add_argument("--bypass-control", action="store_true")
    suite.add_argument("--package", type=Path, required=True)
    suite.add_argument("--gateway", type=Path, required=True)
    suite.add_argument("--out", type=Path, required=True)
    a = cli.parse_args()
    if a.action == "package":
        build(a.revision, a.out, a.cache)
    elif a.action == "matrix":
        matrix(a.engine or ENGINES, a.all_levels, a.package.resolve(), a.gateway.resolve(), a.out.resolve(), a.bypass_control)
    else:
        check(a.engine, a.package.resolve(), a.gateway.resolve(), a.out, a.isolation, a.image_register,
              a.image_register_sha256, a.image_platform, bypass_control=a.bypass_control)
