"""Join native Micronaut user evidence to a workload inventory or export its isolation results."""
import argparse
import csv
import json
from pathlib import Path
import sys

from catalog import ENGINES
from register import DRIVER_CLASSES, MICRONAUT_HOST, PINS, file_sha, verify


CASES = (
    ("user-summary", "findById", "throughput-user-summary", "GET /users/summary/{id}"),
    ("user-summary-by-name", "findByUserName", "", "GET /users/summary/name/{name}"),
    ("user-summary-batch", "findByIdIn", "", "POST /users/summaries"),
    ("user-name-search", "search", "", "GET /users/search/{term}"),
)


def oracle_transport_logins(receipt, processes):
    witness = receipt.get("oracle_tcps")
    if witness is None or receipt.get("error"):
        return ""
    counts = witness["application_logins"]
    if processes == {"user"} and set(counts) == {"tcps"}:
        counts = {"user": counts}
    if (receipt["engine"] != "oracle" or set(counts) != processes
            or any(set(row) != {"tcps"} or type(row["tcps"]) is not int or row["tcps"] < 1 for row in counts.values())):
        raise ValueError("the Oracle transport witness must cover every data process with positive TCPS login counts")
    return json.dumps(counts, sort_keys=True)


def directory_receipts(paths, package):
    results = {}
    if not paths:
        return results
    if not package:
        raise ValueError("supply the native Micronaut package register alongside its receipts")
    build = json.loads((package / "build.json").read_bytes())
    register_sha = file_sha(package / "build.json")
    for path in paths:
        value = json.loads(path.read_bytes())
        engine = value["engine"]
        if engine in results or engine not in ENGINES or value["host"] != "micronaut-native":
            raise ValueError(f"{path}: expected one native user directory receipt per selected engine")
        if (value["service_source"] != build["source"] or value["package_register_sha256"] != register_sha
                or value["service_sha256"] != build["packages"]["app.jar"]):
            raise ValueError(f"{path}: user directory package differs from the selected build")
        if value["status"] == "passed":
            reg = verify(package / "bundle", package / "runtime-tree.json", "micronaut-native", engine, "user")
            directory = value["directory"]
            coord, = (c for c in PINS["drivers"][engine] if "r2dbc" in c)
            classes = {coord: DRIVER_CLASSES[engine][1], "io.micronaut.data:micronaut-data-r2dbc":
                       "io.micronaut.data.r2dbc.operations.DefaultR2dbcRepositoryOperations"}
            for name, cls in classes.items():
                if directory["loaded"].get(name) != {"class": cls, **reg["shared"][name]}:
                    raise ValueError(f"{path}: loaded {name} differs from the package")
            if (reg["packages"] != build["packages"] or value["tree_sha256"] != reg["tree_sha256"] or build["tree"] != reg["tree_sha256"]
                    or value["jdk"] != PINS["jdk"] or value["transaction"] != {
                        "committed": 1, "rolled_back_rows": 0, "post_commit_gateway": "nativecommitted"}
                    or set(directory["methods"]) != {case[1] for case in CASES} or not directory["threads"]
                    or any("eventloop" not in thread.lower() for thread in directory["threads"])
                    or (directory["batch_statements"], directory["empty_batch_statements"]) != (1, 0)
                    or value["workload_isolation"]["observations"] < 1):
                raise ValueError(f"{path}: missing native query, runtime, transaction or isolation evidence")
            if build.get("generated_entry_observer"):
                starts = directory.get("batch_transaction_starts")
                if (directory.get("thread_observation") != "generated proxy" or not directory.get("data_advice_threads")
                        or starts not in (0, 1) or (starts and engine != "oracle")
                        or directory.get("batch_physical_statements") != 1 + starts):
                    raise ValueError(f"{path}: generated caller, query dispatch or physical statement count differs")
            recordings = value["recordings"]
            if (set(recordings) != {"directory.jfr", "batch.jfr", "empty.jfr"}
                    or any(file_sha(path.parent / name) != digest for name, digest in recordings.items())
                    or file_sha(path.parent / "fixture-manifest.json") != value["fixture_sha256"]):
                raise ValueError(f"{path}: native directory recording or fixture differs")
            if "class_log_sha256" in value and file_sha(path.with_name("classes.log")) != value["class_log_sha256"]:
                raise ValueError(f"{path}: native directory class log differs")
            bypass = value.get("bypass_control")
            if bypass is not None and (bypass["direct_reads_rejected"] != 1 or bypass["generated_reads"] != 1
                                       or file_sha(path.parent / "bypass.jfr") != bypass["trace_sha256"]):
                raise ValueError(f"{path}: missing physical evidence for the direct-read control")
        elif value["status"] != "failed" or not value.get("error"):
            raise ValueError(f"{path}: incomplete native directory outcome")
        results[engine] = (value, str(path), file_sha(path))
    return results


