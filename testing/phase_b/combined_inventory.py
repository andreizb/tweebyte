"""Join native website and Micronaut rows with selected Quarkus Collections qualifications."""
import argparse
import csv
import json
from pathlib import Path
import sys

from catalog import ENGINES
from quarkus_calls import RESOURCE, SESSION
from quarkus_inventory import ROUTES, gateway_contract
from register import QUARKUS_BASELINES, QUARKUS_PLATFORMS, file_sha


def qualified_routes(paths, platforms=QUARKUS_BASELINES):
    if not platforms or len(platforms) != len(set(platforms)) or set(platforms) - QUARKUS_PLATFORMS.keys():
        raise ValueError("select distinct registered Quarkus platforms")
    features = {feature: (route, workloads) for feature, route, workloads in ROUTES}
    profiles = {}
    checked = {}
    for path in paths:
        with path.open(newline="") as stream:
            for row in csv.DictReader(stream):
                feature = row["feature"]
                profile = row["platform"], row["engine"]
                group = profiles.setdefault(profile, {})
                if (feature in group or features.get(feature) != (row["route"], row["workloads"]) or row["arm"] != "A"
                        or row["status"] != "passed" or not row["route_threads"] or not row["session_method_threads"]):
                    raise ValueError(f"{path}: incomplete or duplicate Quarkus evidence for {profile} {feature}")
                for kind in ("gateway_receipt", "service_receipt", "executor_receipt"):
                    raw = Path(row[kind])
                    if raw not in checked:
                        checked[raw] = file_sha(raw), json.loads(raw.read_bytes())
                        if kind == "executor_receipt" and file_sha(raw.with_name("executors.jfr")) != checked[raw][1]["executors"]["recording_sha256"]:
                            raise ValueError(f"{raw}: the executor recording has changed")
                        if kind == "gateway_receipt":
                            gateway_contract(checked[raw][1])
                    if checked[raw][0] != row[kind + "_sha256"]:
                        raise ValueError(f"{raw}: the original receipt differs from the route register")
                native = checked[Path(row["service_receipt"])][1]
                gateway = checked[Path(row["gateway_receipt"])][1]
                calls = checked[Path(row["executor_receipt"])][1]
                method = "one" if feature == "lookup" else feature
                trace = calls["executors"]
                if (profile != (native["platform"], native["engine"]) or profile != (calls["platform"], calls["engine"])
                        or gateway["engine"] != native["engine"] or gateway["provider_receipt_sha256"] != row["service_receipt_sha256"]
                        or native["source_commit"] != row["application_commit"] or native["tree_sha256"] != row["tree_sha256"]
                        or native["image"] != row["server_image"] or gateway["server"] != row["server"]
                        or trace["recording_sha256"] != row["executor_recording_sha256"]
                        or trace["calls"][RESOURCE][method] != json.loads(row["route_threads"])
                        or trace["calls"][SESSION[profile[0]]] != json.loads(row["session_method_threads"])):
                    raise ValueError(f"{path}: the route identity, transaction or recorded callers differ from the original evidence")
                group[feature] = row
    expected = {(platform, engine) for platform in platforms for engine in ENGINES}
    if set(profiles) != expected or any(set(group) != set(features) for group in profiles.values()):
        raise ValueError("the combined inventory needs seven verified routes per Quarkus platform and engine")
    return profiles


def native_row(base, routes):
    first = routes[0]
    same = ("engine", "platform", "application_commit", "gateway_sha256", "service_sha256", "archive_sha256",
            "gateway_receipt_sha256", "server", "server_image", "jdk", "tree_sha256", "loaded_libraries",
            "loaded_sql_clients", "session_class", "session_method_threads", "executor_recording_sha256")
    if any(other[key] != first[key] for other in routes for key in same):
        raise ValueError("routes in one workload used different packages, databases or recordings")
    threads = sorted({name for row in routes for name in json.loads(row["route_threads"])})
    return {**base, "framework_api": "Quarkus " + first["platform"] + " REST / Hibernate Reactive Mutiny",
            "executor": ", ".join(threads), "qualification": "Authenticated gateway behavior verified on the packaged service.",
            "gateway_case": ", ".join(row["route"] for row in routes), "gateway_case_status": "passed",
            "gateway_source_commit": first["application_commit"], "gateway_receipt": first["gateway_receipt"],
            "gateway_receipt_sha256": first["gateway_receipt_sha256"], "gateway_db_version": first["server"],
            "gateway_db_image": first["server_image"], "gateway_jdk": first["jdk"], "gateway_tree_sha256": first["tree_sha256"],
            "gateway_packages_sha256": json.dumps({k: first[k + "_sha256"] for k in ("gateway", "service", "archive")}, sort_keys=True),
            "gateway_loaded": json.dumps({"libraries": json.loads(first["loaded_libraries"]),
                                          "clients": json.loads(first["loaded_sql_clients"])}, sort_keys=True),
            "gateway_access_path": first["session_class"], "executor_receipt": first["executor_receipt"],
            "executor_recording_sha256": first["executor_recording_sha256"]}


def combine(base, registers, output, platforms=QUARKUS_BASELINES):
    profiles = qualified_routes(registers, platforms)
    with base.open(newline="") as stream:
        rows = csv.DictReader(stream)
        writer = csv.DictWriter(output, fieldnames=[*rows.fieldnames, "executor_receipt", "executor_recording_sha256"])
        writer.writeheader()
        expanded = set()
        for row in rows:
            workload, engine = row["workload"], row["engine"]
            if row["framework_api"] != "Quarkus Hibernate Reactive" or row["arm"] != "A" or not workload.startswith("collections-"):
                writer.writerow(row)
                continue
            if (engine, workload) in expanded:
                raise ValueError(f"duplicate native Quarkus workload {engine} {workload}")
            expanded.add((engine, workload))
            for platform in platforms:
                group = profiles[platform, engine]
                matched = [item for item in group.values() if workload in item["workloads"].split(",")]
                if not matched:
                    raise ValueError(f"no recorded Quarkus route for {workload}")
                writer.writerow(native_row(row, matched))
                if workload == "collections-edit":
                    create = native_row(row, [group["create"]])
                    create.update(feature="create a reading shelf", workload="", sql_access="write", purpose=group["create"]["route"],
                                  launcher="testing/phase_b/check_gateway_collections.py", launcher_parameters="{}")
                    writer.writerow(create)
        expected = {(engine, workload) for engine in ENGINES for _, _, workloads in ROUTES for workload in workloads.split(",") if workload}
        if expanded != expected:
            raise ValueError("the website inventory lacks a Quarkus Collections workload")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--website-inventory", type=Path, required=True)
    cli.add_argument("--platform", nargs="+", choices=QUARKUS_PLATFORMS, default=QUARKUS_BASELINES,
                     help="Quarkus releases required for every engine in this inventory")
    cli.add_argument("--quarkus-routes", type=Path, nargs="+", required=True)
    args = cli.parse_args()
    try:
        combine(args.website_inventory, args.quarkus_routes, sys.stdout, args.platform)
    except (OSError, KeyError, TypeError, ValueError) as err:
        cli.error(str(err))
