"""Compare isolation read from the database driver's workload connection with the selected service setting."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from admission import effective_isolation
from catalog import BLOCKING, ROLES
from check_users import JDK
from plan import isolation
from register import file_sha


def driver_level(engine, recorded, jdbc, options):
    value = re.fullmatch(r"IsolationLevel\{sql='([A-Za-z _-]+)'\}", recorded)
    return effective_isolation(engine, {**options, "raw_isolation": value[1] if value else recorded,
                                        "isolation_source": "jdbc" if jdbc else "r2dbc"})


def database_options(server, role, requested):
    if server.engine != "sqlserver":
        return {}
    if requested == "READ COMMITTED RCSI":
        server.sql(f"ALTER DATABASE [tb_{role}] SET READ_COMMITTED_SNAPSHOT ON;")
    elif requested == "SNAPSHOT":
        server.sql(f"ALTER DATABASE [tb_{role}] SET ALLOW_SNAPSHOT_ISOLATION ON;")
    row = server.sql("SELECT CONVERT(int,is_read_committed_snapshot_on),snapshot_isolation_state "
                     "FROM sys.databases WHERE database_id=DB_ID();", role)
    rcsi, snapshot = map(int, row.split())
    return {"is_read_committed_snapshot_on": bool(rcsi), "snapshot_isolation_state": snapshot}


def observed(events, driver_file, host, engine, expected, options):
    jdbc = host in BLOCKING
    layer = "driver" if jdbc else "workload-connection"
    driver = re.compile(r"/" + re.escape(driver_file) + r"(?:!/?|/)?$")
    entries = [e for e in events if e["layer"] == layer and driver.search(e["jar"]) and e["isolation"]]
    if not entries:
        raise ValueError(f"{host} did not expose isolation on a workload connection from {driver_file}")
    raw = sorted({e["isolation"] for e in entries})
    levels = {driver_level(engine, level, jdbc, options) for level in raw}
    if levels != {expected}:
        raise ValueError(f"expected {expected} on workload connections, observed {sorted(levels)} from {driver_file}")
    return {"source": "JDBC statement connection" if jdbc else "R2DBC connection creating the statement",
            "driver": driver_file, "raw": raw, "effective": expected, "observations": len(entries), **options}


def retained(receipt_path, expected):
    """Recheck recorded physical connection events without starting an application or database."""
    receipt = json.loads(receipt_path.read_bytes())
    engine, host = receipt["engine"], receipt["host"]
    topology = receipt["app_topology"]
    size = topology["instances_per_role"]
    if "error" in receipt or receipt["jdk_image"] != JDK or size not in (1, 2):
        raise ValueError("the functional receipt failed or used a different JDK or topology")
    level = isolation(engine, expected)["expected_effective"]
    setting = receipt.get("isolation", {})
    if setting and (setting["requested"] != expected or setting["expected_effective"] != level):
        raise ValueError("the retained run requested different isolation")
    proof = {"receipt_sha256": file_sha(receipt_path), "source_commit": receipt["source_commit"], "engine": engine,
             "host": host, "jdk_image": JDK, "expected": expected, "requested_in_receipt": setting.get("requested"),
             "effective": level, "workload_connections": {}}
    for role in ROLES:
        for i in range(1, size + 1):
            name = f"{role}-{i}"
            process = topology["processes"][name]
            recording = receipt_path.parent / name / "entries.jfr"
            if process["loaded"] != receipt["loaded"][role] or file_sha(recording) != process["jfr_sha256"]:
                raise ValueError(name + " recording or loaded driver differs from the original receipt")
            options = {}
            if engine == "sqlserver":
                previous = setting.get("workload_connections", {}).get(name, {})
                for key in ("is_read_committed_snapshot_on", "snapshot_isolation_state"):
                    if key not in previous:
                        raise ValueError(name + " lacks the contemporaneous SQL Server database options")
                    options[key] = previous[key]
            command = ["docker", "run", "--rm", "--network", "none", "--read-only", "--cpus", "1",
                       "--mount", f"type=bind,src={recording.resolve()},dst=/input.jfr,readonly",
                       "--entrypoint", "jfr", JDK, "print", "--json", "--events", "ro.tweebyte.PhaseBCall", "/input.jfr"]
            values = [e["values"] for e in json.loads(subprocess.check_output(command))["recording"]["events"]]
            driver = process["loaded"]["driver"]
            row = observed(values, Path(driver["path"]).name, host, engine, level, options)
            proof["workload_connections"][name] = {**row, "jfr_sha256": process["jfr_sha256"], "driver_sha256": driver["jar_sha256"]}
    return proof


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=retained.__doc__)
    cli.add_argument("--receipt", type=Path, required=True)
    cli.add_argument("--expected", required=True, help="check the expected level against the original driver events")
    args = cli.parse_args()
    print(json.dumps(retained(args.receipt, args.expected), indent=2))
