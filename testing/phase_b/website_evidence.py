"""Verify whole-website functional receipts against one native website_matrix.py register."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from xml.etree import ElementTree

import ai_routes
import database_platform
from build_images import metadata
from catalog import REACTIVE_HIBERNATE, ROOT, ROLES
from check_fixture import IMAGES
from cucumber import source_tree
from cucumber_source import selection, source_cases
from journeys import checked_website
from package_matrix import bundle_key
from plan import collection_outcome, gateway_receipts
from register import file_sha


def images(path, expected_digest):
    if file_sha(path) != expected_digest:
        raise ValueError(f"{path}: image register differs from the website matrix")
    spec = json.loads(path.read_bytes())
    allowed = {}
    for role, record in spec["roles"].items():
        archive = path.with_name(role + ".oci.tar")
        if record["archive"] != archive.name or file_sha(archive) != record["archive_sha256"]:
            raise ValueError(f"{archive}: portable image checksum differs")
        with tarfile.open(archive, "r:") as contents:
            root, = json.load(contents.extractfile("index.json"))["manifests"]
            if (root["digest"] != record["index_digest"] or not record["reference"].endswith("@" + root["digest"])):
                raise ValueError(f"{archive}: incorrect portable image reference")
            manifests, accepted = {}, {root["digest"]}
            for entry in metadata(contents, root)["manifests"]:
                manifest = metadata(contents, entry)
                config = metadata(contents, manifest["config"])
                platform = config["os"] + "/" + config["architecture"]
                if platform != entry["platform"]["os"] + "/" + entry["platform"]["architecture"] or platform in manifests:
                    raise ValueError(f"{archive}: ambiguous image platform")
                manifests[platform] = entry["digest"]
                # Docker's image ID depends on the local image store.
                accepted.update((entry["digest"], manifest["config"]["digest"]))
            if manifests != record["platforms"] or set(manifests) != {"linux/amd64", "linux/arm64"}:
                raise ValueError(f"{archive}: platform manifests differ from the register")
            allowed[role] = accepted
    return spec, allowed


def registered_images(cache, argv, option, checksum):
    path = ROOT / argv[argv.index(option) + 1]
    key = path, checksum
    if key not in cache:
        cache[key] = images(path, checksum)
    return cache[key]


def capture_files(path, record):
    for role in ROLES:
        if file_sha(path.parent / role / "entries.jfr") != record["caller_observations"][role]["jfr_sha256"]:
            raise ValueError(f"{path}: {role} caller recording differs")
    cleanup = record["scheduled_cleanup"]
    tables = {"follows", "likes", "replies", "retweets"}
    if (cleanup["rows_after"] != dict.fromkeys(tables, 0) or cleanup["valid_rows_preserved"].keys() != tables
            or any(cleanup["rows_before"].get(t, 0) < 1 or cleanup["valid_rows_preserved"][t] < 1 for t in tables)):
        raise ValueError(f"{path}: scheduled cleanup did not remove the expired rows while preserving live rows")
    race = record["journeys"]["tweet-edit-race"]["result"]
    if race["concurrent_statuses"] != [200, 409] or race["failed_edit_status"] != 500:
        raise ValueError(f"{path}: edit conflict or forced rollback evidence is incomplete")
    host = record["host"]
    _, store = collection_outcome(record, host, "collections-tree")
    if host in REACTIVE_HIBERNATE:
        plans = record["collections"]["fetch_plans"]
        if store != "mapped Hibernate session" or plans.keys() != {"header", "joined-catalog", "lazy-root", "lazy-tree"}:
            raise ValueError(f"{path}: mapped bookmark transactions or fetch plans are incomplete")
        for case, proof in plans.items():
            if proof["jfr_sha256"] != {"tweet": file_sha(path.parent / "tweet" / (case + ".jfr"))}:
                raise ValueError(f"{path}: {case} fetch recording differs")
    elif host == "jooq" and store != "direct jOOQ SQL":
        raise ValueError(f"{path}: direct jOOQ bookmark evidence is missing")
    for case in ai_routes.ROUTES:
        if ai_routes.evidence(record, path, case)[0] != "passed":
            raise ValueError(f"{path}: missing AI database evidence for {case}")


def batch_receipts(matrix, path):
    batch = json.loads(path.read_bytes())
    if any(batch[field] != matrix[field] for field in ("application_commit", "cucumber_commit", "fixture_id")):
        raise ValueError(f"{path}: the batch build, suite or fixture differs from the matrix")
    receipts = []
    for case, row in batch["cases"].items():
        if case not in matrix["cases"] or row["status"] not in ("passed", "failed"):
            raise ValueError(f"{path}: unknown case or outcome for {case}")
        if row["status"] == "failed":
            continue
        receipt = ROOT / row["receipt"]
        if file_sha(receipt) != row["sha256"]:
            raise ValueError(f"{receipt}: receipt checksum differs from the batch")
        raw = json.loads(receipt.read_bytes())
        if "-".join((raw["host"], raw["engine"], raw["caller_requested"])) != case:
            raise ValueError(f"{receipt}: the selected receipt belongs to another website case")
        receipts.append(receipt)
    return receipts


def coverage(matrix, paths, requirement):
    if source_tree(matrix["cucumber_commit"]) != matrix["cucumber_tree"]:
        raise ValueError("the registered harness tree differs from the functional suite commit")
    sources, cases = source_cases(matrix["cucumber_commit"]) if paths else ({}, {})
    registered, verified, results = {}, {}, []
    for (host, engine, caller), (record, filename, digest, complete) in gateway_receipts(paths).items():
        case = "-".join((host, engine, caller))
        if case not in matrix["cases"]:
            raise ValueError(f"{filename}: case {case} is outside this website matrix")
        argv = matrix["cases"][case]
        required_platform = matrix.get("scope", {}).get("docker_server_platform")
        if required_platform:
            database_platform.verify(Path(filename).parent, record, required_platform)
        family = bundle_key(host, "user").removesuffix("-user")
        native_sha = matrix["families"][family]["image_register_sha256"]
        native, allowed = registered_images(registered, argv, "--runtime-images", native_sha)
        frontend, _ = registered_images(registered, argv, "--frontend-images", matrix["frontend_register_sha256"])
        site, browser, suite = record["frontend"], record["browser"], record["cucumber"]
        if (native["host"] != family or frontend["component"] != "frontend" or native["source_commit"] != matrix["application_commit"]
                or record["source_commit"] != native["source_commit"]
                or record["runtime_image_register_sha256"] != native_sha or site["register_sha256"] != matrix["frontend_register_sha256"]
                or site["image"] != frontend["roles"]["frontend"]["reference"] or record["fixture_id"] != matrix["fixture_id"]
                or record["observer_sha256"] != matrix["observer_sha256"] or browser["driver_image"] != matrix["browser_image"]
                or not browser.get("result_sha256") or record["db_image"] != IMAGES[engine]
                or suite["harness_commit"] != matrix["cucumber_commit"] or record.get("app_topology")):
            raise ValueError(f"{filename}: source, site, fixture, database, observer, browser, topology or functional suite differs")
        roles = {"gateway", *ROLES}
        if (native["roles"].keys() != roles or record["runtime_images"].keys() != roles
                or any(record["runtime_images"][r] not in allowed[r] or record["packages"][r] != native["roles"][r]["app_sha256"]
                       or record["tree_sha256"][r] != native["roles"][r]["tree_sha256"] for r in roles)):
            raise ValueError(f"{filename}: service image, JAR or dependency tree differs from the candidate")
        path = Path(filename)
        _, rows = checked_website(record, path, complete)
        scope = selection(suite, sources, cases, rows)
        capture_files(path, record)
        verified[case] = dict(status="passed", suite=scope, passing_scenarios=len(rows), source_commit=record["source_commit"],
                              image_register_sha256=native_sha, server=record["db_version"], gateway_receipt=filename,
                              receipt_sha256=digest, reason="")
    for case in sorted(matrix["cases"]):
        results.append({"case": case, **verified.get(case, {"status": "unverified", "reason": "missing candidate receipt"})})
    for entry in matrix["unavailable"]:
        results.append({"case": entry["case"], "status": "unavailable", "reason": entry["reason"]})
    if requirement != "available" and (not verified or set(verified) != matrix["cases"].keys()
            or (requirement == "full-suites" and any(v["suite"] != "full" for v in verified.values()))):
        raise ValueError(f"{requirement} requires passing evidence for every applicable case at the requested scope")
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--matrix", type=Path, required=True)
    inputs = cli.add_mutually_exclusive_group()
    inputs.add_argument("--gateway-receipt", type=Path, nargs="+", action="extend", default=[])
    inputs.add_argument("--batch-result", type=Path, help="use the verified receipt paths and checksums from website_matrix.py --batch")
    cli.add_argument("--require", choices=("available", "all-profiles", "full-suites"), default="available")
    args = cli.parse_args()
    try:
        matrix = json.loads(args.matrix.read_bytes())
        receipts = batch_receipts(matrix, args.batch_result) if args.batch_result else args.gateway_receipt
        result = coverage(matrix, receipts, args.require)
    except (OSError, KeyError, TypeError, ValueError, tarfile.TarError, ElementTree.ParseError, subprocess.SubprocessError) as err:
        cli.error(str(err))
    out = csv.DictWriter(sys.stdout, fieldnames=("case", "status", "suite", "passing_scenarios", "source_commit",
                                                 "image_register_sha256", "server", "gateway_receipt", "receipt_sha256", "reason"))
    out.writeheader()
    out.writerows(result)
