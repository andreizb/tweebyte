"""Functional witnesses for application instances that share a primary, a cache and a per-role budget."""
from base64 import b64encode
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import ssl
import subprocess
import tempfile
from threading import Barrier
from urllib.request import Request, urlopen
from uuid import UUID

from check_gateway_collections import docker, expect, host_port, http
from render import PORT
from schema import encoded_uuid


def probe_identity(tls, password):
    context = ssl.create_default_context(cafile=str(tls / "ca.crt"))
    with tempfile.NamedTemporaryFile(dir=tls) as pem:
        subprocess.run(["openssl", "pkcs12", "-in", str(tls / "gateway-service.p12"), "-clcerts", "-nodes",
                        "-passin", "env:TB_PROBE_P12"], check=True, stdout=pem, env={**os.environ, "TB_PROBE_P12": password})
        pem.flush()
        context.load_cert_chain(pem.name)
    return context


def process_url(cid, role):
    return "https://" + host_port(cid, PORT[role])


def successful_requests(directory, cid):
    files = sorted(directory.glob("requests*.log"))
    if files:
        lines = (line for path in files for line in path.read_text().splitlines())
        pattern = r"^(\w+) (\S+) (\d{3})$"
    else:
        lines = docker("logs", cid).splitlines()
        pattern = r'"(\w+) (\S+) HTTP/[^"]+" (\d{3})\b'
    for line in lines:
        if not files and line.startswith("{"):
            record = json.loads(line)
            if record.get("logger_name") != "reactor.netty.http.server.AccessLog":
                continue
            line = record.get("message", "")
        match = re.search(pattern, line)
        if match and 200 <= int(match[3]) < 300:
            yield match[1], match[2], int(match[3])


def access_counts(role, directory, cid):
    result = Counter()
    for method, uri, _ in successful_requests(directory, cid):
        path = uri.split("?", 1)[0].strip("/").split("/")
        if role == "gateway":
            if len(path) < 2 or path[0] not in ("user-service", "tweet-service", "interaction-service"):
                continue
            path = path[1:]
        if path[0] in ("users", "tweets", "follows", "media", "likes", "retweets", "replies", "recommendations", "collections"):
            result[method + " /" + path[0]] += 1
    return result


def checked_media_resets(nodes, scenarios):
    counts = {}
    for cid, directory in nodes:
        resets = []
        for method, uri, status in successful_requests(directory, cid):
            marker = re.fullmatch(r"/media/cache\?fixture_reset=(\d+)", uri)
            if method == "DELETE" and status == 204 and marker:
                resets.append(int(marker[1]))
        if sorted(resets) != list(range(1, scenarios + 1)):
            raise ValueError(f"{directory.name} did not acknowledge each of the {scenarios} media cache resets exactly once")
        counts[directory.name] = len(resets)
    return counts


def route_counts(nodes):
    return {role: [access_counts(role, directory, cid) for cid, directory in members] for role, members in nodes.items()}


def routed_changes(before, after):
    result = {}
    for role, members in before.items():
        result[role] = []
        for index, (first, last) in enumerate(zip(members, after[role], strict=True), 1):
            if any(last[k] < count for k, count in first.items()):
                raise ValueError(f"{role} instance {index} lost its HTTP access history")
            delta = last - first
            if not delta:
                raise ValueError(f"no successful website business request reached {role} instance {index}")
            result[role].append({"instance": index, "requests": sum(delta.values()), "by_route": dict(sorted(delta.items()))})
    return result


def pool_limit(url, trust, password, expected_pools=None):
    token = b64encode(("actuator:" + password).encode()).decode()
    request = Request(url + "/actuator/prometheus", headers={"Authorization": "Basic " + token})
    with urlopen(request, timeout=10, context=trust) as response:
        metrics = response.read().decode()
    if expected_pools is not None:
        samples = re.findall(r"^hikaricp_connections_max\{([^}]*)\}\s+([0-9.eE+-]+)(?:\s+\d+)?$", metrics, re.MULTILINE)
        observed = {}
        for labels, value in samples:
            name = re.search(r'(?:^|,)pool="([^"]+)"', labels)
            if not name or name[1] in observed:
                raise ValueError("missing or duplicate Hikari pool identity in the service metrics")
            observed[name[1]] = float(value)
        if observed != expected_pools:
            raise ValueError(f"expected Hikari pool budgets {expected_pools}, observed {observed}")
        return sum(observed.values())
    values = re.findall(r"^hikaricp_connections_max(?:\{[^}]*\})?\s+([0-9.eE+-]+)(?:\s+\d+)?$", metrics, re.MULTILINE)
    if len(values) != 1:
        raise ValueError(f"expected one Hikari maximum from the authenticated Prometheus endpoint, observed {values}")
    return float(values[0])


