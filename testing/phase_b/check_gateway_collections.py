"""Run the packaged Tweebyte gateway and Quarkus Collections API with an isolated real identity realm, TLS and real databases."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import tempfile
import tarfile
from threading import Barrier
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from catalog import ENGINES, ROLES, ROOT
from check_fixture import IMAGES, Server, VERSION
from check_quarkus_service import URLS, USERS
from check_users import JDK
from register import file_sha
from render import PORT, TLS, identity_files, router_config, runtime
from schema import encoded_uuid, migrations

KEYCLOAK = "quay.io/keycloak/keycloak@sha256:82c5b7a110456dbd42b86ea572e728878549954cc8bd03cd65410d75328095d2"
VAULT = "hashicorp/vault@sha256:74a4ab138ab5d64725e89cd9a9c73f7040c7fe49e98b71697b275ca9a69919df"
REDIS = "redis@sha256:6aaf3f5e6bc8a592fbfe2cccf19eb36d27c39d12dab4f4b01556b7449e7b1f44"


def docker(*args, env=None, data=None):
    return subprocess.check_output(["docker", *args], text=True, env=env, input=data).strip()


def launch(stack, network, alias, image, options, args=(), env=None, cpus=1):
    cid = docker("run", "-d", "--name", "tb-accept-" + uuid4().hex[:12], "--network", network,
                 "--network-alias", alias, "--cpus", str(cpus), *options, image, *args, env=env)
    stack.callback(docker, "rm", "-fv", cid)
    return cid


def host_port(cid, port):
    template = '{{.State.Status}} {{json (index .NetworkSettings.Ports "' + str(port) + '/tcp")}}'
    end = time.monotonic() + 30
    while True:
        state, bindings = docker("inspect", "-f", template, cid).split(" ", 1)
        if state not in ("created", "running", "restarting"):
            raise ValueError(f"{cid} entered {state} before publishing port {port}")
        for binding in json.loads(bindings) or ():
            if binding["HostIp"] == "127.0.0.1" and binding["HostPort"]:
                return "127.0.0.1:" + binding["HostPort"]
        if time.monotonic() >= end:
            raise ValueError(f"{cid} did not publish loopback port {port}")
        time.sleep(0.25)


def http(url, method="GET", token=None, data=None, context=None, form=False):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        body = (urlencode(data) if form else json.dumps(data)).encode()
    req = Request(url, headers=headers, method=method, data=body)
    try:
        with urlopen(req, timeout=10, context=context) as reply:
            raw = reply.read()
            return reply.status, json.loads(raw) if raw else None
    except HTTPError as err:
        return err.code, err.read().decode(errors="replace")[:450]


def expect(result, code):
    if result[0] != code:
        raise ValueError(f"expected HTTP {code}, received {result[0]} {str(result[1])[:200]}")
    return result[1]


def ready(operation, cid, description, expected=200):
    end = time.monotonic() + 150
    last = ""
    while time.monotonic() < end:
        try:
            result = operation()
            if result[0] == expected:
                return
            last = str(result[0])
        except (ConnectionError, TimeoutError, URLError) as exc:
            last = type(exc).__name__
        if docker("inspect", "-f", "{{.State.Running}}", cid) != "true":
            state = docker("inspect", "-f", "exit={{.State.ExitCode}} oom={{.State.OOMKilled}} error={{.State.Error}}", cid)
            raise ValueError(f"{description} exited during startup ({state})")
        time.sleep(1)
    raise ValueError(f"{description} did not become ready (last result {last})")


def store_log(cid, path):
    with path.open("w") as target:
        subprocess.run(["docker", "logs", cid], stdout=target, stderr=subprocess.STDOUT)


def mount(source, dest):
    return ["--mount", f"type=bind,src={source.resolve()},dst={dest},readonly"]


def image_user(directory):
    uid, gid = (os.getuid(), os.getgid()) if os.getuid() else (65532, 65532)
    if not os.getuid():
        os.chown(directory, uid, gid)
    return ["--user", f"{uid}:{gid}"]


def image_tls(directory, role):
    return [arg for file in identity_files(role) for arg in mount(directory / file, TLS + "/" + file)]


def access_settings():
    return {"server.tomcat.accesslog.enabled": True, "server.tomcat.accesslog.directory": "/proof",
            "server.tomcat.accesslog.prefix": "requests", "server.tomcat.accesslog.suffix": ".log",
            "server.tomcat.accesslog.pattern": "%m %U%q %s", "server.tomcat.accesslog.buffered": False,
            "server.tomcat.accesslog.rotate": False, "logging.level.reactor.netty.http.server.AccessLog": "INFO"}


def jvm_options(budget):
    return [f"-Xmx{budget['heap_mib']}m", f"-Dreactor.netty.ioWorkerCount={budget['workers']}",
            "-Dreactor.netty.http.server.accessLogEnabled=true"]


class Gateway:
    def __init__(self, stack, directory, jar, output, owner_ids=None, functional_admin=False, runtime_image=None,
                 router_image=None, instance_plan=None, pki_for_service_image=False):
        self.instances = instance_plan["instances_per_role"] if instance_plan else 1
        budget = instance_plan["per_instance"] if instance_plan else None
        standby = instance_plan and instance_plan["db_topology"] == "primary-standby"
        self.network = docker("network", "create", "tb-edge-" + uuid4().hex[:12])
        stack.callback(docker, "network", "rm", self.network)
        self.router = None
        self.frontend = None
        self.ports = {role: PORT[role] if router_image else 9443 for role in ROLES}
        self.urls = [arg for role, port in self.ports.items() for arg in ("-e", f"{role.upper()}_SERVICE_URL=https://{role}-service:{port}/")]
        if router_image:
            config = directory / "haproxy.cfg"
            config.write_text(router_config(self.instances))
            aliases = [arg for role in ROLES for arg in ("--network-alias", role + "-service")]
            self.router = launch(stack, self.network, "gateway-service", router_image,
                                 ["--memory", "128m", "-p", "127.0.0.1::8080", *aliases, *mount(config, "/usr/local/etc/haproxy/haproxy.cfg")])
            stack.callback(store_log, self.router, output / "router.log")
        self.tls = directory / "tls"
        self.tls.mkdir()
        # The host must read the mode-0600 server key when it installs TLS in the database container.
        user_options = image_user(self.tls) if os.getuid() or runtime_image or pki_for_service_image else []
        self.password = secrets.token_hex(16)
        self.ids = owner_ids or {name: str(uuid4()) for name in ("owner", "peer")}
        self.client_secret = secrets.token_hex(20)
        self.tokens = {}
        env = {**os.environ, "TWEEBYTE_TLS_KEYSTORE_PASSWORD": self.password,
               "TWEEBYTE_TLS_TRUSTSTORE_PASSWORD": self.password, "TWEEBYTE_TLS_DAYS": "2",
               "TWEEBYTE_TLS_WITH_STANDBY": "true" if standby else "false"}
        shutil.copyfile(ROOT / "deployment/docker-compose/tls/gen-certs.sh", self.tls / "gen-certs.sh")
        with (output / "pki.log").open("w") as log:
            subprocess.run(["docker", "run", "--rm", "--cpus", "1", "--network", "none", *user_options,
                            "--mount", f"type=bind,src={self.tls.resolve()},dst=/tls",
                            "-e", "TWEEBYTE_TLS_KEYSTORE_PASSWORD", "-e", "TWEEBYTE_TLS_TRUSTSTORE_PASSWORD",
                            "-e", "TWEEBYTE_TLS_DAYS", "-e", "TWEEBYTE_TLS_WITH_STANDBY", JDK, "bash", "/tls/gen-certs.sh"],
                           env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
        self.trust = ssl.create_default_context(cafile=str(self.tls / "ca.crt"))
        self.redis = launch(stack, self.network, "redis", REDIS, ["--memory", "160m", *mount(self.tls, "/tls")],
                       ["sh", "-ec", "cp /tls/redis.crt /tls/redis.key /tls/ca.crt /data/ && "
                        "chown redis:redis /data/*.crt /data/redis.key && exec docker-entrypoint.sh redis-server "
                        "--port 0 --tls-port 6380 --tls-cert-file /data/redis.crt --tls-key-file /data/redis.key "
                        "--tls-ca-cert-file /data/ca.crt --tls-auth-clients no"])
        stack.callback(store_log, self.redis, output / "redis.log")
        vault_token = secrets.token_hex(20)
        vault_env = {**os.environ, "VAULT_DEV_ROOT_TOKEN_ID": vault_token, "VAULT_TOKEN": vault_token}
        self.vault_token = vault_token
        vault = launch(stack, self.network, "vault", VAULT, ["--memory", "640m", "-e", "GOMEMLIMIT=384MiB", "-e", "VAULT_DEV_ROOT_TOKEN_ID",
                       "-e", "VAULT_DEV_LISTEN_ADDRESS=0.0.0.0:8200", "-p", "127.0.0.1::8200"], env=vault_env)
        vault_url = "http://" + host_port(vault, 8200)
        ready(lambda: http(vault_url + "/v1/sys/health"), vault, "Vault")
        self.actuator_password = secrets.token_hex(15)
        kv = {"spring.ssl.bundle.jks.tweebyte.keystore.password": self.password,
              "spring.ssl.bundle.jks.tweebyte.truststore.password": self.password,
              "app.keycloak.client-secret": self.client_secret, "app.actuator.password": self.actuator_password,
              "spring.ai.openai.api-key": secrets.token_hex(16)}
        docker("exec", "-i", "-e", "VAULT_TOKEN", "-e", "VAULT_ADDR=http://127.0.0.1:8200",
               vault, "vault", "kv", "put", "secret/tweebyte", "-", data=json.dumps(kv), env=vault_env)
        realm = json.loads((ROOT / "deployment/docker-compose/keycloak/realm-export.json").read_text())
        client, = [c for c in realm["clients"] if c["clientId"] == "tweebyte-app"]
        client["secret"] = self.client_secret
        passcodes = {name: secrets.token_hex(20) for name in self.ids}
        for name, owner in self.ids.items():
            realm["users"].append({"username": name, "email": name + "@example.invalid", "emailVerified": True,
                                   "firstName": "Synthetic", "lastName": name, "enabled": True,
                                   "attributes": {"user_id": [owner]}, "credentials": [
                                       {"type": "password", "value": passcodes[name], "temporary": False}]})
        realm_file = directory / "tweebyte-realm.json"
        realm_file.write_text(json.dumps(realm))
        admin = []
        identity_env = None
        if functional_admin:
            self.admin_password = secrets.token_hex(24)
            admin = ["-e", "KEYCLOAK_ADMIN=fixture-admin", "-e", "KEYCLOAK_ADMIN_PASSWORD"]
            identity_env = {**os.environ, "KEYCLOAK_ADMIN_PASSWORD": self.admin_password}
        identity = launch(stack, self.network, "identity", KEYCLOAK,
                          ["--memory", "768m", "-e", "JAVA_OPTS_KC_HEAP=-Xms128m -Xmx384m", "-p", "127.0.0.1::8080",
                           *admin, *mount(realm_file, "/opt/keycloak/data/import/tweebyte-realm.json")],
                          ["start-dev", "--hostname=http://identity:8080", "--import-realm"], env=identity_env)
        stack.callback(store_log, identity, output / "identity.log")
        realm_url = "http://" + host_port(identity, 8080) + "/realms/tweebyte"
        ready(lambda: http(realm_url + "/.well-known/openid-configuration"), identity, "Keycloak")
        if functional_admin:
            master = "http://" + host_port(identity, 8080)
            code, token = http(master + "/realms/master/protocol/openid-connect/token", "POST", form=True,
                               data={"grant_type": "password", "client_id": "admin-cli", "username": "fixture-admin",
                                     "password": self.admin_password})
            if code != 200 or not token.get("access_token"):
                raise ValueError(f"disposable realm administrator login returned {code}")
            status, _ = http(master + "/admin/realms/tweebyte/users?max=1", token=token["access_token"])
            if status != 200:
                raise ValueError(f"disposable realm administrator cannot list fixture users: {status}")
        for name in self.ids:
            info = expect(http(realm_url + "/protocol/openid-connect/token", "POST", form=True,
                               data={"client_id": "tweebyte-app", "client_secret": client["secret"], "grant_type": "password",
                                     "username": name, "password": passcodes[name]}), 200)
            self.tokens[name] = info["access_token"]
        options = jvm_options(budget) if budget else ["-Xmx448m"]
        if runtime_image:
            content = [*user_options, *image_tls(self.tls, "gateway"), "-e", "JAVA_TOOL_OPTIONS=" + " ".join(options)]
            command = []
        else:
            content = [*mount(jar, "/app/gateway.jar"), *mount(self.tls, TLS)]
            command = ["java", *options, "-jar", "/app/gateway.jar"]
        alias = "gateway-instances" if self.router else "gateway-service"
        port = ["-p", "127.0.0.1::8080"] if budget or not self.router else []
        self.gateway_nodes = []
        for index in range(self.instances):
            extra = []
            if budget:
                evidence = output.resolve() / ("gateway-" + str(index + 1))
                evidence.mkdir()
                image_user(evidence)
                extra = ["--mount", f"type=bind,src={evidence},dst=/proof", "-e", "SPRING_APPLICATION_JSON"]
                vault_env["SPRING_APPLICATION_JSON"] = json.dumps({**runtime(instance_plan, "gateway"), **access_settings()})
            cid = launch(stack, self.network, alias, runtime_image or JDK,
                         ["--memory", f"{budget['memory_mib']}m" if budget else "768m", *port, *content, *extra,
                          "-e", "VAULT_TOKEN", "-e", "VAULT_URI=http://vault:8200", "-e", "KEYCLOAK_BASE_URI=http://identity:8080",
                          "-e", "CACHE_HOST=redis", *self.urls, "-e", "MANAGEMENT_TRACING_ENABLED=false"],
                         command, env=vault_env, cpus=budget["millicpu"] / 1000 if budget else 1)
            self.gateway_nodes.append(cid)
            stack.callback(store_log, cid, evidence / "application.log" if budget else output / "gateway.log")
            if budget:
                direct = "https://" + host_port(cid, 8080)
                ready(lambda: http(direct + "/tweet-service/collections/owners/" + self.ids["owner"] + "/shelves",
                                   context=self.trust), cid, "gateway instance", 401)
        self.cid = self.gateway_nodes[0]
        self.edge = "https://" + host_port(self.router or self.cid, 8080)
        self.base = self.edge + "/tweet-service/collections"
        ready(lambda: self.call("GET", "/owners/" + self.ids["owner"] + "/shelves"), self.cid, "gateway", 401)

    def call(self, method, path, actor=None, data=None):
        return http(self.base + path, method, self.tokens.get(actor), data, self.trust)


def verify_bookmark_graph(engine, gateway, server, owner, root, cards, actor):
    route = f"/owners/{owner}/shelves"
    child = expect(gateway.call("POST", route, actor, {"title": "Shared cards", "parentId": root["id"]}), 201)
    leaf = expect(gateway.call("POST", route, actor, {"title": "Empty shelf", "parentId": child["id"]}), 201)
    child_cards = [cards[1], cards[0]]
    child_route = f"{route}/{child['id']}/cards"
    requested = [card["id"] for card in child_cards]
    saved = expect(gateway.call("POST", child_route, actor, {"tweetIds": requested}), 200)
    if saved["id"] != child["id"] or saved["revision"] != child["revision"] + 1:
        raise ValueError("appending shared tweets changed the wrong shelf or revision")
    expect(gateway.call("POST", child_route, actor, {"tweetIds": [cards[0]["id"], cards[2]["id"]]}), 409)

    expected = [
        {"shelf": root, "cards": cards},
        {"shelf": saved, "cards": child_cards},
        {"shelf": leaf, "cards": []},
    ]
    tree = f"/shelves/{root['id']}/tree"
    for depth in (0, 1, 2):
        actual = expect(gateway.call("GET", f"{tree}?depth={depth}&width=1", actor), 200)
        if actual != expected[:depth + 1]:
            raise ValueError(f"the shelf tree at depth {depth} differs in membership, order or committed values")
    catalog = f"/owners/{owner}/catalog?limit=1"
    if expect(gateway.call("GET", catalog + "&offset=0", actor), 200) != expected[:1]:
        raise ValueError("the joined catalog page differs from the root returned by tree traversal")
    if expect(gateway.call("GET", catalog + "&offset=1", actor), 200) != []:
        raise ValueError("a child shelf or duplicate root appeared on the next catalog page")

    for entry in expected:
        header = entry["shelf"]
        sid = encoded_uuid(engine, header["id"])
        count = int(server.sql(f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={sid};", "tweet"))
        revision = int(server.sql(f"SELECT revision FROM reading_shelf WHERE id={sid};", "tweet"))
        if count != len(entry["cards"]) or revision != header["revision"]:
            raise ValueError("independent SQL found an unexpected bookmark count or shelf revision")
        for slot, card in enumerate(entry["cards"]):
            tid = encoded_uuid(engine, card["id"])
            query = f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={sid} AND tweet_id={tid} AND slot={slot};"
            found = server.sql(query, "tweet")
            if int(found) != 1:
                raise ValueError("independent SQL could not verify the complete bookmark key and slot")
    return {"tree_depths": [0, 1, 2], "expected_graph": expected, "duplicate_batch_status": 409,
            "catalog_pages_checked": 2}


def check_collections(engine, gateway, server, actor="owner"):
    receipt = {}
    owner = gateway.ids[actor]
    tweets = [str(UUID(int=n)) for n in (41, 17, 29)]
    cards = [{"id": tweet, "content": f"Synthetic post {i}"} for i, tweet in enumerate(tweets)]
    for card in cards:
        server.sql(f"INSERT INTO tweets(id,user_id,version,content,created_at) VALUES ({encoded_uuid(engine,card['id'])},"
                   f"{encoded_uuid(engine,owner)},0,'{card['content']}',CURRENT_TIMESTAMP);", "tweet")

    route = "/owners/" + owner + "/shelves"
    expect(gateway.call("GET", route), 401)
    if expect(gateway.call("GET", route, actor), 200) != []:
        raise ValueError("the isolated Collections owner already has shelves")
    expect(gateway.call("POST", route, "peer", {"title": "Wrong owner"}), 403)
    shelf = expect(gateway.call("POST", route, actor, {"title": "Gateway shelf"}), 201)["id"]
    path = route + "/" + shelf
    row = expect(gateway.call("POST", path + "/cards", actor, {"tweetIds": tweets[:1]}), 200)
    start = Barrier(2)
    def rename(title):
        start.wait(timeout=15)
        return gateway.call("PUT", path, actor, {"title": title, "revision": row["revision"]})
    with ThreadPoolExecutor(max_workers=2) as pool:
        edits = list(pool.map(rename, ("One", "Two")))
    if sorted(status for status, _ in edits) != [200, 409]:
        raise ValueError("two gateway edits yielded " + str([status for status, _ in edits]))
    winner, = [body for status, body in edits if status == 200]
    sid = encoded_uuid(engine, shelf)
    server.sql(f"ALTER TABLE shelf_entry ADD CONSTRAINT tb_gateway_rollback CHECK (shelf_id <> {sid} OR slot <> 2);", "tweet")
    expect(gateway.call("POST", path + "/cards", actor, {"tweetIds": tweets[1:]}), 500)
    if expect(gateway.call("GET", "/shelves/" + shelf, actor), 200) != winner:
        raise ValueError("read after failed batch disagrees with committed response")
    if winner["title"] not in ("One", "Two") or winner["revision"] != 2:
        raise ValueError("incorrect conditional edit result")
    checks = [f"SELECT COUNT(*) FROM reading_shelf WHERE id={sid} AND revision=2 AND title='{winner['title']}';",
              f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={sid};",
              f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={sid} AND tweet_id={encoded_uuid(engine,tweets[0])};"]
    if [int(server.sql(sql, "tweet")) for sql in checks] != [1, 1, 1]:
        raise ValueError("independent SQL disagrees with the protected gateway journey")
    drop = "DROP CHECK" if engine == "mysql" else "DROP CONSTRAINT"
    server.sql("ALTER TABLE shelf_entry " + drop + " tb_gateway_rollback;", "tweet")
    final = expect(gateway.call("POST", path + "/cards", actor, {"tweetIds": tweets[1:]}), 200)
    count = int(server.sql(f"SELECT COUNT(*) FROM shelf_entry WHERE shelf_id={sid};", "tweet"))
    if final["revision"] != 3 or count != 3:
        raise ValueError("the healthy batch did not commit two cards")
    receipt["http"] = {"anonymous": 401, "wrong_owner": 403, "create": 201, "append": 200,
                       "concurrent_edits": sorted(s for s, _ in edits), "forced_rollback": 500,
                       "post_commit_read": 200, "positive_control": 200}
    receipt["independent"] = {"concurrent_winner": winner["title"], "revision_after_failure": 2,
                              "cards_after_failure": 1, "final_revision": 3, "final_cards": count}
    receipt["bookmark_graph"] = verify_bookmark_graph(engine, gateway, server, owner, final, cards, actor)
    if expect(gateway.call("GET", route + "?limit=1&offset=0", actor), 200) != [final]:
        raise ValueError("the root page disagrees with the committed shelf")
    return receipt


def qualify_engine(engine, gateway, case, bundle, previous, portable=None):
    case.mkdir()
    server = Server(engine)
    receipt = {"engine": engine, "image": IMAGES[engine], "provider_receipt_sha256": file_sha(previous)}
    f = next((p for p in (bundle / "app").glob("*.jar")), None)
    if f is None:
        raise ValueError("missing packaged Quarkus application")
    try:
        reference = json.loads(previous.read_text())
        package = {str(p.relative_to(bundle)): file_sha(p) for p in sorted(bundle.rglob("*.jar"))}
        if reference.get("error") or reference.get("engine") != engine or package != reference.get("package_sha256"):
            raise ValueError("native bundle differs from the qualified engine package")
        receipt["application_jar"] = {str(f.relative_to(bundle)): file_sha(f)}
        with ExitStack() as stack:
            stack.callback(server.close)
            server.start()
            server.provision("tweet")
            docker("network", "connect", "--alias", "database", gateway.network, server.container)
            for sql in migrations(engine, "tweet").values():
                server.sql(sql, "tweet")
            receipt["server"] = server.sql(VERSION[engine])
            credentials = {**os.environ, "DB_PASSWORD": server.password,
                           "QUARKUS_HTTP_SSL_CERTIFICATE_KEY_STORE_PASSWORD": gateway.password,
                           "QUARKUS_HTTP_SSL_CERTIFICATE_TRUST_STORE_PASSWORD": gateway.password}
            content = mount(bundle, "/bundle")
            start = ["java", "-Xmx420m", "-jar", "/bundle/quarkus-run.jar"]
            if portable:
                tree = portable / "engines" / engine
                recorded = json.loads((portable / "manifest.json").read_text())["engines"][engine]
                hashes = {str(p.relative_to(tree)): file_sha(p) for p in tree.rglob("*") if p.is_file()}
                if hashes != recorded["files"] or {p: h for p, h in hashes.items() if p.endswith(".jar")} != package:
                    raise ValueError("portable package differs from the engine qualification")
                content = mount(portable, "/portable")
                start = ["/portable/start"]
            cid = launch(stack, gateway.network, "tweet-service", JDK,
                         ["--memory", "768m", *content, *mount(gateway.tls, "/tls"),
                          "-e", "TWEEBYTE_DATABASE_ENGINE=" + engine, "-e", "JAVA_TOOL_OPTIONS=-Xmx420m",
                          "-e", "COLLECTION_DB_URL=" + URLS[engine], "-e", "DB_USER=" + USERS[engine], "-e", "DB_PASSWORD",
                          "-e", "QUARKUS_HTTP_INSECURE_REQUESTS=disabled", "-e", "QUARKUS_HTTP_SSL_PORT=9443",
                          "-e", "QUARKUS_HTTP_SSL_CLIENT_AUTH=required",
                          "-e", "QUARKUS_HTTP_SSL_CERTIFICATE_KEY_STORE_FILE=/tls/tweet-service.p12",
                          "-e", "QUARKUS_HTTP_SSL_CERTIFICATE_KEY_STORE_PASSWORD",
                          "-e", "QUARKUS_HTTP_SSL_CERTIFICATE_TRUST_STORE_FILE=/tls/truststore.p12",
                          "-e", "QUARKUS_HTTP_SSL_CERTIFICATE_TRUST_STORE_PASSWORD"],
                         start, env=credentials)
            stack.callback(store_log, cid, case / "application.log")
            route = "/owners/" + gateway.ids["owner"] + "/shelves"
            ready(lambda: gateway.call("GET", route, "owner"), cid, "gateway route to " + engine)
            receipt.update(check_collections(engine, gateway, server))
    except Exception as error:
        receipt["error"] = str(error)
        raise
    finally:
        (case / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--gateway", type=Path, required=True, help="packaged native gateway JAR")
    cli.add_argument("--qualification", action="append", type=Path, required=True, help="directory of a qualified engine bundle and receipt")
    cli.add_argument("--archive", type=Path, help="exercise the same locally assembled five-engine archive in every case")
    cli.add_argument("--out", required=True, type=Path)
    a = cli.parse_args()
    a.out.mkdir(parents=True, exist_ok=False)
    proof = {"gateway_sha256": file_sha(a.gateway), "images": {"keycloak": KEYCLOAK, "redis": REDIS, "vault": VAULT, "jdk": JDK},
             "cases": {}}
    try:
        with tempfile.TemporaryDirectory(dir=a.out) as temp, ExitStack() as stack:
            portable = None
            if a.archive:
                portable = Path(temp) / "portable"
                portable.mkdir()
                proof["archive_sha256"] = file_sha(a.archive)
                with tarfile.open(a.archive, mode="r:gz") as archive:
                    archive.extractall(portable, filter="data")
            gateway = Gateway(stack, Path(temp), a.gateway, a.out)
            for directory in a.qualification:
                previous = directory / "receipt.json"
                engine = json.loads(previous.read_text())["engine"]
                if engine not in ENGINES or engine in proof["cases"]:
                    raise ValueError("unexpected or duplicate engine")
                try:
                    qualify_engine(engine, gateway, a.out / engine, directory / "bundle", previous, portable)
                    proof["cases"][engine] = "passed"
                except Exception as ex:
                    proof["cases"][engine] = str(ex)
        if any(value != "passed" for value in proof["cases"].values()):
            raise ValueError("gateway acceptance failed on " + ", ".join(k for k,v in proof["cases"].items() if v != "passed"))
    except Exception as err:
        proof["error"] = str(err)
        raise
    finally:
        (a.out / "receipt.json").write_text(json.dumps(proof, indent=2) + "\n")
