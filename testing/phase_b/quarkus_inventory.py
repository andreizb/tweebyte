"""Reproduce a Quarkus archive and export the seven Collections routes observed through its gateway."""
import argparse
import csv
import json
from pathlib import Path
import sys
import tarfile
import tempfile

from catalog import ENGINES
from check_fixture import IMAGES
from check_quarkus_service import QUARKUS_JAR, runtime_jars
from check_users import JDK
from package_quarkus import package
from plan import recorded_bookmark_graph
import quarkus_calls
from register import QUARKUS_PLATFORMS, file_sha


ROUTES = (
    ("lookup", "GET /shelves/{id}", "collections-lookup"),
    ("page", "GET /owners/{owner}/shelves", "collections-page"),
    ("catalog", "GET /owners/{owner}/catalog", "collections-catalog,collections-mixed"),
    ("tree", "GET /shelves/{id}/tree", "collections-tree"),
    ("create", "POST /owners/{owner}/shelves", ""),
    ("rename", "PUT /owners/{owner}/shelves/{id}", "collections-edit,collections-mixed"),
    ("append", "POST /owners/{owner}/shelves/{id}/cards", "collections-bookmark"),
)


def gateway_contract(receipt):
    codes = {"anonymous": 401, "wrong_owner": 403, "create": 201, "append": 200, "concurrent_edits": [200, 409],
             "forced_rollback": 500, "post_commit_read": 200, "positive_control": 200}
    sql = receipt["independent"]
    graph = receipt["bookmark_graph"]
    if (receipt.get("error") or any(receipt["http"].get(key) != value for key, value in codes.items())
            or sql.get("concurrent_winner") not in ("One", "Two")
            or [sql.get(key) for key in ("revision_after_failure", "cards_after_failure", "final_revision", "final_cards")] != [2, 1, 3, 3]
            or graph.get("tree_depths") != [0, 1, 2] or graph.get("catalog_pages_checked") != 2
            or graph.get("duplicate_batch_status") != 409 or not recorded_bookmark_graph(graph)):
        raise ValueError("the gateway receipt does not verify the seven routes, conflict, rollback and committed bookmark graph")


def recorded_executors(path, native_path, native):
    evidence = json.loads(path.read_bytes())
    keys = ("source_commit", "engine", "platform", "tree_sha256", "bundle_files", "package_sha256", "loaded_clients",
            "http", "independent_sql", "jdk_image", "java", "image", "server")
    if (evidence.get("error") or any(evidence[k] != native[k] for k in keys)
            or (path.resolve() != native_path.resolve() and evidence.get("qualified_receipt_sha256") != file_sha(native_path))):
        raise ValueError(f"{path}: the caller recording belongs to a different service qualification")
    verified = quarkus_calls.replay(path.with_name("executors.jfr"), native["platform"])
    if evidence.get("executors") != verified:
        raise ValueError(f"{path}: the original executor recording differs from the receipt")
    return verified


