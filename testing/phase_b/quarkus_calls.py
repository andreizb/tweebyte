"""Reconcile actual REST and Hibernate Mutiny method entry threads from a JDK 25 flight recording."""
import json
import subprocess

from check_users import JDK
from register import file_sha


RESOURCE = "ro.tweebyte.collections.CollectionsApi"
ROUTES = {"one", "page", "catalog", "tree", "create", "rename", "append"}
SESSION = {"3.40.2": "org.hibernate.reactive.mutiny.impl.MutinySessionImpl",
           "4.0.1": "org.hibernate.reactive.mutiny.internal.MutinySessionImpl",
           "4.0.2": "org.hibernate.reactive.mutiny.internal.MutinySessionImpl"}
OPERATIONS = {"find", "fetch", "getReference", "createSelectionQuery", "createMutationQuery",
              "persist", "persistAll", "flush", "refresh"}


def method_filter(platform):
    return ";".join(f"{owner}::{method}" for owner, names in ((RESOURCE, ROUTES), (SESSION[platform], OPERATIONS))
                    for method in sorted(names))


def observed(events, platform):
    owners = {RESOURCE: ROUTES, SESSION[platform]: OPERATIONS}
    calls = {owner: {method: {} for method in sorted(names)} for owner, names in owners.items()}
    for event in events:
        if event["type"] != "jdk.MethodTrace":
            continue
        values = event["values"]
        method = values["method"]
        owner, name = method["type"]["name"].replace("/", "."), method["name"]
        if name not in owners.get(owner, ()):
            continue
        thread = values["eventThread"]
        label = thread["javaName"]
        if not label or type(thread.get("virtual")) is not bool:
            raise ValueError(f"{owner}.{name} has no recorded Java caller identity")
        counters = calls[owner][name]
        identity = ("virtual " if thread["virtual"] else "platform ") + label
        counters[identity] = counters.get(identity, 0) + 1
    missing = [f"{owner}::{name}" for owner, methods in calls.items() for name, threads in methods.items() if not threads]
    if missing:
        raise ValueError("the recording lacks method entries for " + ", ".join(sorted(missing)))
    return calls


def replay(path, platform):
    cmd = ["docker", "run", "--rm", "--network", "none", "--read-only",
           "--mount", f"type=bind,src={path.resolve()},dst=/input.jfr,readonly",
           JDK, "jfr", "print", "--json", "--stack-depth", "1", "--events", "jdk.MethodTrace", "/input.jfr"]
    events = json.loads(subprocess.check_output(cmd))["recording"]["events"]
    return {"recording_sha256": file_sha(path), "calls": observed(events, platform)}
