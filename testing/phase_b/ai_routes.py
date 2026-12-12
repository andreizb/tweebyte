"""Verify the synthetic AI response and each service's physical database access for one gateway request at a time."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from urllib.request import Request, urlopen

from catalog import ROLES
from check_users import JDK
from register import SQL_DISPATCH, file_sha
from schema import encoded_uuid


MODEL_SETTINGS = {"app.ai.backend": "mock", "app.ai.mock.tokens-per-response": 4,
                  "app.ai.mock.ttft-mean-ms": 1, "app.ai.mock.itl-mean-ms": 1, "app.ai.tool-call-after-tokens": 2}
ROUTES = {"W0-sse": "mock-stream?tokens=4&itlMs=1", "W1-sse": "summarize", "W1-buffered": "buffered",
          "W2-sse": "summarize-with-tool"}
WORDS = ["Here's", "a", "quick", "recap"]


def response_tokens(case, content_type, body):
    if case == "W1-buffered":
        if content_type != "application/json":
            raise ValueError(f"{case} returned {content_type}")
        return json.loads(body)["response"].split()
    if content_type != "text/event-stream":
        raise ValueError(f"{case} returned {content_type}")
    # Each complete event must contain one text chunk. Do not count comments or incomplete frames as model output.
    frames = body.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n").split("\n\n")
    if frames[-1].strip():
        raise ValueError(f"{case} returned an incomplete SSE frame")
    chunks = []
    for frame in frames[:-1]:
        fields = [line[5:].strip() for line in frame.splitlines() if line.startswith("data:")]
        if fields:
            if len(fields) != 1 or not fields[0]:
                raise ValueError(f"{case} returned an invalid token event")
            chunks.append(fields[0])
    return chunks


def statement_counts(events, driver, allow_read, sql_client=None):
    statements = [e for e in events if e["layer"] == "driver"]
    connections = sum(e["layer"] == "workload-connection" for e in events)
    if not allow_read and (statements or connections):
        raise ValueError("the AI request unexpectedly touched a relational connection")
    driver_events = 0
    dispatch_events = 0
    for event in statements:
        jar = event["jar"].rstrip("/!").rsplit("/", 1)[-1]
        if jar == driver:
            driver_events += 1
        elif sql_client and jar == sql_client and (event["owner"], event["method"]) == (SQL_DISPATCH[1], "execute"):
            dispatch_events += 1
        else:
            raise ValueError("an AI request used a different physical driver or an unregistered SQL dispatch method")
    stores = [e for e in events if e["layer"] in ("store", "repository")]
    return {"driver_events": driver_events, "statement_creations": connections,
            **({"shared_client_events": dispatch_events} if sql_client else {}),
            "repository_or_store_methods": sorted({e["owner"] + "." + e["method"] for e in stores})}


def verify_case(case, tokens, username, processes):
    tool = case == "W2-sse"
    wanted = [*WORDS[:2], "[tool:" + username + "]", *WORDS[2:]] if tool else WORDS
    if tokens != wanted:
        raise ValueError(f"{case} returned {tokens!r}, expected {wanted!r}")
    serving = []
    for process in processes.values():
        counts = [process["driver_events"], process["statement_creations"], process.get("shared_client_events", 0)]
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError(f"{case} contains an invalid driver event count")
        if any(counts):
            if not tool or process["role"] != "user":
                raise ValueError(f"{case} unexpectedly touched the {process['role']} database")
            serving.append(process)
    if tool and (len(serving) != 1 or not serving[0]["driver_events"] or not serving[0]["repository_or_store_methods"]):
        raise ValueError("the midstream tool must reach one user process's repository and registered database driver")


def check(nodes, edge, server, proof, dest):
    from check_gateway_social import diagnostic, recorded_calls

    owner = edge.ids["owner"]
    key = encoded_uuid(server.engine, owner)
    name = server.sql(f"SELECT user_name FROM users WHERE id={key};", "user").strip()
    if name != "reader1":
        raise ValueError("the synthetic AI tool owner differs from the seeded user")
    if any(proof["caller_observations"][role]["driver_calls"] < 1 for role in ROLES):
        raise ValueError("the three physical driver probes require a positive gateway control")
    base = edge.edge + "/tweet-service/tweets/ai/users/" + owner + "/conversations/" + proof["fixture_id"] + "/"
    results = {}
    for case, route in ROUTES.items():
        data = None if case == "W0-sse" else json.dumps({"prompt": "Summarize this synthetic account."}).encode()
        accept = "application/json" if case == "W1-buffered" else "text/event-stream"
        request = Request(base + route, data=data, headers={"Authorization": "Bearer " + edge.tokens["owner"],
                          "Content-Type": "application/json", "Accept": accept})
        recording = "ai-" + case
        filename = recording + ".jfr"
        for role in ROLES:
            for cid, _ in nodes[role]:
                diagnostic(cid, "jcmd", "1", "JFR.start", "name=" + recording, "settings=profile")
        with urlopen(request, context=edge.trust, timeout=30) as reply:
            status, content_type, body = reply.status, reply.headers.get_content_type(), reply.read()
        (dest / (recording + ".body")).write_bytes(body)
        processes = {}
        tool = case == "W2-sse"
        for role in ROLES:
            for cid, folder in nodes[role]:
                events = recorded_calls(cid, recording, filename)
                loaded = proof["loaded"][role]
                driver = Path(loaded["driver"]["path"]).name
                sql_client = Path(loaded["sql_client"]["path"]).name if "sql_client" in loaded else None
                trace = statement_counts(events, driver, tool and role == "user", sql_client)
                processes[folder.name] = {**trace, "role": role, "driver": driver, "jfr_sha256": file_sha(folder / filename)}
        tokens = response_tokens(case, content_type, body)
        if status != 200:
            raise ValueError(f"{case} returned HTTP {status}")
        verify_case(case, tokens, name, processes)
        results[case] = {"route": route, "status": status, "content_type": content_type, "tokens": tokens,
                         "body_sha256": sha256(body).hexdigest(), "processes": processes}
    return {"model_settings": MODEL_SETTINGS, "tool_user_from_sql": name, "cases": results}


def evidence(record, receipt, case, replay=False):
    checks = record.get("ai_database")
    if checks is None:
        return "case absent", ""
    if (checks["model_settings"] != MODEL_SETTINGS or checks["cases"].keys() != ROUTES.keys()
            or checks["tool_user_from_sql"] != "reader1" or record["jdk_image"] != JDK):
        raise ValueError(f"{receipt}: the synthetic AI model, fixture or route selection differs")
    detail = checks["cases"][case]
    root = Path(receipt).parent
    body = (root / ("ai-" + case + ".body")).read_bytes()
    tokens = response_tokens(case, detail["content_type"], body)
    if (sha256(body).hexdigest() != detail["body_sha256"] or tokens != detail["tokens"]
            or detail["route"] != ROUTES[case] or detail["status"] != 200):
        raise ValueError(f"{receipt}: the original AI response differs for {case}")
    count = record.get("app_topology", {}).get("instances_per_role")
    roles = {f"{r}-{i}": r for r in ROLES for i in range(1, count + 1)} if count else {r: r for r in ROLES}
    processes = detail["processes"]
    if processes.keys() != roles.keys():
        raise ValueError(f"{receipt}: AI recordings must cover every data process")
    for name, role in roles.items():
        original = processes[name]
        loaded = record["loaded"][role]
        driver = Path(loaded["driver"]["path"]).name
        sql_client = Path(loaded["sql_client"]["path"]).name if "sql_client" in loaded else None
        trace = root / name / ("ai-" + case + ".jfr")
        if (driver != original["driver"] or role != original["role"] or file_sha(trace) != original["jfr_sha256"]
                or record["caller_observations"][role]["driver_calls"] < 1):
            raise ValueError(f"{trace}: the qualified process, positive driver control or original recording differs")
        if replay:
            data = subprocess.check_output(["docker", "run", "--rm", "--network", "none", "--read-only",
                "--mount", f"type=bind,src={trace.resolve()},dst=/input.jfr,readonly", "--entrypoint", "jfr",
                JDK, "print", "--json", "--stack-depth", "1", "--events", "ro.tweebyte.PhaseBCall", "/input.jfr"])
            events = [entry["values"] for entry in json.loads(data)["recording"]["events"]]
            observed = statement_counts(events, driver, case == "W2-sse" and role == "user", sql_client)
            if any(value != original.get(key) for key, value in observed.items()):
                raise ValueError(f"{trace}: the original JFR events differ from the AI receipt")
    verify_case(case, tokens, checks["tool_user_from_sql"], processes)
    return "passed", "physical user read during the tool event" if case == "W2-sse" else "no observed service database access"
