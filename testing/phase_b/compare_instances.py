"""Verify that the one- and two-instance functional receipts used the same target, inputs and total resources."""
import argparse
import json
from pathlib import Path

from catalog import BLOCKING, REACTIVE_HIBERNATE, ROLES
from cucumber import feature_results
from plan import budgets, isolation
from register import file_sha
from workload_isolation import driver_level


def checked_isolation(receipt, size):
    setting = receipt.get("isolation")
    if setting is None:
        return None
    requested = setting["requested"]
    expected = isolation(receipt["engine"], requested)["expected_effective"]
    if setting["expected_effective"] != expected:
        raise ValueError("the configured isolation disagrees with the engine's behavior")
    witnesses = setting["workload_connections"]
    if not witnesses and receipt["host"] in REACTIVE_HIBERNATE:
        return {"requested": requested, "observed": False}
    names = {f"{role}-{i}" for role in ROLES for i in range(1, size + 1)}
    if set(witnesses) != names:
        raise ValueError("isolation lacks a workload connection from each data process")
    jdbc = receipt["host"] in BLOCKING
    source = "JDBC statement connection" if jdbc else "R2DBC connection creating the statement"
    for name, row in witnesses.items():
        role = name.rsplit("-", 1)[0]
        driver = Path(receipt["loaded"][role]["driver"]["path"]).name
        if (row["source"] != source or row["driver"] != driver or row["observations"] < 1
                or not row["raw"] or row["effective"] != expected):
            raise ValueError(name + " lacks the selected physical driver's isolation")
        if any(driver_level(receipt["engine"], value, jdbc, row) != expected for value in row["raw"]):
            raise ValueError(name + " used a different transaction isolation")
    return {"requested": requested, "observed": True, "effective": expected}


def checked_standby(receipt, directory=None):
    topology = receipt["app_topology"]
    s = topology["standby"]
    if s["standby_image"] != receipt["db_image"] or s["primary_container"] == s["standby_container"]:
        raise ValueError("replication requires two separate database containers running the registered image")
    versions = {"registered primary": receipt["db_version"], "standby": s["standby_version"]}
    if "primary_version" in s:
        versions["live primary"] = s["primary_version"]
    if len(set(versions.values())) != 1:
        raise ValueError(f"{receipt['engine']} server versions differ. Recorded values were {versions}")
    if topology["read_routing"] not in ("primary", "eligible") or set(s["data"]) != set(ROLES) or not all(s["data"].values()):
        raise ValueError("the routing policy or service table comparison is missing")
    replay = s["replay"]
    if receipt["engine"] == "postgresql":
        scope = "standby_service_sessions_"
        verified = bool(s["system_identifier"] and replay["remaining_bytes"] == 0 and replay["replication_tls"].startswith("TLS"))
    elif receipt["engine"] in ("mysql", "mariadb"):
        scope = "standby_remote_sessions_"
        control = topology["standby_connection_control"]
        verified = (replay["remaining_bytes_to_fence"] == 0 and replay["verified_tls_hostname"] == "user-service-db"
                    and replay["receiver_running"] and replay["applier_running"] and control["after"] == control["before"] + 1
                    and bool(control.get("cipher")) and control.get("rejected_certificates") == {"hostname": 2026, "issuer": 2026}
                    and s[scope + "before"][control["source_ip"]]["sessions"] == control["after"])
    else:
        raise ValueError("unknown standalone replication witness for " + receipt["engine"])
    if not verified:
        raise ValueError("the standby lacks verified replay")
    if topology.get("postgresql_replication_ack") == "remote_apply":
        from pg_standby import logged_statements, website_statements
        if directory is not None:
            for route in ("primary", "standby"):
                artifact = s["statement_logs"][route]
                path = directory / f"postgresql-{route}-application.log"
                if artifact["file"] != path.name or file_sha(path) != artifact["sha256"]:
                    raise ValueError("missing or changed retained PostgreSQL statements for " + route)
                with path.open() as records:
                    if route == "standby" and topology["read_routing"] == "primary":
                        if any(logged_statements(records)):
                            raise ValueError("passive standby has retained application statements")
                    elif website_statements(records, route, {r: set(v) for r, v in s["data"].items()}, s["application_clients"]) != s["sql_routes"][route]:
                        raise ValueError("retained PostgreSQL statements differ from the routing receipt for " + route)
        control = s["replay_control"]
        if (control["wait_event"] != "SyncRep" or control["paused_lag_bytes"] <= 0 or control["paused_revision"] != 0
                or any(control[k] != 1 for k in ("gateway_after_commit", "primary_after_commit", "standby_after_commit"))
                or control["delete_on_both"] is not True):
            raise ValueError("the website did not demonstrate read-after-write across paused and resumed replay")
        if topology["read_routing"] == "primary" and (s["sql_routes"]["standby"] or s["application_tls"]["standby"]):
            raise ValueError("the synchronous primary-only control carried application traffic on its standby")
    if topology["read_routing"] == "eligible":
        if receipt["engine"] != "postgresql" or topology.get("postgresql_replication_ack") != "remote_apply":
            raise ValueError("missing the synchronous PostgreSQL eligible-read witness")
        for role in ROLES:
            writer, reader = (s["sql_routes"][route][role] for route in ("primary", "standby"))
            names = {f"{role}-{i + 1}" for i in range(topology["instances_per_role"])}
            if (s[scope + "before"]["tb_" + role] != {"active": 0, "sessions": 0} or s[scope + "after"]["tb_" + role]["sessions"] < 1
                    or not writer["writes"] or not writer["write_tables"] or not reader["reads"] or not reader["read_tables"]
                    or reader["writes"] or reader["write_tables"] or set(reader["read_only_begins"]) != names
                    or not all(n > 0 for n in reader["read_only_begins"].values())):
                raise ValueError(role + " lacks application SQL on its expected database roles")
            for route in ("primary", "standby"):
                samples = s["sql_routes"][route][role]["by_instance"]
                tls = s["application_tls"][route]
                if (set(samples) != names or any(n <= 0 for n in samples.values()) or
                        any(not tls[n]["version"].startswith("TLS") or not tls[n]["cipher"] for n in names)):
                    raise ValueError(role + " has incomplete per-instance database routing evidence")
        return
    if (s[scope + "before"] != s[scope + "after"] or not s[scope + "after"] or any(v["active"] for v in s[scope + "after"].values())):
        raise ValueError("the standby lacks verified replay and passive routing")


