"""Check native social journeys through the packaged gateway, three real services and their service-owned stores."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Barrier
import time
from uuid import UUID, uuid4
from urllib.request import Request, urlopen
from zlib import crc32

import innodb_standby
import ai_routes
import database_platform
import oracle_tls
import pg_standby
import workload_isolation
from app_instances import (checked_media_resets, cross_instance_checks, following_cache, pool_limit, probe_identity, process_budget, process_url,
                           route_counts, routed_changes)
from blocking_trace import direct_role_entries, user_store_entries
from build_images import installed_files
from catalog import BLOCKING, DIRECT_ORM, ENGINES, REACTIVE_HIBERNATE, ROLES, ROOT, SOCIAL_HOSTS, has_social_target
from check_fixture import IMAGES, Server, VERSION
from check_jdbc_calls import audit as audit_jdbc_calls
from check_gateway_collections import (Gateway, access_settings, check_collections, docker, expect, host_port, http,
                                       image_tls, image_user, jvm_options, launch, mount, ready, store_log)
from check_reactive_users import URLS
from check_users import JDBC, JDK
from cucumber import check as check_cucumber, select_revision
from edit_graph import verify_graphs
from fixture import DOWNLOAD, PREVIEW, STAMP, download_data, generate, literal, sql_text
from db_dataset import key_sql
from portable import uuid_text
from package_matrix import bundle_key
from innodb_standby import install_tls as innodb_tls
from plan import budgets, isolation, native_tls, urls
from register import PINS, file_sha, gateway_libraries, verify
from read_witness import FEED, PAGE_SIZE, PROFILE, snapshot
from render import ROUTING_PATH, ROUTING_XML, router_config, runtime
from schema import encoded_uuid

LOADED_CLASS = re.compile(r"\] ([\w.$]+) source: (?:jar:nested:/app/(?:service|app)\.jar/!|file:/(?:app|bundle)/)((?:BOOT-INF/)?lib/[^/!\s]+\.jar)(?:!/|$)")


def loaded_profile(host, engine, classes, register):
    expected = gateway_libraries(host, engine)
    sources = {}
    with classes.open() as stream:
        wanted = {cls for _, cls in expected.values()}
        for line in stream:
            found = LOADED_CLASS.search(line.rstrip())
            if found and found[1] in wanted:
                sources.setdefault(found[1], set()).add(found[2])
    observed = {}
    for kind, (coordinate, cls) in expected.items():
        jar = register["shared"][coordinate]
        if sources.get(cls) != {jar["path"]}:
            raise ValueError(f"{cls} expected in {jar['path']}, observed {sorted(sources.get(cls, ()))!r}")
        observed[kind] = {"class": cls, "coordinate": coordinate, "version": jar["version"],
                          "jar_sha256": jar["sha256"], "path": jar["path"]}
    return observed


def diagnostic(container, *args):
    # jcmd and jfr launch their own JVM. Only the application should load the observer and write its class log.
    return docker("exec", "-e", "JAVA_TOOL_OPTIONS=", "-e", "JDK_JAVA_OPTIONS=", container, *args)


def jvm_build(container):
    properties = dict(line.split("=", 1) for line in diagnostic(container, "jcmd", "1", "VM.system_properties").splitlines()
                      if line.startswith(("java.vendor=", "java.runtime.version=")))
    actual = {"vendor": properties.get("java.vendor"), "runtime": properties.get("java.runtime.version")}
    if actual != PINS["jdk"]:
        raise ValueError(f"expected {PINS['jdk']}, observed {actual}")
    return actual


def runtime_members(path, revision, host, registers):
    images = json.loads(path.read_text())
    if (images["source_commit"] != revision or images["jdk_image"] != JDK or images["jdk"] != PINS["jdk"]
            or set(images["roles"]) != set(registers)):
        raise ValueError("the local images differ from the selected build or JDK")
    members = {}
    platform = images.get("platform") or docker("version", "--format", "{{.Server.Os}}/{{.Server.Arch}}")
    for role, record in images["roles"].items():
        expected = registers[role]
        if (bundle_key(images["host"], role) != bundle_key(host, role)
                or record["app_sha256"] != expected["packages"]["app.jar"] or record["tree_sha256"] != expected["tree_sha256"]):
            raise ValueError(role + " local image differs from the selected package or tree")
        if "reference" in record:
            if not record["reference"].endswith("@" + record["index_digest"]) or platform not in record["platforms"]:
                raise ValueError(role + " lacks its immutable reference or the Docker host's platform")
            image_id = docker("image", "inspect", "-f", "{{.Id}}", record["reference"])
        else:
            image_id = record["image_id"]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
            raise ValueError(role + " requires an immutable local image")
        installed = installed_files(image_id, platform)
        if installed != {**expected["packages"], "runtime-tree.json": expected["tree_sha256"]}:
            raise ValueError(role + " installed runtime files differ from the selected qualification")
        members[role] = image_id
    return members


def frontend_route(stack, edge, directory, register, router_image):
    release = json.loads(register.read_text())
    record = release["roles"]["frontend"]
    files = register.with_name("frontend-files.json")
    if release["component"] != "frontend" or file_sha(files) != record["files_sha256"]:
        raise ValueError("the installed frontend is missing its verified static file inventory")
    expected = json.loads(files.read_text())
    cid = launch(stack, edge.network, "frontend", record["reference"], ["--memory", "160m", "-p", "127.0.0.1::80"])
    edge.frontend = cid
    stack.callback(store_log, cid, directory / "frontend.log")
    site = "http://" + host_port(cid, 80)
    ready(lambda: http(site + "/assets/config.json"), cid, "frontend")
    main, = [name for name in expected if name.startswith("usr/share/nginx/html/main") and name.endswith(".js")]
    served = {}
    for route, file in (("/", "index.html"), ("/login", "index.html"), ("/assets/config.json", "assets/config.json"),
                        ("/" + Path(main).name, Path(main).name)):
        with urlopen(site + route, timeout=10) as response:
            body = response.read()
        if sha256(body).hexdigest() != expected["usr/share/nginx/html/" + file]:
            raise ValueError("nginx returned different frontend bytes for " + route)
        if route == "/" and Path(main).name.encode() not in body:
            raise ValueError("the served Angular entry page does not load the packaged main module")
        served[route] = sha256(body).hexdigest()
    edge.edge = site
    edge.base = site + "/tweet-service/collections"
    expect(edge.call("GET", "/owners/" + edge.ids["owner"] + "/shelves"), 401)
    spec = expect(http(site + "/v3/api-docs"), 200)
    config = expect(http(site + "/v3/api-docs/swagger-config"), 200)
    service_specs = {entry["url"] for entry in config["urls"]}
    if not spec["openapi"].startswith("3.") or not {"/" + role + "-service/v3/api-docs" for role in ROLES} <= service_specs:
        raise ValueError("the website did not serve the gateway OpenAPI document and service specifications")
    with urlopen(site + "/swagger-ui.html", timeout=10) as response:
        if b'id="swagger-ui"' not in response.read(65_536):
            raise ValueError("the website returned a different page for Swagger UI")
    return {"image": record["reference"], "register_sha256": file_sha(register), "static_routes": served,
            "openapi_version": spec["openapi"], "service_specifications": sorted(service_specs), "swagger_ui": True,
            "unauthenticated_shelves_status": 401, "router_image": router_image,
            "router_configuration_sha256": sha256(router_config(edge.instances).encode()).hexdigest(),
            "router_version": docker("exec", edge.router, "haproxy", "-v").splitlines()[0]}


def browser_journey(edge, server, image, dest):
    log = dest / "browser.log"
    with log.open("w") as errors:
        result = subprocess.run(["docker", "run", "--rm", "--init", "--memory", "896m", "--cpus", "1",
                                 "--shm-size", "256m", "--network", "container:" + edge.frontend, image],
                                stdout=subprocess.PIPE, stderr=errors, text=True)
    if result.returncode:
        raise ValueError("the real browser journey failed. See browser.log")
    driver_result = dest / "browser-result.json"
    driver_result.write_text(result.stdout)
    report = json.loads(result.stdout)
    if (report.get("registration"), report.get("creation"), report.get("reloaded")) != (200, 200, True):
        raise ValueError("the browser did not complete registration, compose and tweet detail")
    owner, tweet = (encoded_uuid(server.engine, str(UUID(report[k]))) for k in ("owner", "tweet"))
    account = server.sql(f"SELECT COUNT(*) FROM users WHERE id={owner} AND user_name='phasebrowser';", "user")
    saved = server.sql(f"SELECT COUNT(*) FROM tweets t JOIN tweet_hashtag th ON t.id=th.tweet_id "
                       f"JOIN hashtags h ON th.hashtag_id=h.id WHERE t.id={tweet} AND t.user_id={owner} "
                       "AND t.content='Browser qualification post #phasebrowser' AND h.text='phasebrowser';", "tweet")
    if account != "1" or saved != "1":
        raise ValueError("the browser account, tweet, owner and hashtag did not match committed service rows")
    return {**report, "driver_image": image, "result_sha256": file_sha(driver_result),
            "committed_accounts": 1, "committed_tagged_tweets": 1}


def postgres_tls(server, directory):
    for ext in ("crt", "key"):
        docker("cp", str(directory / ("postgres." + ext)), server.container + ":/tmp/tweebyte." + ext)
    docker("exec", server.container, "chown", "postgres:postgres", "/tmp/tweebyte.crt", "/tmp/tweebyte.key")
    docker("exec", server.container, "chmod", "600", "/tmp/tweebyte.key")
    server.sql("ALTER SYSTEM SET ssl_cert_file='/tmp/tweebyte.crt';\nALTER SYSTEM SET ssl_key_file='/tmp/tweebyte.key';\n"
               "ALTER SYSTEM SET ssl='on';\nSELECT pg_reload_conf();")
    for _ in range(20):
        if server.sql("SHOW ssl;") == "on":
            return
        time.sleep(0.2)
    raise ValueError("PostgreSQL did not accept its isolated test certificate")


def sqlserver_tls(server, files):
    cid = server.container
    folder = "/var/opt/mssql/tweebyte-tls"
    docker("exec", "-u", "0", cid, "mkdir", "-p", folder)
    for ext in ("crt", "key"):
        docker("cp", str(files / ("postgres." + ext)), cid + ":" + folder + "/database." + ext)
    docker("exec", "-u", "0", cid, "chown", "-R", "mssql:mssql", folder)
    docker("exec", "-u", "0", cid, "chmod", "600", folder + "/database.key")
    for setting, value in (("tlscert", folder + "/database.crt"), ("tlskey", folder + "/database.key"), ("forceencryption", "1")):
        docker("exec", "-u", "0", cid, "/opt/mssql/bin/mssql-conf", "set", "network." + setting, value)
    docker("restart", cid)
    for _ in range(90):
        try:
            if server.sql("SELECT 1;") == "1":
                return
        except RuntimeError:
            pass
        time.sleep(1)
    raise ValueError("SQL Server did not accept connections with the test certificate")


def service_config(host, role, engine, password, caller, budget=None, isolation_setting="READ COMMITTED", routing="primary", ack=None):
    jdbc, user = JDBC[engine]
    hostname = role + "-service-db"
    jdbc = jdbc.replace("127.0.0.1", hostname).replace("tb_user", "tb_" + role)
    r2dbc = URLS[engine].replace("127.0.0.1", hostname).replace("tb_user", "tb_" + role)
    if engine == "oracle":
        user = "tb_" + role
    if engine == "mysql":
        r2dbc = r2dbc.split("?")[0] + "?sslMode=VERIFY_IDENTITY&sslCa=/etc/tweebyte/tls/ca.crt"
    if engine == "mariadb":
        r2dbc = r2dbc.split("?")[0] + "?sslMode=verify-full&serverSslCert=/etc/tweebyte/tls/ca.crt"
    if host in REACTIVE_HIBERNATE:
        # Native clients take credentials and TLS settings separately from the service URI.
        r2dbc = r2dbc.split("?")[0]
    schema = {"postgresql": "public", "sqlserver": "dbo", "oracle": "TB_" + role.upper()}.get(engine, "tb_" + role)
    stack = "async" if host in BLOCKING else "reactive"
    plan = {"engine": engine, "host": host, "caller": caller, "stack": stack,
            "per_instance": budget or {"workers": 4, "connections": 4}, "isolation": {"setting": isolation_setting},
            "stores": {role: {"primary": {"jdbc": jdbc, "r2dbc": r2dbc, "schema": schema}}}}
    if engine == "oracle":
        tls = native_tls(plan, engine)
        plan["stores"][role]["primary"] = urls(engine, {"host": hostname, "database": "FREEPDB1", "schema": schema}, tls)
    if routing == "eligible" or ack == "remote_apply":
        plan.update(database_topology="primary-standby", read_routing=routing, postgresql_replication_ack=ack or "remote_apply")
        plan["stores"][role]["standby"] = {"jdbc": jdbc.replace(hostname, role + "-service-standby")}
    settings = runtime(plan, role)
    settings.update({"spring.flyway.user": user, "spring.flyway.password": password, "server.port": 9443,
                     "spring.data.redis.port": 6380, "spring.data.redis.lettuce.pool.min-idle": 0,
                     "management.tracing.enabled": False})
    datasource = "spring.datasource" if stack == "async" else "spring.r2dbc"
    settings.update({datasource + ".username": user, datasource + ".password": password})
    return settings


def download_asset(base, token, trust):
    req = Request(base + "/media/" + DOWNLOAD, headers={"Authorization": "Bearer " + token})
    expected = download_data()
    with urlopen(req, context=trust, timeout=15) as response:
        if response.status != 206:
            raise ValueError(f"expected a partial-content download, received HTTP {response.status}")
        content_range = response.headers.get("Content-Range")
        if content_range != f"bytes 0-{len(expected) - 1}/{len(expected)}" or response.read() != expected:
            raise ValueError("the returned range or bytes differ from the seeded media asset")
        return {"status": response.status, "content_range": content_range, "sha256": sha256(expected).hexdigest()}


def verify_tweet_edit(call, server, fixture_id, owner, tweet):
    route = "/tweet-service/tweets/" + owner + "/" + tweet
    writers = (("firstwriter", 3), ("secondwriter", 4))

    def content(tag, reader):
        return f"Conditional edit #{tag} #{tag}extra @reader{reader}"

    def verify_committed(tag, reader, version):
        expected = content(tag, reader)
        verify_graphs(server.engine, fixture_id, [(owner, tweet, version, expected)],
                      lambda sql: server.sql(sql, "tweet"))
        post = expect(call("GET", "/tweet-service/tweets/" + tweet), 200)
        if post.get("content") != expected or post.get("revision") != version:
            raise ValueError("the post-commit gateway read returned stale tweet content or revision")
        return {"revision": version, "content": expected, "hashtags": [tag, tag + "extra"], "mentioned_user": f"reader{reader}"}

    gate = Barrier(2)
    def edit(writer):
        gate.wait(timeout=15)
        return call("PUT", route, data={"content": content(*writer), "revision": 0})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(edit, writers))
    codes = sorted(code for code, _ in responses)
    if codes != [200, 409]:
        raise ValueError("conditional edit returned " + str(codes))
    outcomes = {status: writer for writer, (status, _) in zip(writers, responses, strict=True)}
    winner = verify_committed(*outcomes[200], 1)
    loser = outcomes[409][0]
    def check_absent(tag):
        query = f"SELECT COUNT(*) FROM hashtags WHERE text IN ({sql_text(tag)},{sql_text(tag + 'extra')});"
        if int(server.sql(query, "tweet")):
            raise ValueError("a rejected edit left new hashtag rows")
    check_absent(loser)

    # Fail the mention write inside the application's transaction, using the same valid payload on retry.
    retry = {"content": content("retrywriter", 0), "revision": 1}
    server.sql("ALTER TABLE mentions ADD CONSTRAINT tb_probe_mention CHECK (text <> 'reader0');", "tweet")
    try:
        expect(call("PUT", route, data=retry), 500)
        verify_committed(*outcomes[200], 1)
        check_absent("retrywriter")
    finally:
        drop = "DROP CHECK" if server.engine == "mysql" else "DROP CONSTRAINT"
        server.sql(f"ALTER TABLE mentions {drop} tb_probe_mention;", "tweet")
    expect(call("PUT", route, data=retry), 200)
    recovered = verify_committed("retrywriter", 0, 2)
    same_content = {"content": retry["content"], "revision": 2}
    expect(call("PUT", route, data=same_content), 200)
    expect(call("PUT", route, data=same_content), 409)
    unchanged = verify_committed("retrywriter", 0, 3)
    check_absent(loser)
    return {"concurrent_statuses": codes, "winner": winner, "failed_edit_status": 500,
            "after_retry": recovered, "after_same_content_edit": unchanged, "repeated_revision_status": 409}


def verify_journeys(edge, server, role_proof, fixture_id):
    owner = edge.ids["owner"]
    tweet = uuid_text(6, 1)
    cohort = uuid_text(8, 1)
    def call(method, path, actor="owner", data=None):
        return http(edge.edge + path, method, edge.tokens.get(actor), data, edge.trust)
    def check(name, test):
        try:
            detail = test()
            role_proof[name] = {"status": "passed", "result": detail}
        except Exception as exc:
            role_proof[name] = {"status": "failed", "error": str(exc)}
    def user_summary():
        user = expect(call("GET", "/user-service/users/summary/" + owner), 200)
        if user.get("id") != owner or user.get("user_name") != "reader1":
            raise ValueError("wrong user summary")
        return user["id"]

    def fixed_rate_read_contract(workload):
        key = {"owner": owner, "peer": edge.ids["peer"], "handle": "reader1"}
        reference, = snapshot(server.engine, fixture_id, workload, [key], lambda role, sql: server.sql(sql, role))
        paths = (["/user-service/users/" + owner] if workload == PROFILE else
                 [f"/tweet-service/tweets/{owner}/feed?page={n}&size={PAGE_SIZE}" for n in range(len(reference["pages"]))])
        pages = [expect(call("GET", path), 200) for path in paths]
        payload = json.dumps({"workload": workload, "reference": reference, "pages": pages}, sort_keys=True)
        contract = subprocess.run(["node", str(Path(__file__).with_name("check_read_payload.mjs")), "--gateway"],
                                  input=payload, text=True, stdout=subprocess.PIPE, check=True)
        return {"paths": paths, "ordered_ids": [[post["id"] for post in page] for page in reference["pages"]],
                "sql_and_http_sha256": sha256(payload.encode()).hexdigest(), **json.loads(contract.stdout)}
    def popular_hashtags():
        actual = expect(call("GET", "/tweet-service/tweets/hashtag/popular"), 200)
        column = key_sql(server.engine, "h.id")
        query = (f"SELECT {column}, h.text, COUNT(th.tweet_id) FROM hashtags h JOIN tweet_hashtag th ON h.id=th.hashtag_id "
                 "GROUP BY h.id, h.text ORDER BY COUNT(th.tweet_id) DESC, h.id;")
        expected = []
        for line in server.sql(query, "tweet").splitlines():
            if line.strip():
                identifier, label, count = line.replace("|", " ").split()
                expected.append({"id": str(UUID(identifier)), "text": label, "count": int(count)})
        if not expected or actual != expected:
            raise ValueError("the popular hashtag identifiers, counts or order differ from committed relations")
        return {"rows": len(expected), "total_relations": sum(tag["count"] for tag in expected)}
    def media_download():
        return download_asset(edge.edge + "/user-service", edge.tokens["owner"], edge.trust)
    def preview():
        path = "/user-service/media/" + PREVIEW + "/preview"
        body = {"password": "synthetic-preview-gate"}
        source = encoded_uuid(server.engine, PREVIEW)
        total = f"SELECT COUNT(*) FROM media_assets WHERE source_media_id={source};"
        if int(server.sql(total, "user")) != 0:
            raise ValueError("the synthetic original already has a preview")
        key = str(UUID(expect(call("POST", path, data=body), 200)["id"]))
        if expect(call("POST", path, data=body), 200).get("id") != key:
            raise ValueError("a second preview of the same original returned a different id")
        req = Request(edge.edge + "/user-service/media/" + key, headers={"Authorization": "Bearer " + edge.tokens["owner"]})
        with urlopen(req, context=edge.trust, timeout=15) as response:
            data = response.read()
            if response.status != 206 or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
                raise ValueError("the derived asset did not stream a complete JPEG")
        stored = (f"SELECT COUNT(*) FROM media_assets WHERE id={encoded_uuid(server.engine, key)} "
                  f"AND source_media_id={source} AND size_bytes={len(data)} AND checksum={crc32(data)} "
                  "AND content_type='image/jpeg' AND access_hash IS NOT NULL;")
        if int(server.sql(total, "user")) != 1 or int(server.sql(stored, "user")) != 1:
            raise ValueError("preview bytes, access gate or deduplication differed in the committed store")
        return {"source": PREVIEW, "id": key, "bytes": len(data), "sha256": sha256(data).hexdigest(), "committed_previews": 1}
    def profile():
        engine = server.engine
        uid, tid = encoded_uuid(engine, owner), encoded_uuid(engine, tweet)
        original = literal(engine, "created_at", STAMP)
        recent = literal(engine, "created_at", "2026-03-01 03:04:05")
        # Put the tweet with known interactions on page one even when native UUID order differs.
        server.sql(f"UPDATE tweets SET created_at={recent} WHERE id={tid};", "tweet")
        try:
            id_column = key_sql(engine, "p.id")
            page = server.sql(f"SELECT {id_column} FROM (SELECT id, ROW_NUMBER() OVER "
                              f"(ORDER BY created_at DESC,id DESC) AS position_in_profile FROM tweets WHERE user_id={uid}) p "
                              "WHERE p.position_in_profile<=10 ORDER BY p.position_in_profile;", "tweet")
            expected = [str(UUID(row.strip())) for row in page.splitlines() if row.strip()]
            user = expect(call("GET", "/user-service/users/" + owner), 200)
            posts = user.get("tweets", [])
            if user.get("id") != owner or not expected or expected[0] != tweet or [p["id"] for p in posts] != expected:
                raise ValueError("profile fan-out returned the wrong owner or tweet page")
            for key, column in (("followers", "followed_id"), ("following", "follower_id")):
                count = int(server.sql(f"SELECT COUNT(*) FROM follows WHERE {column}={uid} AND status='ACCEPTED';", "interaction"))
                if user.get(key) != count:
                    raise ValueError("profile fan-out returned the wrong " + key + " count")
            counts = [posts[0].get(key) for key in ("likes_count", "replies_count", "retweets_count")]
            if counts != [1, 1, 1]:
                raise ValueError("profile fan-out lost the seeded tweet's three interaction counts")
            return {"ordered_tweets": expected, "interactions": counts, "followers": user["followers"], "following": user["following"]}
        finally:
            server.sql(f"UPDATE tweets SET created_at={original} WHERE id={tid};", "tweet")
    def has_tweet(path, wanted=tweet):
        result = expect(call("GET", "/tweet-service/tweets/" + path), 200)
        if not isinstance(result, list) or not any(t.get("id") == wanted for t in result):
            raise ValueError("expected seeded tweet absent")
        return wanted

    def fuzzy_search():
        has_tweet("search/Native")
        # PostgreSQL 16 pg_trgm word_similarity for "qxvmark" yields 1, .75, .625
        # for the three accepted groups. A split word scores .54545, below the .6 threshold.
        texts = ["A QXVMARK record", "qxvmark", "qxvmarring", "qxvmarn", "qxvmar extra",
                 "abcqxvmarkxyz", "qxvma", "qxv mark", "qxv", "clean needle"]
        engine = server.engine
        author = encoded_uuid(engine, owner)
        expected = []
        inserts = []
        for n, body in enumerate(texts):
            tid = uuid_text(6, 2000000 + n)
            expected.append((tid, body))
            key = encoded_uuid(engine, tid)
            stamp = literal(engine, "created_at", f"2026-01-02 01:02:{n:02}")
            inserts.append(f"INSERT INTO tweets (id,user_id,version,content,created_at) "
                           f"VALUES ({key},{author},0,{sql_text(body)},{stamp});")
        server.sql("\n".join(inserts), "tweet")
        ranked = [expected[n] for n in (1, 0, 4, 3, 2, 6, 5)]
        for page in range(4):
            result = expect(call("GET", f"/tweet-service/tweets/search/qxvmark?page={page}&size=3"), 200)
            actual = [(row["id"], row["content"]) for row in result]
            if actual != ranked[3 * page:3 * (page + 1)]:
                raise ValueError(f"fuzzy search page {page} returned {actual!r}")
        return {"query": "qxvmark", "ordered_ids": [tid for tid, _ in ranked], "excluded": 3, "pages_checked": 4}

    def feed():
        engine = server.engine
        peer = edge.ids["peer"]
        author = encoded_uuid(engine, peer)
        follower = encoded_uuid(engine, owner)
        if int(server.sql(f"SELECT COUNT(*) FROM follows WHERE follower_id={follower} AND followed_id={author} "
                          "AND status='ACCEPTED';", "interaction")) != 1:
            raise ValueError("missing accepted follow for feed qualification")
        # All six roots sort ahead of the regular fixture. Ties exercise the database's native UUID order.
        posts = [uuid_text(6, 1000000 + n) for n in range(6)]
        relations = {}
        stamp = literal(engine, "created_at", "2026-02-01 03:04:05")
        for n, post in enumerate(posts):
            tid = encoded_uuid(engine, post)
            server.sql(f"INSERT INTO tweets (id,user_id,version,content,created_at) VALUES "
                       f"({tid},{author},0,'Feed probe {n}',{stamp});", "tweet")
            tags, mentions = [], []
            for i in range(n % 3):
                index = 1000000 + 2 * n + i
                label = f"feedtag{index}"
                hid = encoded_uuid(engine, uuid_text(7, index))
                mid = encoded_uuid(engine, uuid_text(9, index))
                user = uuid_text(1, i + 1)
                user_key = encoded_uuid(engine, user)
                handle = f"reader{i + 1}"
                server.sql(f"INSERT INTO hashtags (id,text) VALUES ({hid},'{label}');\n"
                           f"INSERT INTO tweet_hashtag (tweet_id,hashtag_id) VALUES ({tid},{hid});\n"
                           f"INSERT INTO mentions (id,user_id,text,tweet_id) VALUES ({mid},{user_key},'{handle}',{tid});", "tweet")
                tags.append(label)
                mentions.append((handle, user))
            relations[post] = (sorted(tags), sorted(mentions))

        projection = key_sql(engine, "feed_rows.id")
        reference = server.sql(f"SELECT {projection} FROM (SELECT id, ROW_NUMBER() OVER "
                               f"(ORDER BY created_at DESC, id DESC) AS position_in_feed "
                               f"FROM tweets WHERE user_id={author}) feed_rows "
                               "WHERE feed_rows.position_in_feed <= 6 ORDER BY feed_rows.position_in_feed;", "tweet")
        expected = [str(UUID(row.strip())) for row in reference.splitlines() if row.strip()]
        if len(expected) != len(posts) or set(expected) != set(posts):
            raise ValueError("independent SQL did not return the six fixture roots")
        for page in range(3):
            returned = expect(call("GET", f"/tweet-service/tweets/{owner}/feed?page={page}&size=2"), 200)
            if [entry["id"] for entry in returned] != expected[page * 2:(page + 1) * 2]:
                raise ValueError(f"feed page {page} lost, repeated or reordered a tweet")
            for entry in returned:
                tags = sorted(tag["text"] for tag in entry.get("hashtags", []))
                mentions = sorted((mention["text"], mention["user_id"]) for mention in entry.get("mentions", []))
                if entry["user_id"] != peer or (tags, mentions) != relations[entry["id"]]:
                    raise ValueError("feed returned the wrong author, hashtag or mention membership")
        return {"ordered_tweets": expected, "page_size": 2, "pages": 3, "relation_counts": [0, 1, 2]}
    def detail():
        result = expect(call("GET", "/tweet-service/tweets/" + tweet), 200)
        if result.get("id") != tweet or result.get("media_ids") != [PREVIEW]:
            raise ValueError("wrong tweet or media in seeded tweet detail")
        return tweet
    def stored_attachments(role, table, key):
        column = {"postgresql": "array_to_json(media_ids)::text", "oracle": "DBMS_LOB.SUBSTR(media_ids,4000,1)"}
        row = encoded_uuid(server.engine, key)
        stored = server.sql(f"SELECT {column.get(server.engine, 'media_ids')} FROM {table} WHERE id={row};", role)
        return json.loads(stored)
    def media_references(key, peer):
        requests = (("replies", {"tweet_id": key, "content": "Reply attachment", "media_ids": [DOWNLOAD]}),
                    ("retweets", {"original_tweet_id": key, "media_ids": [PREVIEW]}))
        for route, data in requests:
            response = expect(call("POST", "/interaction-service/" + route + "/" + peer, "peer", data), 200)
            if stored_attachments("interaction", route, str(UUID(response["id"]))) != data["media_ids"]:
                raise ValueError(route + " dropped the posted attachment")
        observed = {}
        for role, route, views in (("tweet", "/tweet-service/tweets/media/referenced", ("tweet",)),
                                   ("interaction", "/interaction-service/media/referenced", ("reply", "retweet"))):
            expected = []
            for view in views:
                rows = server.sql(f"SELECT media_id FROM {view}_media_references;", role)
                expected.extend(str(UUID(row.strip())) for row in rows.splitlines() if row.strip())
            actual = sorted(str(UUID(item)) for item in expect(call("GET", route), 200))
            if actual != sorted(expected) or not {DOWNLOAD, PREVIEW} <= set(actual):
                raise ValueError(role + " media references differ from the committed database views")
            observed[role] = actual
        return observed
    def tweet_media_write():
        expected = [DOWNLOAD, PREVIEW, DOWNLOAD]
        tags = ["attachmentprobe", "topic2"]
        peer = edge.ids["peer"]
        if int(server.sql("SELECT COUNT(*) FROM hashtags WHERE text='attachmentprobe';", "tweet")):
            raise ValueError("the new hashtag already exists before the tweet is created")
        body = {"content": "Ordered media #topic2 #attachmentprobe #attachmentprobe @reader2", "media_ids": expected}
        created = expect(call("POST", "/tweet-service/tweets/" + owner, data=body), 200)
        key = str(UUID(created["id"]))
        tid = encoded_uuid(server.engine, key)
        if stored_attachments("tweet", "tweets", key) != expected:
            raise ValueError("committed media ids lost order or duplicates")
        read = expect(call("GET", "/tweet-service/tweets/" + key), 200)
        if read.get("media_ids") != expected or read.get("user_id") != owner:
            raise ValueError("gateway did not return the committed attachments in order")
        stored_tags = server.sql("SELECT h.text FROM tweet_hashtag th JOIN hashtags h ON h.id=th.hashtag_id "
                                 f"WHERE th.tweet_id={tid} ORDER BY h.text;", "tweet")
        if ([row.strip() for row in stored_tags.splitlines() if row.strip()] != tags
                or sorted(tag["text"] for tag in read.get("hashtags", [])) != tags):
            raise ValueError("the created tweet must link the existing and new hashtags exactly once")
        uid = encoded_uuid(server.engine, peer)
        mentions = server.sql(f"SELECT COUNT(*) FROM mentions WHERE tweet_id={tid};", "tweet")
        expected_mention = server.sql(f"SELECT COUNT(*) FROM mentions WHERE tweet_id={tid} AND user_id={uid} AND text='reader2';", "tweet")
        if (int(mentions) != 1 or int(expected_mention) != 1
                or [(m["text"], m["user_id"]) for m in read.get("mentions", [])] != [("reader2", peer)]):
            raise ValueError("the created tweet did not retain the mentioned user")
        return {"media_ids": expected, "hashtags": tags, "mentioned_user": peer, "verified_by_sql": True,
                "media_references": media_references(key, peer)}
    def interactions():
        result = expect(call("POST", "/interaction-service/tweets/interactions", data=[tweet]), 200)
        if len(result) != 1 or [result[0].get(k) for k in ("likes", "replies", "retweets")] != [1, 1, 1]:
            raise ValueError("wrong seeded interaction counts")
        return [1, 1, 1]
    def follow():
        route = "/interaction-service/follows/" + owner + "/" + cohort
        expect(call("POST", route, "peer"), 403)
        status, body = call("POST", route)
        if status not in (200, 201, 204):
            raise ValueError("create follow returned " + str((status, body))[:180])
        predicate = "follower_id=" + encoded_uuid(server.engine, owner) + " AND followed_id=" + encoded_uuid(server.engine, cohort)
        if int(server.sql("SELECT COUNT(*) FROM follows WHERE " + predicate + ";", "interaction")) != 1:
            raise ValueError("missing committed follow")
        expect(call("DELETE", route), 204)
        if int(server.sql("SELECT COUNT(*) FROM follows WHERE " + predicate + ";", "interaction")):
            raise ValueError("deleted follow still present")
        return [status, 204]
    check("user-summary", user_summary)
    check(PROFILE, lambda: fixed_rate_read_contract(PROFILE))
    check(FEED, lambda: fixed_rate_read_contract(FEED))
    check("user-profile", profile)
    check("media-download", media_download)
    check("image-preview", preview)
    check("tweet-detail", detail)
    check("tweet-media-write", tweet_media_write)
    check("feed", feed)
    check("fuzzy-search", fuzzy_search)
    check("hashtag-search", lambda: has_tweet("search/hashtag/topic1"))
    check("popular-hashtags", popular_hashtags)
    check("interaction-counts", interactions)
    check("following-cache", lambda: following_cache(edge, server, lambda n: call("GET", "/interaction-service/follows/" + owner + "/following")))
    check("follow-create-delete", follow)
    check("tweet-edit-race", lambda: verify_tweet_edit(call, server, fixture_id, owner, tweet))


def repository_entries(events, caller, driver_file, host="", user_api=None, role=None, engine=None, scope="social"):
    observed = user_store_entries(events, user_api) if user_api else [e for e in events if e["layer"] == "repository"]
    if host in DIRECT_ORM:
        observed = user_store_entries(events, host) if role == "user" else direct_role_entries(events, host, role, engine, scope)
    if not observed:
        raise ValueError("the application made no observed repository calls")
    if caller in ("platform", "virtual"):
        wrong = [(e["owner"], e["method"], e["threadName"]) for e in observed if e["virtual"] != (caller == "virtual")]
        if wrong:
            raise ValueError(f"{caller} caller mismatch at repository entry: {wrong[:5]}")
    native = [e for e in events if e["layer"] == "driver" and re.search(r"/" + re.escape(driver_file) + r"(?:!/?|/)?$", e["jar"])]
    if not native:
        raise ValueError("the qualification observer did not record a statement from " + driver_file)
    keys = ("owner", "method", "threadName", "virtual")
    counts = Counter(tuple(e[k] for k in keys) for e in observed)
    layer = "store" if user_api or host in DIRECT_ORM else "repository"
    result = {layer: [{**dict(zip(keys, entry)), "calls": n} for entry, n in sorted(counts.items())],
              "driver_calls": len(native), "driver_threads": sorted({e["threadName"] for e in native}),
              "driver_isolation": sorted({e["isolation"] for e in native if e["isolation"]})}
    if user_api or host in DIRECT_ORM:
        callers = {(entry["threadName"], entry["virtual"]) for entry in observed}
        linked = sum((entry["threadName"], entry["virtual"]) in callers for entry in native)
        if not linked:
            raise ValueError("the store and its physical driver shared no observed caller")
        result.update(api=user_api or host, caller_linked_driver_calls=linked)
    if host in REACTIVE_HIBERNATE or host == "jooq":
        expected = ("ro.tweebyte.persistence.jooq.JooqStatement" if host == "jooq" else
                    "ro.tweebyte.persistence.hibernate.HibernateProvider$" + host.removeprefix("hibernate-").title() + "Session")
        calls = [e for e in events if e["layer"] == "store" and e["owner"] == expected and e["method"] == "execute"]
        if not calls:
            raise ValueError(f"no SQL call entered {expected}")
        result["sql_provider"] = {"class": expected, "calls": len(calls), "threads": sorted({e["threadName"] for e in calls})}
    return result


def recorded_calls(container, name, filename, stack_depth=None):
    diagnostic(container, "jcmd", "1", "JFR.stop", "name=" + name, "filename=/proof/" + filename)
    depth = ["--stack-depth", str(stack_depth)] if stack_depth is not None else []
    data = diagnostic(container, "jfr", "print", "--json", *depth, "--events", "ro.tweebyte.PhaseBCall", "/proof/" + filename)
    return [e["values"] for e in json.loads(data)["recording"]["events"]]


def media_driver_calls(events, driver, resident):
    calls = [e for e in events if e["layer"] == "driver"]
    physical = [e for e in calls if re.search(r"/" + re.escape(driver) + r"(?:!/?|/)?$", e["jar"])]
    if resident and (calls or any(e["layer"] == "workload-connection" for e in events)):
        raise ValueError("a resident media request reached a database driver")
    if not resident and not physical:
        raise ValueError("a cold media request did not reach the registered database driver")
    return len(physical)


def process_media(nodes, edge, trust, proof):
    expected = {name: proof["journeys"][name]["result"] for name in ("media-download", "image-preview")}
    driver = Path(proof["loaded"]["user"]["driver"]["path"]).name
    token = edge.tokens["owner"]
    result = {}
    for cid, directory in nodes:
        base = process_url(cid, "user")
        result[directory.name] = {}
        for feature in expected:
            expect(http(base + "/media/cache", "DELETE", token, context=trust), 204)
            samples = {}
            for state in ("cold", "resident"):
                name = feature + "-" + state
                diagnostic(cid, "jcmd", "1", "JFR.start", "name=" + name, "settings=profile")
                if feature == "media-download":
                    if download_asset(base, token, trust) != expected[feature]:
                        raise ValueError(directory.name + " returned different media bytes from the website")
                else:
                    response = http(base + "/media/" + PREVIEW + "/preview", "POST", token,
                                    {"password": "synthetic-preview-gate"}, trust)
                    if expect(response, 200)["id"] != expected[feature]["id"]:
                        raise ValueError(directory.name + " returned a different committed preview")
                filename = name + ".jfr"
                events = recorded_calls(cid, name, filename)
                samples[state] = {"driver_events": media_driver_calls(events, driver, state == "resident"),
                                  "jfr_sha256": file_sha(directory / filename)}
            result[directory.name][feature] = samples
    return result


def mapped_shelf_trace(events, host, driver_file):
    api = host.removeprefix("hibernate-")
    session_class = f"org.hibernate.reactive.{api}.impl.{api.title()}SessionImpl"
    entered = Counter(e["method"] for e in events if e["layer"] == "store"
                      and e["owner"] == "ro.tweebyte.tweetservice.collections.HibernateShelfStore")
    stock = [e for e in events if e["layer"] == "hibernate"]
    methods = Counter(e["method"] for e in stock)
    if {e["owner"] for e in stock} != {session_class}:
        raise ValueError("the stock Hibernate session API differs from the requested Collections profile")
    forwarded = any(e["layer"] == "store" and "HibernateProvider$" in e["owner"] and e["method"] == "execute" for e in events)
    if forwarded or {"createNativeQuery", "createNativeMutationQuery"} & methods.keys():
        raise ValueError("a mapped Collections journey forwarded raw SQL")
    native = [e for e in events if e["layer"] == "driver" and re.search(r"/" + re.escape(driver_file) + r"(?:!/?|/)?$", e["jar"])]
    if not native:
        raise ValueError(f"no physical statements from {driver_file} in the Collections trace")
    return {"store_calls": dict(entered), "session": session_class, "methods": dict(methods),
            "threads": sorted({e["threadName"] for e in stock}), "driver": driver_file, "driver_calls": len(native)}


def mapped_collections(events, host, driver_file):
    trace = mapped_shelf_trace(events, host, driver_file)
    operations = {"page", "one", "catalog", "tree", "create", "rename", "append"}
    missing = operations - trace["store_calls"].keys()
    if missing:
        raise ValueError(f"mapped shelf operations missing from trace: {sorted(missing)}")
    methods = trace["methods"].keys()
    if not {"find", "fetch", "createSelectionQuery", "createMutationQuery", "flush"} <= methods or not ({"persist", "persistAll"} & methods):
        raise ValueError(f"missing stock entity calls in Collections trace: {sorted(methods)}")
    return {**trace, "store_operations": sorted(operations)}


def check_fetch_trace(events, host, driver, store_method, fetches, selections):
    trace = mapped_shelf_trace(events, host, driver)
    methods = trace["methods"]
    routes = {"one", "catalog", "tree", "page", "append", "rename", "create"}
    calls = {key: count for key, count in trace["store_calls"].items() if key in routes}
    if calls != {store_method: 1} or {"persist", "persistAll", "createMutationQuery"} & methods.keys():
        raise ValueError(f"unexpected shelf operation during {store_method}: {calls}, {methods}")
    if (methods.get("fetch", 0) != fetches or methods.get("createSelectionQuery", 0) != selections
            or bool(methods.get("find", 0)) != (store_method != "catalog")):
        raise ValueError(f"{store_method} expected {fetches} explicit fetches and {selections} selections, saw {methods}")
    return trace


def shelf_fetch_plans(nodes, edge, graph, host, driver):
    root = graph[0]["shelf"]
    path = "/shelves/" + root["id"]
    owner_catalog = "/owners/" + root["ownerId"] + "/catalog?limit=1&offset=0"
    # One explicit collection fetch per visited shelf and one association fetch per card link.
    cases = (
        ("header", "one", path, root, 0, 0),
        ("joined-catalog", "catalog", owner_catalog, graph[:1], 0, 2),
        ("lazy-root", "tree", path + "/tree?depth=0&width=1", graph[:1], 1 + len(graph[0]["cards"]), 0),
        ("lazy-tree", "tree", path + "/tree?depth=2&width=1", graph, sum(1 + len(row["cards"]) for row in graph), 2),
    )
    results = {}
    for name, operation, url, expected, fetches, selections in cases:
        for cid, _ in nodes:
            diagnostic(cid, "jcmd", "1", "JFR.start", "name=" + name, "settings=profile")
        observed = expect(edge.call("GET", url, "shelfowner"), 200)
        filename = name + ".jfr"
        events = [event for cid, _ in nodes for event in recorded_calls(cid, name, filename)]
        if observed != expected:
            raise ValueError(name + " returned a different committed shelf, card membership or order")
        trace = check_fetch_trace(events, host, driver, operation, fetches, selections)
        results[name] = {**trace, "path": url, "jfr_sha256": {folder.name: file_sha(folder / filename) for _, folder in nodes}}
    return results


def direct_jooq_collections(events, driver_file):
    store = "ro.tweebyte.tweetservice.collections.DirectJooqShelfDatabase"
    calls = Counter(e["method"] for e in events if e["layer"] == "store" and e["owner"] == store)
    if not {"rows", "update", "transaction"} <= calls.keys():
        raise ValueError("the direct jOOQ store did not read, write and open a transaction")
    if any(e["layer"] == "store" and e["owner"] == "ro.tweebyte.persistence.jooq.JooqStatement" for e in events):
        raise ValueError("a direct jOOQ shelf request forwarded SQL through the Spring connection wrapper")
    stock = Counter(e["method"] for e in events if e["layer"] == "jooq" and e["owner"] == "org.jooq.impl.DefaultDSLContext")
    native = [e for e in events if e["layer"] == "driver" and re.search(r"/" + re.escape(driver_file) + r"(?:!/?|/)?$", e["jar"])]
    if not {"resultQuery", "query", "transactionPublisher"} <= stock.keys() or not native:
        raise ValueError("the scope is missing a stock jOOQ call or the selected physical R2DBC driver")
    return {"store": store, "store_calls": dict(calls), "dsl_calls": dict(stock),
            "driver": driver_file, "driver_calls": len(native)}


def wait_for_interaction_restart(edge, instance, probe_trust):
    addresses = []

    def check_member():
        # Docker may replace a dynamically published port while the restarted member is coming up.
        base = process_url(instance, "interaction") if probe_trust else edge.edge + "/interaction-service"
        if not addresses or addresses[-1] != base:
            addresses.append(base)
        status, body = http(base + "/v3/api-docs", context=probe_trust or edge.trust)
        if probe_trust and status == 200 and (not isinstance(body, dict) or "/replies/tweet/{tweetId}/count" not in body.get("paths", {})):
            return 503, None
        return status, body

    try:
        ready(check_member, instance, "restarted interaction service")
    except ValueError as exc:
        raise ValueError(f"{exc}. Observed readiness addresses {addresses}") from exc
    return addresses


def check_scheduled_cleanup(edge, server, instance, probe_trust=None):
    engine = server.engine
    owner = encoded_uuid(engine, edge.ids["owner"])
    missing = encoded_uuid(engine, uuid_text(6, 8000000))
    absent_user = encoded_uuid(engine, uuid_text(1, 8000000))
    stamp = literal(engine, "created_at", STAMP)
    if int(server.sql(f"SELECT COUNT(*) FROM tweets WHERE id={missing};", "tweet")):
        raise ValueError("the orphan fixture references a live tweet")
    kinds = {"follows": 2, "likes": 3, "replies": 4, "retweets": 5}
    stale = {table: [encoded_uuid(engine, uuid_text(kind, 8000000))] for table, kind in kinds.items()}
    stale["likes"].append(encoded_uuid(engine, uuid_text(3, 8000001)))
    like_tweet, like_reply = stale["likes"]
    server.sql("\n".join((
        f"INSERT INTO follows (id,follower_id,followed_id,status,created_at) VALUES ({stale['follows'][0]},{owner},{absent_user},'REJECTED',{stamp});",
        f"INSERT INTO likes (id,user_id,likeable_id,likeable_type,created_at) VALUES ({like_tweet},{owner},{missing},'TWEET',{stamp});",
        f"INSERT INTO likes (id,user_id,likeable_id,likeable_type,created_at) VALUES ({like_reply},{owner},{missing},'REPLY',{stamp});",
        f"INSERT INTO replies (id,tweet_id,user_id,content,created_at) VALUES ({stale['replies'][0]},{missing},{owner},'orphan reply',{stamp});",
        f"INSERT INTO retweets (id,original_tweet_id,retweeter_id,content,created_at) VALUES ({stale['retweets'][0]},{missing},{owner},'orphan quote',{stamp});",
    )), "interaction")
    live = {table: [encoded_uuid(engine, uuid_text(kind, 1))] for table, kind in kinds.items()}
    def counts(selected):
        queries = [f"SELECT '{table}', COUNT(*) FROM {table} WHERE id IN ({','.join(ids)})" for table, ids in selected.items()]
        result = server.sql(" UNION ALL ".join(queries) + ";", "interaction")
        # psql separates fields with a pipe. The other native clients use whitespace.
        return {table: int(n) for table, n in (line.replace("|", " ").split() for line in result.splitlines() if line.strip())}
    before = counts(stale)
    controls = counts(live)
    if before != {table: len(ids) for table, ids in stale.items()} or controls != dict.fromkeys(live, 1):
        raise ValueError(f"incomplete cleanup fixtures: {before}, controls {controls}")
    docker("restart", instance)
    addresses = wait_for_interaction_restart(edge, instance, probe_trust)
    until = time.monotonic() + 60
    while True:
        after = counts(stale)
        if after == dict.fromkeys(stale, 0):
            break
        if time.monotonic() >= until:
            raise ValueError(f"scheduled cleanup did not remove the injected rows: {after}")
        time.sleep(1)
    if counts(live) != controls:
        raise ValueError("scheduled cleanup removed a valid follow, like, reply or quote")
    if "Cleanup failed for " in docker("logs", instance):
        raise ValueError("a scheduled cleanup failed during startup or the restart")
    return {"startup_delay_hours": 0, "rows_before": before, "rows_after": after, "valid_rows_preserved": controls,
            "readiness_addresses": addresses}


def record_database_exit(server, dest, proof):
    if not server.container:
        return
    result = subprocess.run(["docker", "inspect", "-f", "{{json .State}}", server.container], capture_output=True, text=True)
    if result.returncode:
        proof["database_at_teardown"] = {"inspect_error": result.stderr.strip().replace(server.password, "[redacted]")}
        return
    state = json.loads(result.stdout)
    proof["database_at_teardown"] = {key: state[key] for key in ("Status", "OOMKilled", "ExitCode", "StartedAt", "FinishedAt")}
    proof["database_at_teardown"]["container"] = server.container
    if state["Status"] != "running":
        logs = subprocess.run(["docker", "logs", "--tail", "300", server.container], capture_output=True, text=True)
        path = dest / "database-exit.log"
        path.write_text((logs.stdout + logs.stderr).replace(server.password, "[redacted]"))
        proof["database_at_teardown"]["log_sha256"] = file_sha(path)


def launch_service(stack, edge, role, folder, runtime_image, observer, fixture, directory, config, budget, identity, ordinal, wallet=None, provider_types=(), coverage_agent=None):
    directory.mkdir()
    options = jvm_options(budget) if budget else ["-Xmx480m"]
    if coverage_agent:
        options.append("-javaagent:/coverage-agent.jar=destfile=/proof/jacoco.exec,includes=ro.tweebyte.*")
    if observer:
        options.append("-javaagent:/proof-agent.jar")
        if provider_types:
            options.append("-Dtweebyte.qualification.provider-types=" + ",".join(provider_types))
    options.append("-Xlog:class+load=info:file=/proof/classes.log")
    if observer and config.get("tweebyte.persistence.api") in DIRECT_ORM and role == "interaction" and config.get("app.cleanup.scheduler.initial-delay-hours") == 0:
        options.append("-XX:StartFlightRecording=name=maintenance,settings=profile,maxsize=32m")
    if runtime_image:
        content = [*image_user(directory), *image_tls(edge.tls, role), "-e", "JAVA_TOOL_OPTIONS=" + " ".join(options)]
        command = []
    elif (folder / "lib").is_dir():
        content = [*mount(folder, "/bundle"), *mount(edge.tls, "/etc/tweebyte/tls")]
        if (folder / "start").is_file():
            command = ["env", "JAVA_TOOL_OPTIONS=" + " ".join(options), "sh", "/bundle/start"]
        else:
            command = ["java", *options, "-jar", "/bundle/app.jar"]
    else:
        content = [*mount(folder / "app.jar", "/app/service.jar"), *mount(edge.tls, "/etc/tweebyte/tls")]
        command = ["java", *options, "-jar", "/app/service.jar"]
    if wallet and runtime_image:
        content.extend(mount(wallet, "/etc/tweebyte/tls/oracle-wallet"))
    if config.get("spring.main.sources") == "file:" + ROUTING_PATH:
        content.extend(mount(ROUTING_XML, ROUTING_PATH))
    alias = role + ("-instances" if edge.router else "-service")
    env = {**os.environ, "VAULT_TOKEN": edge.vault_token, "SPRING_APPLICATION_JSON": json.dumps(config)}
    binding = ["-p", f"127.0.0.1::{edge.ports[role]}", "--network-alias", f"{role}-service-{ordinal}"] if budget else []
    cid = launch(stack, edge.network, alias, runtime_image or JDK,
                 ["--memory", f"{budget['memory_mib']}m" if budget else "896m", *binding, *content,
                  *(mount(observer, "/proof-agent.jar") if observer else []),
                  *(mount(coverage_agent, "/coverage-agent.jar") if coverage_agent else []),
                  *mount(fixture / role / "migration", "/etc/tweebyte/migrations"),
                  "--mount", f"type=bind,src={directory},dst=/proof", "-e", "SPRING_APPLICATION_JSON",
                  "-e", "VAULT_TOKEN", "-e", "VAULT_URI=http://vault:8200", "-e", "CACHE_HOST=redis",
                  "-e", "KEYCLOAK_BASE_URI=http://identity:8080", *edge.urls], command, env,
                 cpus=budget["millicpu"] / 1000 if budget else 1)
    stack.callback(store_log, cid, directory / "application.log")
    base = process_url(cid, role) if budget else edge.edge + "/" + role + "-service"
    ready(lambda: http(base + "/v3/api-docs", context=identity if budget else edge.trust), cid, directory.name)
    return cid, directory


def check(engine, host, bundles, dest, caller=None, observer=None, fixture_id=None, check_cleanup=False, collections=False,
          require_mapped=False, cucumber=None, database_memory_mib=None, user_api=None, runtime_images=None, frontend_images=None,
          browser_image=None, instances=None, budget_target=None, db_topology="primary", requested_isolation=None, check_process_media=False,
          check_fetch_plans=False, cucumber_revision=None, check_ai_database=False, required_platform=None, routing="primary", ack=None,
          check_routing_resume=False, coverage_agent=None):
    if coverage_agent and (not coverage_agent.is_file() or host not in REACTIVE_HIBERNATE
                           or not collections or runtime_images or instances not in (None, 1)):
        raise ValueError("coverage requires one bundled Hibernate service and the Collections contract")
    if required_platform:
        database_platform.require_host(required_platform)
    cucumber_revision = select_revision(cucumber, cucumber_revision)
    caller = caller or ("platform" if host in BLOCKING else "reactive")
    if (host not in BLOCKING) != (caller == "reactive"):
        raise ValueError(f"{host} does not use a {caller} repository caller")
    require_mapped = require_mapped or check_fetch_plans
    if require_mapped and (not observer or host not in REACTIVE_HIBERNATE):
        raise ValueError("mapped Collections qualification requires a Hibernate host and its observer")
    if host in DIRECT_ORM and not observer:
        raise ValueError("whole-service direct ORM qualification requires its API and driver observer")
    if user_api and (host != "spring-jpa" or user_api not in ("entity-manager", "hibernate-session") or not observer):
        raise ValueError("a direct user-service API requires the Spring JPA application and its qualification observer")
    if not has_social_target(host, engine):
        raise ValueError(f"{host} has no packaged gateway qualification for {engine}")
    if frontend_images and not runtime_images:
        raise ValueError("the website qualification requires verified backend runtime images")
    if browser_image and (not frontend_images or not re.fullmatch(r"sha256:[0-9a-f]{64}", browser_image)):
        raise ValueError("the browser check requires the production frontend and an immutable local driver image ID")
    if instances is not None and (not frontend_images or not observer):
        raise ValueError("instance qualification requires packaged frontend and backend images and the repository observer")
    if budget_target and instances is None:
        raise ValueError("a budget target requires an explicit instance count")
    if check_process_media and instances is None:
        raise ValueError("process-local media qualification requires an explicit instance count and observer")
    if check_ai_database and not observer:
        raise ValueError("AI database qualification requires the physical driver observer")
    if requested_isolation and not observer:
        raise ValueError("checking an explicit isolation level requires the workload connection observer")
    level = isolation(engine, requested_isolation or "READ COMMITTED")
    eligible = routing == "eligible"
    if engine == "postgresql" and db_topology == "primary-standby":
        ack = ack or ("remote_apply" if eligible else "asynchronous")
    elif ack is not None:
        raise ValueError("the PostgreSQL replication acknowledgment applies only to a primary and standby")
    synchronous = ack == "remote_apply"
    if check_routing_resume and not synchronous:
        raise ValueError("the live routing resume checks require the synchronous PostgreSQL fixture")
    if (eligible and not synchronous) or (synchronous and host not in BLOCKING):
        raise ValueError("the matched synchronous routing control requires a blocking PostgreSQL host")
    if eligible and (engine != "postgresql" or host not in BLOCKING or db_topology != "primary-standby"
                     or level["setting"] == "SERIALIZABLE"):
        raise ValueError("eligible routing needs a blocking PostgreSQL host with a hot standby and supported isolation")
    if db_topology not in ("primary", "primary-standby") or db_topology == "primary-standby" and (
            engine not in ("postgresql", "mysql", "mariadb") or instances is None):
        raise ValueError("the whole-app standby fixture requires PostgreSQL, MySQL or MariaDB and an explicit application instance count")
    budget = None
    if instances is not None:
        total = json.loads((budget_target or ROOT / "deployment/phase-b/target.example.json").read_text())["budget_per_role"]
        budget = budgets(total, instances)
    check_direct_jooq = host == "jooq" and collections and observer is not None
    dest.mkdir(parents=True, exist_ok=False)
    proof = {"engine": engine, "host": host, "caller_requested": caller, "jdk_image": JDK, "db_image": IMAGES[engine],
             "packages": {}, "journeys": {}, "qualification_sha256": {
                 name: file_sha(Path(__file__).with_name(name))
                 for name in ("check_gateway_social.py", "check_gateway_collections.py", "app_instances.py", "pg_standby.py",
                              "innodb_standby.py", "workload_isolation.py", "blocking_trace.py", "register.py", "fixture.py",
                              "plan.py", "render.py", "cucumber.py", "read_witness.py", "read_response.mjs", "check_read_payload.mjs")}}
    if required_platform:
        proof["qualification_sha256"]["database_platform.py"] = file_sha(Path(database_platform.__file__))
    if host in DIRECT_ORM:
        proof["qualification_sha256"]["check_jdbc_calls.py"] = file_sha(ROOT / "testing/phase_b/check_jdbc_calls.py")
    if check_ai_database:
        proof["qualification_sha256"]["ai_routes.py"] = file_sha(Path(ai_routes.__file__))
    proof["isolation"] = {"requested": level["requested"], "expected_effective": level["expected_effective"], "workload_connections": {}}
    if budget:
        proof["app_topology"] = {"instances_per_role": instances, "db_topology": db_topology, "read_routing": routing,
                                 "budget_per_role": total, "per_instance": budget, "processes": {}}
        proof["qualification_sha256"].update({str(path): file_sha(ROOT / path) for path in
                                             ("deployment/collections/pg-standby.sh", "testing/collections/binlog_local.py",
                                              "deployment/docker-compose/tls/gen-certs.sh")})
        if ack:
            proof["app_topology"]["postgresql_replication_ack"] = ack
        if synchronous:
            proof["qualification_sha256"][ROUTING_XML.name] = file_sha(ROUTING_XML)
            if check_routing_resume:
                proof["qualification_sha256"]["pg_route_probe.py"] = file_sha(ROOT / "testing/phase_b/pg_route_probe.py")
    if user_api:
        proof["user_service_api"] = user_api
    try:
        source = bundles.parent / "source-commit.txt"
        if source.is_file():
            revision = source.read_text().strip()
            if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
                raise ValueError("the bundle source revision must be a full Git object ID")
            proof["source_commit"] = revision
        if observer:
            proof["observer_sha256"] = file_sha(observer)
        registers = {}
        proof["tree_sha256"] = {}
        proof["loaded"] = {}
        for role in ("gateway", *ROLES):
            folder = bundles / bundle_key(host, role)
            artifact = folder if (folder / "lib").is_dir() else folder / "app.jar"
            registers[role] = verify(artifact, folder / "runtime-tree.json", host, engine, role)
            proof["tree_sha256"][role] = registers[role]["tree_sha256"]
        (dest / "package-register.json").write_text(json.dumps(registers, indent=2, sort_keys=True) + "\n")
        images = runtime_members(runtime_images, proof.get("source_commit"), host, registers) if runtime_images else {}
        if images:
            proof["runtime_images"] = images
            proof["runtime_image_register_sha256"] = file_sha(runtime_images)
        with tempfile.TemporaryDirectory(dir=dest) as work, ExitStack() as stack:
            directory = Path(work)
            server = Server(engine, database_memory_mib)
            proof["database_memory_mib"] = server.memory_mib
            stack.callback(server.close)
            stack.callback(record_database_exit, server, dest, proof)
            server.start()
            if required_platform:
                proof["native_database_platform"] = database_platform.capture(dest, required_platform, IMAGES[engine], server.container)
            proof["db_version"] = server.sql(VERSION[engine])
            isolation_options = {}
            for role in ROLES:
                server.provision(role)
                isolation_options[role] = workload_isolation.database_options(server, role, level["requested"])
            gateway_jar = bundles / bundle_key(host, "gateway") / "app.jar"
            proof["packages"]["gateway"] = file_sha(gateway_jar)
            actors = {"owner": uuid_text(1, 1), "peer": uuid_text(1, 2)}
            if collections or require_mapped:
                actors["shelfowner"] = str(UUID(int=501))
            router_image = json.loads((ROOT / "deployment/phase-b/site-images.json").read_text())["router"] if frontend_images else None
            instance_plan = {"host": host, "engine": engine, "caller": caller, "per_instance": budget,
                             "instances_per_role": instances, "db_topology": db_topology} if budget else None
            edge = Gateway(stack, directory, gateway_jar, dest, actors, functional_admin=cucumber is not None,
                           runtime_image=images.get("gateway"), router_image=router_image, instance_plan=instance_plan)
            identity = probe_identity(edge.tls, edge.password) if budget else None
            nodes = {"gateway": [(cid, dest.resolve() / f"gateway-{i}") for i, cid in enumerate(edge.gateway_nodes, 1)]}
            proof["jdk"] = {}
            aliases = [item for role in ROLES for item in ("--alias", role + "-service-db")]
            docker("network", "connect", *aliases, edge.network, server.container)
            stack.callback(docker, "network", "disconnect", edge.network, server.container)
            wallet = None
            if engine == "postgresql":
                postgres_tls(server, edge.tls)
            elif engine in ("mysql", "mariadb"):
                innodb_tls(server, edge.tls, "primary" if db_topology == "primary-standby" else None)
            elif engine == "sqlserver" and host in REACTIVE_HIBERNATE:
                sqlserver_tls(server, edge.tls)
            elif engine == "oracle":
                oracle_tls.install(server, edge.tls, directory)
                wallet = oracle_tls.pem_wallet(edge.tls / "oracle-wallet", edge.tls / "ca.crt")
                oracle_tls.observe_logins(server)
                proof["oracle_tcps"] = {"wallet_utility_sha256": oracle_tls.PKI_SHA256, "application_logins": {}}
                proof["qualification_sha256"]["oracle_tls.py"] = file_sha(Path(oracle_tls.__file__))
            configured_version = server.sql(VERSION[engine])
            if configured_version != proof["db_version"]:
                proof["database_version_before_configuration"] = proof["db_version"]
                proof["db_version"] = configured_version
            standby = None
            if db_topology == "primary-standby":
                witness = pg_standby if engine == "postgresql" else innodb_standby
                if engine == "postgresql":
                    standby = witness.start_standby(stack, server, edge, dest, synchronous)
                else:
                    standby, proof["app_topology"]["standby_connection_control"] = witness.start_standby(stack, server, edge, dest)
                proof["app_topology"]["standby_before_services"] = witness.replay(server, standby)
                standby_sessions = witness.application_sessions(standby)
            fixture = directory / "fixture"
            proof["fixture_id"] = str(fixture_id or uuid4())
            generate(engine, "sample", 2, proof["fixture_id"], fixture)
            manifest = dest / "fixture-manifest.json"
            manifest.write_bytes((fixture / "manifest.json").read_bytes())
            proof["fixture_manifest_sha256"] = file_sha(manifest)
            connections = {}
            for role in ROLES:
                folder = bundles / bundle_key(host, role)
                proof["packages"][role] = file_sha(folder / "app.jar")
                config = service_config(host, role, engine, server.password, caller, budget, level["setting"], routing, ack)
                config["server.port"] = edge.ports[role]
                if check_ai_database and role == "tweet":
                    config.update(ai_routes.MODEL_SETTINGS)
                if budget:
                    config.update(access_settings())
                if user_api and role == "user":
                    config["tweebyte.persistence.api"] = user_api
                connections[role] = config
                if check_cleanup and role == "interaction":
                    config["app.cleanup.scheduler.initial-delay-hours"] = 0
                nodes[role] = []
                for index in range(instances or 1):
                    target = dest.resolve() / (f"{role}-{index + 1}" if budget else role)
                    nodes[role].append(launch_service(stack, edge, role, folder, images.get(role), observer, fixture,
                                                      target, config, budget, identity, index + 1, wallet,
                                                      coverage_agent=coverage_agent if role == "tweet" else None))
                server.sql((fixture / role / "identity.sql").read_text(), role)
                server.sql((fixture / role / "seed.sql").read_text(), role)
            for role, members in nodes.items():
                for cid, target in members:
                    proof["jdk"][role] = jvm_build(cid)
                    if images:
                        user, image_id = docker("inspect", "-f", "{{.Config.User}} {{.Image}}", cid).split()
                        process = docker("exec", cid, "cat", "/proc/1/status")
                        uid, gid = (re.search(r"^" + key + r":\s+\d+\s+(\d+)", process, re.MULTILINE)[1] for key in ("Uid", "Gid"))
                        if image_id != images[role] or "0" in (uid, gid) or user != uid + ":" + gid:
                            raise ValueError(role + " started a different image or user")
                        proof.setdefault("process_identity", {})[role] = uid + ":" + gid
                    if budget:
                        pool_max = pool_limit(process_url(cid, role), identity, edge.actuator_password) if host in BLOCKING and role != "gateway" and not synchronous else None
                        proof["app_topology"]["processes"][target.name] = {
                            "container": cid, "image": images[role], "jdk": proof["jdk"][role], "uid_gid": user,
                            "resources": process_budget(role, cid, budget, pool_max)}
                        if synchronous and role in ROLES:
                            mounted = docker("exec", cid, "sha256sum", ROUTING_PATH).split()[0]
                            if mounted != file_sha(ROUTING_XML):
                                raise ValueError(target.name + " loaded a different routing configuration")
                            proof["app_topology"]["processes"][target.name]["routing_config_sha256"] = mounted
            if frontend_images:
                proof["frontend"] = frontend_route(stack, edge, dest, frontend_images, router_image)
            if observer:
                for role in ROLES:
                    for cid, _ in nodes[role]:
                        diagnostic(cid, "jcmd", "1", "JFR.start", "name=gateway", "settings=profile")
            before = route_counts(nodes) if budget else {}
            verify_journeys(edge, server, proof["journeys"], proof["fixture_id"])
            if budget:
                proof["app_topology"]["routed_requests"] = routed_changes(before, route_counts(nodes))
            for role in ROLES:
                combined = []
                for cid, target in nodes[role]:
                    if wallet:
                        proof["oracle_tcps"]["application_logins"][target.name] = oracle_tls.application_sessions(server, edge.network, cid, role)
                    loaded = loaded_profile(host, engine, target / "classes.log", registers[role])
                    proof["loaded"][role] = loaded
                    if observer:
                        events = recorded_calls(cid, "gateway", "entries.jfr")
                        combined.extend(events)
                        driver = Path(loaded["driver"]["path"]).name
                        if requested_isolation or host not in REACTIVE_HIBERNATE:
                            proof["isolation"]["workload_connections"][target.name] = workload_isolation.observed(
                                events, driver, host, engine, level["expected_effective"], isolation_options[role])
                        if budget:
                            entries = [e for e in events if e["layer"] == ("store" if host in DIRECT_ORM or user_api and role == "user" else "repository")]
                            physical = [e for e in events if e["layer"] == "driver" and re.search(r"/" + re.escape(driver) + r"(?:!/?|/)?$", e["jar"])]
                            if not entries or not physical:
                                raise ValueError(f"{target.name} did not record a persistence entry and physical statement")
                            proof["app_topology"]["processes"][target.name].update({
                                "loaded": loaded, "repository_or_store_events": len(entries),
                                "driver_events": len(physical), "jfr_sha256": file_sha(target / "entries.jfr")})
                if observer:
                    driver_file = Path(proof["loaded"][role]["driver"]["path"]).name
                    proof.setdefault("caller_observations", {})[role] = repository_entries(
                        combined, caller, driver_file, host, user_api=user_api if role == "user" else None, role=role, engine=engine)
                    if not budget:
                        proof["caller_observations"][role]["jfr_sha256"] = file_sha(nodes[role][0][1] / "entries.jfr")
            if instances == 2:
                urls = {r: [process_url(cid, r) for cid, _ in nodes[r]] for r in ("tweet", "interaction")}
                proof["app_topology"]["cross_instance"] = cross_instance_checks(edge, server, urls, identity)
            if check_process_media:
                proof["app_topology"]["process_media"] = process_media(nodes["user"], edge, identity, proof)
            if check_ai_database:
                proof["ai_database"] = ai_routes.check(nodes, edge, server, proof, dest)
            if collections or require_mapped:
                if require_mapped or check_direct_jooq or host in DIRECT_ORM:
                    for cid, _ in nodes["tweet"]:
                        diagnostic(cid, "jcmd", "1", "JFR.start", "name=shelves", "settings=profile")
                proof["collections"] = check_collections(engine, edge, server, "shelfowner")
                if require_mapped or check_direct_jooq or host in DIRECT_ORM:
                    events = [event for cid, _ in nodes["tweet"] for event in recorded_calls(cid, "shelves", "shelves.jfr")]
                    driver = Path(proof["loaded"]["tweet"]["driver"]["path"]).name
                    if host in DIRECT_ORM:
                        key, trace = "orm_trace", repository_entries(events, caller, driver, host, role="tweet", engine=engine, scope="shelves")
                    elif require_mapped:
                        key, trace = "entity_trace", mapped_collections(events, host, driver)
                    else:
                        key, trace = "jooq_trace", direct_jooq_collections(events, driver)
                    hashes = [file_sha(target / "shelves.jfr") for _, target in nodes["tweet"]]
                    proof["collections"][key] = {**trace, "jfr_sha256": hashes[0] if len(hashes) == 1 else hashes}
                    if check_fetch_plans:
                        graph = proof["collections"]["bookmark_graph"]["expected_graph"]
                        proof["collections"]["fetch_plans"] = shelf_fetch_plans(nodes["tweet"], edge, graph, host, driver)
            if check_cleanup:
                cid, target = nodes["interaction"][0]
                proof["scheduled_cleanup"] = check_scheduled_cleanup(edge, server, cid, identity)
                if host in DIRECT_ORM:
                    events = recorded_calls(cid, "maintenance", "cleanup.jfr")
                    driver = Path(proof["loaded"]["interaction"]["driver"]["path"]).name
                    trace = repository_entries(events, "scheduler", driver, host, role="interaction", scope="cleanup")
                    proof["scheduled_cleanup"]["orm_trace"] = {**trace, "jfr_sha256": file_sha(target / "cleanup.jfr")}
            if browser_image:
                proof["browser"] = browser_journey(edge, server, browser_image, dest)
            if cucumber is not None:
                user_hosts = [f"user-service-{i}" for i in range(1, instances + 1)] if budget else ["user-service"]
                media_urls = [f"https://{host_name}:{edge.ports['user']}/media/cache" for host_name in user_hosts]
                proof["cucumber"] = check_cucumber(edge, fixture, engine, host, connections, cucumber, dest / "cucumber",
                                                  media_urls, cucumber_revision, server.container)
                if not proof["cucumber"].get("passed"):
                    if db_exit := proof["cucumber"].get("database_exit_during_suite"):
                        raise ValueError(f"{engine} exited during Cucumber (status {db_exit['ExitCode']}, OOMKilled={db_exit['OOMKilled']})")
                    raise ValueError("the Cucumber functional suite failed. See cucumber/functional.log and the Failsafe report")
                if budget:
                    proof["cucumber"]["media_cache_resets"] = checked_media_resets(nodes["user"], proof["cucumber"]["scenarios"])
            if any(row["status"] != "passed" for row in proof["journeys"].values()):
                raise ValueError("one or more native social journeys failed")
            if standby:
                if synchronous:
                    addresses = {role: {innodb_standby.network_address(cid, edge.network): target.name for cid, target in nodes[role]} for role in ROLES}
                    proof["app_topology"]["standby"] = pg_standby.verify_synchronous(server, standby, standby_sessions, edge, addresses, eligible, dest)
                    for role in ROLES:
                        for cid, target in nodes[role]:
                            split = {"tweebyte-" + pool: connections[role][f"tweebyte.routing.{pool}-connections"] for pool in ("reader", "writer")}
                            observed = pool_limit(process_url(cid, role), identity, edge.actuator_password, split)
                            resources = proof["app_topology"]["processes"][target.name]["resources"]
                            resources.update(hikari_reported_maximum=int(observed), hikari_pools=split)
                    if check_routing_resume:
                        proof["app_topology"]["postgresql_resume"] = pg_standby.check_resume(server, standby)
                else:
                    proof["app_topology"]["standby"] = witness.verify_passive(server, standby, standby_sessions)
            if coverage_agent:
                cid, target = nodes["tweet"][0]
                docker("stop", "--time", "30", cid)
                execution = target / "jacoco.exec"
                if not execution.is_file() or not execution.stat().st_size:
                    raise ValueError("The mapped Collections test produced no JaCoCo execution data")
                proof["coverage_execution_sha256"] = file_sha(execution)
        if host in DIRECT_ORM:
            proof["jdbc_stack_audit"] = audit_jdbc_calls(dest, proof)
    except Exception as ex:
        proof["error"] = str(ex)
        raise
    finally:
        (dest / "receipt.json").write_text(json.dumps(proof, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=ENGINES, required=True)
    parser.add_argument("--host", choices=SOCIAL_HOSTS, required=True)
    parser.add_argument("--bundles", type=Path, required=True)
    parser.add_argument("--runtime-images", type=Path, help="start the verified local images or imported portable OCI images through their normal entry points")
    parser.add_argument("--frontend-images", type=Path, help="serve the production Angular site and send the functional journeys through nginx and the deployment router")
    parser.add_argument("--browser-image", help="use the packaged Chromium driver for real registration, compose and tweet detail")
    parser.add_argument("--instances", type=int, choices=(1, 2),
                        help="qualify each installed application instance and its share of the aggregate role budget through the website")
    parser.add_argument("--budget-target", type=Path, help="read budget_per_role from this target (default deployment/phase-b/target.example.json)")
    parser.add_argument("--db-topology", choices=("primary", "primary-standby"), default="primary",
                        help="exercise primary-only application traffic with PostgreSQL WAL or MySQL/MariaDB row-binlog replication")
    parser.add_argument("--isolation", help="select the service isolation and require a matching observation from each workload driver")
    parser.add_argument("--routing", choices=("primary", "eligible"), default="primary",
                        help="send read-only JDBC transactions to a synchronous PostgreSQL hot standby")
    parser.add_argument("--postgresql-replication-ack", choices=("asynchronous", "remote_apply"),
                        help="select remote_apply for a matched primary-only PostgreSQL routing control")
    parser.add_argument("--check-routing-resume", action="store_true", help="test monitoring, replay pause, acknowledgment drift and TLS identity on the disposable pair")
    parser.add_argument("--check-process-media", action="store_true", help="check the database access of cold and resident preview and download requests on each user process")
    parser.add_argument("--check-ai-database", action="store_true", help="record all data services during four individual synthetic AI requests")
    parser.add_argument("--caller", choices=("platform", "virtual", "reactive"))
    parser.add_argument("--user-api", choices=("entity-manager", "hibernate-session"),
                        help="exercise the selected API in the user service, retaining Spring Data JPA in the other roles")
    parser.add_argument("--observer", type=Path, help="qualification agent JAR for repository thread and driver observations")
    parser.add_argument("--fixture-id", type=UUID, help="reuse a synthetic fixture identity for an exact repeat")
    parser.add_argument("--check-cleanup", action="store_true", help="restart the packaged interaction service with an immediate first cleanup tick and verify its four jobs by SQL")
    parser.add_argument("--coverage-agent", type=Path, help="instrument the bundled Hibernate tweet service in CI")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--require-docker-platform", choices=database_platform.PLATFORMS,
                        help="require the Docker server and live database to use this platform and retain their observed identities")
    parser.add_argument("--database-memory-mib", type=int, help="memory limit in MiB for the disposable functional database")
    parser.add_argument("--check-collections", action="store_true", help="exercise authenticated shelf paging, lazy traversal, concurrent edits and transactional bookmark batches")
    parser.add_argument("--require-mapped-collections", action="store_true", help="require the seven shelf routes to use mapped Hibernate sessions, with a separate physical-driver trace")
    parser.add_argument("--check-fetch-plans", action="store_true", help="isolate header, joined catalog and lazy tree requests in separate Hibernate session and driver recordings")
    parser.add_argument("--cucumber", nargs="*", default=None, metavar="FEATURE",
                        help="run Cucumber against the installed target. Optionally select paths relative to features/.")
    parser.add_argument("--cucumber-revision", help="select the Git revision of the Cucumber suite (default HEAD at startup)")
    args = parser.parse_args()
    check(args.engine, args.host, args.bundles, args.out, args.caller, args.observer, args.fixture_id, args.check_cleanup,
          args.check_collections, args.require_mapped_collections, args.cucumber, args.database_memory_mib, args.user_api, args.runtime_images,
          args.frontend_images, args.browser_image, args.instances, args.budget_target, args.db_topology, args.isolation, args.check_process_media,
          args.check_fetch_plans, args.cucumber_revision, args.check_ai_database, args.require_docker_platform, args.routing,
          args.postgresql_replication_ack, args.check_routing_resume, args.coverage_agent)