def host_register(paths, package):
    from check_micronaut_users import loaded_libraries

    cases = directory_receipts(paths, package)
    if set(cases) != set(ENGINES) or any(row[0]["status"] != "passed" for row in cases.values()):
        raise ValueError("the Micronaut host register needs one passing directory receipt per engine")
    build = json.loads((package / "build.json").read_bytes())
    # All five engines use the same verified directory bundle and effective dependency tree.
    reg = verify(package / "bundle", package / "runtime-tree.json", "micronaut-native", "postgresql", "user")
    profiles = {}
    for engine, (value, filename, digest) in cases.items():
        log = Path(filename).with_name("classes.log")
        loaded = loaded_libraries(reg, engine, log, "/app" if value.get("oci_reference") else "/bundle")
        if any(loaded.get(k) != entry for k, entry in value["directory"]["loaded"].items()):
            raise ValueError(f"{filename}: a recorded library differs from the original class log")
        profiles[engine] = {"database": value["server"], "database_image": value["db_image"], "jdk": value["jdk"],
                            "loaded": loaded, "class_log_sha256": file_sha(log), "gateway_sha256": value["gateway_sha256"],
                            "receipt": filename, "receipt_sha256": digest, "transaction": value["transaction"]}
    host_files = {reg["shared"][ga]["path"] for ga in MICRONAUT_HOST}
    return {"application_commit": build["source"], "application_sha256": build["packages"]["app.jar"],
            "runtime_tree_sha256": build["tree"], "package_register_sha256": file_sha(package / "build.json"),
            "host_libraries": MICRONAUT_HOST, "profiles": profiles,
            "other_libraries": {p: d for p, d in build["packages"].items() if p.startswith("lib/") and p not in host_files}}


def append_directory(writer, paths, package, *, recorded_only=False):
    results = directory_receipts(paths, package)
    checker = "python3 testing/phase_b/check_micronaut_users.py check"
    for engine in ENGINES:
        proof, path, digest = results.get(engine, ({}, "", ""))
        for case, method, workload, route in CASES:
            for arm, provider in (("A", "Micronaut Data R2DBC"), ("B", "frozen adapter"), ("C", "frozen direct")):
                if recorded_only and (arm != "A" or not proof):
                    continue
                status = "requires a frozen published comparison provider" if arm != "A" else "native user directory route"
                row = ["", "", "", "", "", "", ""]
                runtime = [""] * 6
                if arm == "A":
                    row[:2] = [case, "receipt required"]
                    if proof:
                        packages = {"gateway": proof["gateway_sha256"], "user": proof["service_sha256"]}
                        access = "generated repository with declared SQL" if method == "search" else "derived repository query"
                        outcome = "passed" if proof["status"] == "passed" else "directory qualification failed"
                        row = [case, outcome, proof["service_source"], json.dumps(packages, sort_keys=True),
                               path, digest, access + " via " + method]
                        if proof["status"] == "failed":
                            status = proof["error"]
                        else:
                            runtime = [proof["server"], proof["db_image"], json.dumps(proof["jdk"], sort_keys=True),
                                       proof["tree_sha256"], json.dumps(proof["directory"]["loaded"], sort_keys=True),
                                       oracle_transport_logins(proof, {"user"})]
                launcher = ("testing/performance/jmeter/workloads/throughput-user-summary/plan.jmx" if workload
                            else checker + " --engine " + engine + " --package PACKAGE --gateway GATEWAY_JAR --out RESULT")
                writer.writerow((engine, "Micronaut Data R2DBC / Micronaut HTTP", "reactive", "Netty event loop", arm, provider,
                                 case, workload, "user", "read", route, launcher, status, *row, "{}", *runtime))


def isolation_register(writer, paths, package, require_all):
    from plan import LEVELS, isolation
    from workload_isolation import driver_level

    rows = {}
    for path in paths:
        (engine, (proof, _, digest)), = directory_receipts([path], package).items()
        requested = proof["isolation_requested"]
        key = (engine, requested)
        if key in rows:
            raise ValueError(f"{path}: duplicate directory case {key}")
        setting = isolation(engine, requested)
        observed = proof.get("workload_isolation", {})
        if proof["status"] == "passed":
            effective = {driver_level(engine, raw, False, observed) for raw in observed["raw"]}
            if effective != {setting["expected_effective"]} or observed["effective"] not in effective:
                raise ValueError(f"{path}: requested and recorded isolation differ")
        transaction = proof.get("transaction", {})
        rows[key] = (engine, requested, observed.get("effective", ""), observed.get("observations", ""),
                     observed.get("is_read_committed_snapshot_on", ""), observed.get("snapshot_isolation_state", ""),
                     proof["status"], proof.get("error", ""), transaction.get("committed", ""),
                     transaction.get("rolled_back_rows", ""), transaction.get("post_commit_gateway", ""),
                     proof["service_source"], proof["service_sha256"], str(path), digest)
    if require_all:
        missing = {(engine, level) for engine, levels in LEVELS.items() for level in levels} - rows.keys()
        if missing:
            raise ValueError(f"missing engine/isolation receipts: {sorted(missing)}")
    writer.writerow(("engine", "requested", "effective", "workload_connection_observations", "read_committed_snapshot_on",
                     "snapshot_isolation_state", "status", "error", "committed_rows", "rolled_back_rows", "post_commit_gateway",
                     "service_commit", "service_sha256", "receipt", "receipt_sha256"))
    writer.writerows(rows[key] for key in sorted(rows))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--package", type=Path, required=True)
    cli.add_argument("--receipt", type=Path, action="extend", nargs="+", required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--require-all-levels", action="store_true", help="require an outcome for every supported engine/level")
    mode.add_argument("--host-register", action="store_true", help="export the native host JARs and original JVM class witnesses on all five engines")
    args = cli.parse_args()
    try:
        if args.host_register:
            print(json.dumps(host_register(args.receipt, args.package), sort_keys=True, indent=2))
        else:
            isolation_register(csv.writer(sys.stdout), args.receipt, args.package, args.require_all_levels)
    except (OSError, KeyError, ValueError) as err:
        cli.error(str(err))