def process_budget(role, cid, budget, db_pool_max=None):
    data = json.loads(docker("inspect", "-f", "{{json .HostConfig}}", cid))
    flags = docker("exec", "-e", "JAVA_TOOL_OPTIONS=", cid, "jcmd", "1", "VM.flags")
    heap = re.search(r"-XX:MaxHeapSize=(\d+)\b", flags)
    env = json.loads(docker("inspect", "-f", "{{json .Config.Env}}", cid))
    settings = json.loads(next(v.split("=", 1)[1] for v in env if v.startswith("SPRING_APPLICATION_JSON=")))
    worker_keys = ("app.concurrency.io.pool-size", "app.concurrency.http-client.pool-size", "app.concurrency.stream.pool-size",
                   "server.tomcat.threads.max")
    observed = {"millicpu": data["NanoCpus"] / 1_000_000, "memory_bytes": data["Memory"],
                "heap_bytes": int(heap[1]) if heap else None,
                "configured_worker_limits": {k: settings.get(k) for k in worker_keys}}
    if (observed["millicpu"] != budget["millicpu"] or data["Memory"] != budget["memory_mib"] * 2**20
            or observed["heap_bytes"] != budget["heap_mib"] * 2**20
            or set(observed["configured_worker_limits"].values()) != {budget["workers"]}):
        raise ValueError(role + " process resources differ from the per-instance budget")
    if role != "gateway":
        limit = settings.get("spring.datasource.hikari.maximum-pool-size", settings.get("spring.r2dbc.pool.max-size"))
        if limit != budget["connections"] or db_pool_max is not None and db_pool_max != limit:
            raise ValueError(role + " connection pool differs from its fixed allocation")
        observed["configured_connection_limit"] = limit
        if db_pool_max is not None:
            observed["hikari_reported_maximum"] = int(db_pool_max)
    return observed


def following_cache(edge, server, read):
    owner, peer = edge.ids["owner"], edge.ids["peer"]
    key = "following_cache::" + owner
    def redis(*args):
        return docker("exec", edge.redis, "redis-cli", "--raw", "--tls", "--cacert", "/data/ca.crt",
                      "--sni", "redis", "-h", "redis", "-p", "6380", *args)
    predicate = f"follower_id={encoded_uuid(server.engine, owner)} AND followed_id={encoded_uuid(server.engine, peer)}"
    redis("DEL", key)
    cold = expect(read(0), 200)
    if [(e.get("followed_id"), e.get("user_name")) for e in cold] != [(peer, "reader2")]:
        raise ValueError("cold following list differs from the accepted fixture edge")
    if int(redis("PTTL", key)) <= 0 or json.loads(redis("GET", key)) != cold:
        raise ValueError("Redis did not retain the following list with an expiry")
    server.sql(f"UPDATE follows SET status='PENDING' WHERE {predicate};", "interaction")
    try:
        if int(server.sql(f"SELECT COUNT(*) FROM follows WHERE {predicate} AND status='PENDING';", "interaction")) != 1:
            raise ValueError("cache witness could not see the out-of-band SQL change")
        if expect(read(1), 200) != cold:
            raise ValueError("the warm following list did not read Redis")
        redis("DEL", key)
        if expect(read(1), 200) != [] or expect(read(0), 200) != []:
            raise ValueError("a following-list read after eviction did not observe the database change")
    finally:
        server.sql(f"UPDATE follows SET status='ACCEPTED' WHERE {predicate};", "interaction")
        redis("DEL", key)
    if expect(read(0), 200) != cold or expect(read(1), 200) != cold:
        raise ValueError("the following list failed to refill from the restored database")
    return {"edge": peer, "expiry_present": True, "warm_read": "Redis", "after_eviction": "empty", "after_refill": 1}


def cross_instance_checks(edge, server, urls, trust):
    owner = edge.ids["owner"]
    token = edge.tokens["owner"]
    path = "/follows/" + owner + "/following"
    cache = following_cache(edge, server, lambda n: http(urls["interaction"][n] + path, token=token, context=trust))
    public = edge.edge + "/tweet-service/tweets/"
    created = expect(http(public + owner, "POST", token, {"content": "Instance conflict fixture"}, edge.trust), 200)
    tweet = str(UUID(created["id"]))
    key = encoded_uuid(server.engine, tweet)
    data = [{"content": "Instance edit " + str(i), "revision": 0} for i in (1, 2)]
    gate = Barrier(2)
    def edit(i):
        gate.wait(timeout=15)
        return http(urls["tweet"][i] + "/tweets/" + owner + "/" + tweet, "PUT", token, data[i], trust)[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(edit, (0, 1)))
    if sorted(statuses) != [200, 409]:
        raise ValueError(f"two instances editing revision zero returned {statuses}")
    accepted = data[statuses.index(200)]["content"]
    # The only candidate values are the two fixed strings immediately above.
    if server.sql(f"SELECT version, content FROM tweets WHERE id={key};", "tweet").replace("|", " ").split() != ["1", *accepted.split()]:
        raise ValueError("the independently committed revision or content differs from the successful writer")
    for url, context in [(site + "/tweets/" + tweet, trust) for site in urls["tweet"]] + [(public + tweet, edge.trust)]:
        value = expect(http(url, token=token, context=context), 200)
        if (value.get("revision"), value.get("content")) != (1, accepted):
            raise ValueError("a post-commit read returned a different revision or content")
    expect(http(public + owner + "/" + tweet, "DELETE", token, context=edge.trust), 204)
    if server.sql(f"SELECT COUNT(*) FROM tweets WHERE id={key};", "tweet") != "0":
        raise ValueError("the cross-instance fixture survived deletion")
    return {"following_cache": cache, "edit_status_by_instance": statuses, "accepted_revision": 1,
            "post_commit_reads": ["tweet-1", "tweet-2", "website"], "committed_content": accepted}
