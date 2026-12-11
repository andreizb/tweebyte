"""Verify physical JDBC method entries in the saved EntityManager and Hibernate Session recordings."""
import argparse
import json
from pathlib import Path
import subprocess

from catalog import DIRECT_ORM, ROLES, ROOT
from check_users import JDK
from register import file_sha

READER = ROOT / "testing/phase_b/jdbc_trace/ReadJdbcCalls.java"


def read_stacks(root, caller, files):
    command = ["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--cpus", "1",
               "--memory", "512m", "--mount", f"type=bind,src={root.resolve()},dst=/proof,readonly",
               "--mount", f"type=bind,src={READER},dst=/ReadJdbcCalls.java,readonly", "-w", "/proof",
               JDK, "java", "-Xmx192m", "/ReadJdbcCalls.java"]
    for relative, item in files.items():
        command.extend((item["driver"], caller, item["scope"], str(bool(item.get("routing_pool"))).lower(), relative))
    return subprocess.run(command, capture_output=True, text=True)


def audit(directory, receipt):
    if receipt["host"] not in DIRECT_ORM or receipt["jdk_image"] != JDK:
        raise ValueError("the JDBC stack check requires the pinned direct ORM application")
    root = directory.resolve()
    caller = receipt["caller_requested"]
    topology = receipt.get("app_topology", {})
    per_role = topology.get("instances_per_role")
    routing_xml = ROOT / "deployment/phase-b/postgresql-read-routing.xml"
    routed = (receipt["engine"] == "postgresql" and topology.get("postgresql_replication_ack") == "remote_apply"
              and topology.get("db_topology") == "primary-standby"
              and receipt.get("qualification_sha256", {}).get(routing_xml.name) == file_sha(routing_xml))
    files = {}
    expected = {}

    def add(role, scope, filename, count, retained):
        relative = filename.as_posix()
        digest = file_sha(root / relative)
        if retained is not None and digest != retained:
            raise ValueError("recording differs from the original gateway receipt: " + relative)
        files[relative] = {"role": role, "scope": scope, "jfr_sha256": digest, "routing_pool": routed,
                           "driver": Path(receipt["loaded"][role]["driver"]["path"]).name}
        if count is not None:
            expected[relative] = count

    for role in ROLES:
        nodes = [role] if not per_role else [f"{role}-{i + 1}" for i in range(per_role)]
        for node in nodes:
            process = topology.get("processes", {}).get(node, {})
            aggregate = receipt["caller_observations"][role]
            count = process["driver_events"] if per_role else aggregate["driver_calls"]
            digest = process.get("jfr_sha256") if per_role else aggregate.get("jfr_sha256")
            add(role, "social", Path(node) / "entries.jfr", count, digest)
        if role == "tweet" and "collections" in receipt:
            trace = receipt["collections"]["orm_trace"]
            hashes = trace["jfr_sha256"]
            for node, digest in zip(nodes, hashes if isinstance(hashes, list) else [hashes], strict=True):
                add(role, "shelves", Path(node) / "shelves.jfr", None, digest)
        if role == "interaction" and "scheduled_cleanup" in receipt:
            trace = receipt["scheduled_cleanup"]["orm_trace"]
            add(role, "cleanup", Path(nodes[0]) / "cleanup.jfr", trace["driver_calls"], trace["jfr_sha256"])

    result = read_stacks(root, caller, files)
    if result.returncode:
        raise ValueError("JDBC stack verification failed: " + result.stderr.strip())
    observed = set()
    for line in result.stdout.splitlines():
        relative, app, flyway, startup, pool_setup = line.split("\t")
        if relative not in files or relative in observed:
            raise ValueError("unexpected or repeated recording: " + relative)
        observed.add(relative)
        app, flyway, startup, pool_setup = map(int, (app, flyway, startup, pool_setup))
        if min(app, flyway, startup, pool_setup) < 0 or app < 1 or (pool_setup and not routed):
            raise ValueError("missing application ORM statements: " + relative)
        if relative in expected and app + flyway + startup + pool_setup != expected[relative]:
            raise ValueError("physical statement count differs from the gateway trace: " + relative)
        if file_sha(root / relative) != files[relative]["jfr_sha256"]:
            raise ValueError("recording changed during the stack check: " + relative)
        files[relative].update(application_orm_entries=app, startup_flyway_entries=flyway, startup_orm_entries=startup,
                               pool_connection_setup_entries=pool_setup)
    if observed != files.keys():
        raise ValueError("incomplete set of JDBC recordings")
    if "collections" in receipt:
        calls = sum(r["application_orm_entries"] + r["pool_connection_setup_entries"]
                    for r in files.values() if r["scope"] == "shelves")
        if calls != receipt["collections"]["orm_trace"]["driver_calls"]:
            raise ValueError("bookmark call count differs from the original recording")
    return {"reader_sha256": file_sha(READER), "files": files}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--gateway-receipt", type=Path, required=True)
    args = cli.parse_args()
    record = json.loads(args.gateway_receipt.read_text())
    try:
        result = audit(args.gateway_receipt.parent, record)
    except (OSError, KeyError, ValueError) as error:
        cli.exit(1, str(error) + "\n")
    print(json.dumps({"gateway_receipt_sha256": file_sha(args.gateway_receipt), "source_commit": record["source_commit"],
                      "gateway_error": record.get("error"), **result}, indent=2, sort_keys=True))