def checked_cucumber(suite, size, directory):
    features = suite["feature_sha256"]
    counts = suite["scenarios_by_feature"]
    total = sum(counts.values())
    if (not suite["passed"] or suite["exit_code"] != 0 or not total or counts.keys() != features.keys()
            or any(n <= 0 for n in counts.values()) or total != suite["scenarios"] or total != suite["completed"]
            or any(suite[k] != 0 for k in ("errors", "failures", "skipped"))):
        raise ValueError("the reported Cucumber scenarios did not all complete successfully")
    if "media_cache_reset_urls" in suite and suite.get("media_cache_resets") != {f"user-{i}": total for i in range(1, size + 1)}:
        raise ValueError("a user process missed a Cucumber media cache reset")
    report = directory / "cucumber" / "cucumber-report.json"
    if report.is_file() and (file_sha(report) != suite["report_sha256"]
                             or feature_results(json.loads(report.read_bytes()), features) != (counts, True)):
        raise ValueError("the retained Cucumber report differs from the functional receipt")


def compare(single, double):
    results = [json.loads(path.read_text()) for path in (single, double)]
    first, second = results
    identity = ("source_commit", "packages", "tree_sha256", "runtime_images", "runtime_image_register_sha256",
                "fixture_id", "fixture_manifest_sha256", "engine", "db_image", "db_version", "database_memory_mib",
                "host", "caller_requested", "observer_sha256", "qualification_sha256", "jdk", "loaded")
    for key in identity:
        if not first.get(key) or first[key] != second.get(key):
            raise ValueError("the two functional targets differ or lack " + key)
    if first.get("user_service_api") != second.get("user_service_api"):
        raise ValueError("the user-service persistence APIs differ")
    level = checked_isolation(first, 1)
    if level != checked_isolation(second, 2):
        raise ValueError("the targets requested or observed different transaction isolation")
    for key in ("image", "register_sha256", "router_image", "router_version"):
        if not first["frontend"].get(key) or first["frontend"][key] != second["frontend"].get(key):
            raise ValueError("the two websites differ or lack " + key)
    t1, t2 = (p["app_topology"] for p in results)
    if t1.get("postgresql_replication_ack") != t2.get("postgresql_replication_ack"):
        raise ValueError("the application targets use different replication acknowledgments")
    for key in ("budget_per_role", "db_topology", "read_routing"):
        if not t1.get(key) or t1[key] != t2.get(key):
            raise ValueError("the topologies differ or lack " + key)
    if ("process_media" in t1) != ("process_media" in t2):
        raise ValueError("only one target checked process-local media")
    if not first["journeys"] or set(first["journeys"]) != set(second["journeys"]):
        raise ValueError("the functional journeys differ")
    counts = {}
    for size, receipt in enumerate(results, 1):
        t = receipt["app_topology"]
        if ("error" in receipt or any(row["status"] != "passed" for row in receipt["journeys"].values())
                or t["instances_per_role"] != size or t["per_instance"] != budgets(t["budget_per_role"], size)):
            raise ValueError(f"{size}-instance target failed qualification or has the wrong allocation")
        for key in ("collections", "scheduled_cleanup", "browser", "cucumber"):
            if (key in first) != (key in second):
                raise ValueError("the two targets selected different checks for " + key)
        if "cucumber" in receipt:
            suite = receipt["cucumber"]
            checked_cucumber(suite, size, (single if size == 1 else double).parent)
            if any(suite[k] != first["cucumber"][k] for k in ("feature_sha256", "harness_commit", "scenarios_by_feature")):
                raise ValueError("the two targets exercised different Cucumber suites")
        if t["db_topology"] == "primary-standby":
            checked_standby(receipt, (single if size == 1 else double).parent)
        if "process_media" in t:
            media = t["process_media"]
            if set(media) != {f"user-{i}" for i in range(1, size + 1)}:
                raise ValueError("an application process lacks its media checks")
            for name, features in media.items():
                if set(features) != {"media-download", "image-preview"}:
                    raise ValueError(name + " lacks a verified media route")
                for feature, samples in features.items():
                    if samples["cold"]["driver_events"] < 1 or samples["resident"]["driver_events"] != 0:
                        raise ValueError(name + " has inconsistent cold or resident driver calls for " + feature)
        roles = ("gateway", *ROLES)
        names = {f"{r}-{i}" for r in roles for i in range(1, size + 1)}
        processes = t["processes"]
        if set(processes) != names or len({p["container"] for p in processes.values()}) != len(names):
            raise ValueError("an application process is missing or counted twice")
        counts[size] = {}
        for role in roles:
            requests = t["routed_requests"][role]
            if [x["instance"] for x in requests] != list(range(1, size + 1)) or any(x["requests"] <= 0 for x in requests):
                raise ValueError("website requests did not reach every " + role + " process")
            counts[size][role] = [x["requests"] for x in requests]
            for i in range(1, size + 1):
                proc = processes[f"{role}-{i}"]
                actual = proc["resources"]
                expected = t["per_instance"]
                if (proc["image"] != receipt["runtime_images"][role] or proc["jdk"] != receipt["jdk"][role]
                        or actual["millicpu"] != expected["millicpu"] or actual["memory_bytes"] != expected["memory_mib"] * 2**20
                        or actual["heap_bytes"] != expected["heap_mib"] * 2**20
                        or set(actual["configured_worker_limits"].values()) != {expected["workers"]}):
                    raise ValueError(role + " process resources or identity differ from the run contract")
                if role != "gateway" and (proc["loaded"] != receipt["loaded"][role] or proc["driver_events"] < 1
                                          or proc["repository_or_store_events"] < 1
                                          or actual["configured_connection_limit"] != expected["connections"]
                                          or receipt["host"] in BLOCKING and actual["hikari_reported_maximum"] != expected["connections"]):
                    raise ValueError(role + " has incomplete database observations")
                if role != "gateway" and t.get("postgresql_replication_ack") == "remote_apply":
                    readers = expected["connections"] // 2
                    if actual.get("hikari_pools") != {"tweebyte-reader": readers, "tweebyte-writer": expected["connections"] - readers}:
                        raise ValueError(role + " pool split differs from its fixed connection budget")
    cross = t2["cross_instance"]
    if (sorted(cross["edit_status_by_instance"]) != [200, 409] or cross["accepted_revision"] != 1
            or cross["post_commit_reads"] != ["tweet-1", "tweet-2", "website"] or cross["following_cache"]["after_eviction"] != "empty"):
        raise ValueError("the two-instance conflict, visibility or cache witness is missing")
    return {"source_commit": first["source_commit"], "engine": first["engine"], "host": first["host"],
            "caller": first["caller_requested"], "database": t1["db_topology"], "read_routing": t1["read_routing"],
            **({"postgresql_replication_ack": t1["postgresql_replication_ack"]} if "postgresql_replication_ack" in t1 else {}),
            "budget_per_role": t1["budget_per_role"], "isolation": level, "receipts": [file_sha(path) for path in (single, double)],
            "routed_requests_per_process": counts, "cross_instance": cross}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--single", type=Path, required=True)
    cli.add_argument("--double", type=Path, required=True)
    args = cli.parse_args()
    print(json.dumps(compare(args.single, args.double), indent=2))