def inventory(platform, archive, gateway_build, gateway_receipt, qualifications, executor_receipts=()):
    traces = {}
    for path in executor_receipts:
        engine = json.loads(path.read_bytes())["engine"]
        if engine in traces:
            raise ValueError(f"duplicate executor receipt for {engine}")
        traces[engine] = path
    if traces and set(traces) != set(ENGINES):
        raise ValueError("supply one executor receipt for each of the five engines")
    digest = file_sha(archive)
    with tempfile.TemporaryDirectory() as work:
        if package(qualifications, Path(work) / "rebuilt.tar.gz", platform) != digest:
            raise ValueError("the five qualified service packages do not reproduce the supplied archive")
    gateway = json.loads(gateway_receipt.read_bytes())
    candidate = (gateway_build / "source-commit.txt").read_text().strip()
    packages = json.loads((gateway_build / "package-register.json").read_bytes())["bundles"]
    gateway_matches = any(spec["packages"].get("app.jar") == gateway["gateway_sha256"]
                          and file_sha(gateway_build / "bundles" / name / "app.jar") == gateway["gateway_sha256"]
                          for name, spec in packages.items() if name.endswith("-gateway"))
    if (not gateway_matches
            or gateway["archive_sha256"] != digest or gateway["images"]["jdk"] != JDK or gateway.get("error")
            or gateway["cases"] != dict.fromkeys(ENGINES, "passed")):
        raise ValueError("the packaged gateway, archive, JDK or five-engine acceptance differs")
    with tarfile.open(archive, "r:gz") as contents:
        manifest = json.load(contents.extractfile("manifest.json"))
    for folder in sorted(qualifications):
        source = folder / "receipt.json"
        native = json.loads(source.read_bytes())
        engine = native["engine"]
        path = gateway_receipt.parent / engine / "receipt.json"
        proof = json.loads(path.read_bytes())
        gateway_contract(proof)
        if (native["source_commit"] != candidate or native["jdk_image"] != JDK or native["image"] != IMAGES[engine]
                or proof["engine"] != engine or proof["server"] != native["server"] or proof["image"] != native["image"]
                or proof["provider_receipt_sha256"] != file_sha(source) or len(proof["application_jar"]) != 1
                or any(native["package_sha256"].get(name) != sha for name, sha in proof["application_jar"].items())):
            raise ValueError(f"{engine}: the gateway and standalone service used different source, server or package")
        log = folder / "classes.log"
        if runtime_jars(log, folder / "bundle") != native["loaded"]:
            raise ValueError(f"{engine}: loaded JARs differ from the original JVM log")
        with log.open() as stream:
            sessions = {(m[1], m[2]) for line in stream if "MutinySessionImpl source:" in line
                        and (m := QUARKUS_JAR.search(line.rstrip())) and m[1].startswith("org.hibernate.reactive.mutiny.")}
        if len(sessions) != 1:
            raise ValueError(f"{engine}: expected one loaded Mutiny session implementation")
        session, jar = sessions.pop()
        provider, provider_digest = manifest["common"]["libraries"]["org.hibernate.reactive.hibernate-reactive-core"]
        if Path(jar).name != provider or native["package_sha256"].get(jar) != provider_digest:
            raise ValueError(f"{engine}: the loaded Mutiny implementation differs from the qualified provider")
        executor_path = traces.get(engine) or (source if "executors" in native else None)
        executor = recorded_executors(executor_path, source, native) if executor_path else None
        common = {"engine": engine, "platform": platform, "framework_api": "Quarkus REST / Hibernate Reactive Mutiny",
                  "caller": "reactive", "execution_model": "Quarkus REST returning Uni", "arm": "A", "service": "tweet",
                  "application_commit": candidate, "archive_sha256": digest, "gateway_sha256": gateway["gateway_sha256"],
                  "service_sha256": next(iter(proof["application_jar"].values())), "tree_sha256": native["tree_sha256"],
                  "session_class": session, "loaded_libraries": json.dumps(manifest["common"]["libraries"], sort_keys=True),
                  "loaded_sql_clients": json.dumps(manifest["engines"][engine]["loaded_clients"], sort_keys=True),
                  "jdk": native["java"], "server": proof["server"], "server_image": proof["image"],
                  "service_receipt": str(source), "service_receipt_sha256": file_sha(source),
                  "gateway_receipt": str(path), "gateway_receipt_sha256": file_sha(path), "jvm_class_log_sha256": file_sha(log),
                  "executor_receipt": str(executor_path) if executor_path else "",
                  "executor_receipt_sha256": file_sha(executor_path) if executor_path else "",
                  "executor_recording_sha256": executor["recording_sha256"] if executor else "",
                  "session_method_threads": json.dumps(executor["calls"][session], sort_keys=True) if executor else ""}
        for feature, route, workloads in ROUTES:
            method = "one" if feature == "lookup" else feature
            threads = executor["calls"][quarkus_calls.RESOURCE][method] if executor else None
            yield {**common, "feature": feature, "route": route, "workloads": workloads, "status": "passed",
                   "route_threads": json.dumps(threads, sort_keys=True) if threads else ""}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--platform", required=True, choices=QUARKUS_PLATFORMS)
    cli.add_argument("--archive", required=True, type=Path)
    cli.add_argument("--gateway-build", required=True, type=Path)
    cli.add_argument("--gateway-receipt", required=True, type=Path)
    cli.add_argument("--qualification", required=True, action="append", type=Path)
    cli.add_argument("--executor-receipt", action="append", type=Path, default=[],
                     help="repeat with a matching method-entry recording receipt for each of the five engines")
    args = cli.parse_args()
    try:
        rows = list(inventory(args.platform, args.archive, args.gateway_build, args.gateway_receipt, args.qualification, args.executor_receipt))
    except (OSError, KeyError, TypeError, ValueError, tarfile.TarError) as err:
        cli.error(str(err))
    writer = csv.DictWriter(sys.stdout, fieldnames=rows[0])
    writer.writeheader()
    writer.writerows(rows)
