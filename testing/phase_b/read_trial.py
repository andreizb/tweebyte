"""Prepare, admit and reconcile one authenticated profile or ordered feed read workload."""
import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit
from uuid import UUID

from admission import admission, file_ref
from check_target import verify_fixture
from conditional_trial import PHASES, canonical, fixture_identity, plan_identity, write_json
from jmeter_runtime import TOOLS
from read_samples import read_points, reconcile
from read_witness import FEED, PAGE_COUNT, PAGE_SIZE, PROFILE, cohort, snapshot, vendor_query
from register import file_sha

SCRIPT = Path(__file__).with_name("gateway_read.js")
VALIDATOR = SCRIPT.with_name("read_response.mjs")
LOAD = ("rate_per_second", "seconds", "preallocated_vus", "max_vus", "timeout_seconds", "drain_seconds")


def read(path):
    return json.loads(path.read_bytes())


def schedule(workload, load, count):
    if any(type(n) is not int or n < 1 for n in [count, *(load[k] for k in LOAD)]):
        raise ValueError("rates, durations, owner and worker counts must be positive integers")
    offered = load["rate_per_second"] * load["seconds"]
    if (load["max_vus"] < load["preallocated_vus"] or load["drain_seconds"] < load["timeout_seconds"] or
            not count * PAGE_COUNT[workload] <= offered <= 2**53 - 1):
        raise ValueError("the schedule must cover every owner and page, allow pending requests to drain and fit safe ordinals")
    return offered, canonical([workload, PAGE_SIZE, PAGE_COUNT[workload], load, count, file_sha(SCRIPT), file_sha(VALIDATOR)])


def prepare(args):
    plan = read(args.plan)
    digest = verify_fixture(args.fixture, plan["engine"])
    manifest = read(args.fixture / "manifest.json")
    keys = cohort(args.fixture, manifest["owners"], args.key_count)
    endpoint = urlsplit(args.gateway)
    if (endpoint.scheme not in ("http", "https") or not endpoint.hostname or endpoint.username is not None
            or endpoint.password is not None or endpoint.query or endpoint.fragment):
        raise ValueError("supply the gateway base address without credentials, query or fragment")
    for value in (args.site, args.block_id, args.pair_id, args.condition_id):
        if not value.strip():
            raise ValueError("site, block, pair and condition identifiers must be nonempty")
    if args.order < 1:
        raise ValueError("physical order starts at one")
    load = {k: getattr(args, k) for k in LOAD}
    offered, schedule_hash = schedule(args.workload, load, len(keys))
    identity = {**plan_identity(plan), "physical_trial_id": str(UUID(str(args.physical_id))), "phase": args.phase,
                "site": args.site, "block_id": args.block_id, "pair_id": args.pair_id, "condition_id": args.condition_id,
                "order_in_pair": args.order, "retry_of": str(args.retry_of) if args.retry_of else "", "workload": args.workload,
                "fixture_id": manifest["fixture_id"], "fixture_manifest_sha256": digest, "logical_fixture_sha256": fixture_identity(manifest, keys),
                "offered_schedule_sha256": schedule_hash, "key_count": len(keys), **load}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        raise FileExistsError(args.out)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir()
        write_json(stage / "keys.json", keys)
        shutil.copyfile(SCRIPT, stage / SCRIPT.name)
        shutil.copyfile(VALIDATOR, stage / VALIDATOR.name)
        write_json(stage / "trial.json", {"format": 1, "identity": identity, "gateway": args.gateway.rstrip("/"), "load": load,
                   "offered": offered, "page_size": PAGE_SIZE, "pages": PAGE_COUNT[args.workload], "plan_sha256": file_sha(args.plan),
                   "keys_sha256": file_sha(stage / "keys.json"), "script_sha256": file_sha(SCRIPT), "k6_image": TOOLS["k6_image"]})
        stage.rename(args.out)


def bundle(folder):
    trial, keys = read(folder / "trial.json"), read(folder / "keys.json")
    identity = trial["identity"]
    offered, digest = schedule(identity["workload"], trial["load"], len(keys))
    if (trial["format"] != 1 or identity["offered_schedule_sha256"] != digest or trial["offered"] != offered
            or trial["page_size"] != PAGE_SIZE or trial["pages"] != PAGE_COUNT[identity["workload"]]
            or trial["keys_sha256"] != file_sha(folder / "keys.json") or identity["key_count"] != len(keys)
            or any(identity[k] != trial["load"][k] for k in LOAD) or trial["script_sha256"] != file_sha(SCRIPT)
            or file_sha(folder / SCRIPT.name) != file_sha(SCRIPT) or file_sha(folder / VALIDATOR.name) != file_sha(VALIDATOR)
            or trial["k6_image"] != TOOLS["k6_image"]):
        raise ValueError("prepared schedule, owners or generator changed")
    return trial, keys


def preflight(args, trial, keys):
    identity = trial["identity"]
    plan, freeze, live = (read(p) for p in (args.plan, args.freeze, args.live))
    engine = plan["engine"]
    if file_sha(args.plan) != trial["plan_sha256"] or any(identity.get(k) != v for k, v in plan_identity(plan).items()):
        raise ValueError("plan or trial condition changed")
    if verify_fixture(args.fixture, engine) != identity["fixture_manifest_sha256"]:
        raise ValueError("fixture changed since preparation")
    manifest = read(args.fixture / "manifest.json")
    if (identity["fixture_id"] != manifest["fixture_id"] or keys != cohort(args.fixture, manifest["owners"], len(keys))
            or identity["logical_fixture_sha256"] != fixture_identity(manifest, keys)):
        raise ValueError("owner cohort differs from the verified fixture")
    if engine in ("oracle", "sqlserver") and plan["database_topology"] == "primary-standby" and live.get("fixture_id") != identity["fixture_id"]:
        raise ValueError("external topology evidence must identify the trial fixture")
    root = args.live.resolve().parent
    admitted = admission(root, plan, freeze, live)
    runtime_register = {}
    for role, files in live["roles"].items():
        runtime = read(file_ref(root, files["runtime"]))
        runtime_register[role] = {"packages": freeze["roles"][role]["packages"], "tree_sha256": freeze["roles"][role]["tree_sha256"],
                                  "jdk": runtime["jdk"], "libraries": runtime.get("loaded", {}), "database": runtime.get("server", {})}
    expected = snapshot(engine, identity["fixture_id"], identity["workload"], keys, vendor_query(engine, read(args.clients)))
    receipt = {**admitted, "physical_trial_id": identity["physical_trial_id"], "trial_sha256": file_sha(args.bundle / "trial.json"),
               "fixture_manifest_sha256": identity["fixture_manifest_sha256"], "live_sha256": file_sha(args.live),
               "roles": runtime_register, "expectations_sha256": canonical(expected)}
    return receipt, expected


def admit(args, folder):
    trial, keys = bundle(args.bundle)
    receipt, expected = preflight(args, trial, keys)
    folder.mkdir(parents=True, exist_ok=False)
    write_json(folder / "expected.json", expected)
    write_json(folder / "admission.json", {**receipt, "utc": datetime.now(timezone.utc).isoformat()})


def finish(args, folder, exit_code, output):
    trial, keys = bundle(args.bundle)
    admitted = read(folder / "admission.json")
    expected = read(folder / "expected.json")
    if (admitted["trial_sha256"] != file_sha(args.bundle / "trial.json")
            or admitted["physical_trial_id"] != trial["identity"]["physical_trial_id"]
            or admitted["expectations_sha256"] != canonical(expected)):
        raise ValueError("admission or primary expectations belong to another trial")
    output.mkdir(parents=True, exist_ok=False)
    raw = folder / "generator" / "raw.json"
    failures = set()
    try:
        samples, dropped = read_points(raw, trial)
    except (OSError, KeyError, TypeError, ValueError) as err:
        failures.add(f"raw evidence rejected: {err}")
        samples, dropped = {}, 0
    ledger = output / "attempts.csv"
    with ledger.open("x", newline="") as stream:
        observation, errors = reconcile(trial, keys, samples, dropped, csv.writer(stream))
    failures.update(errors)
    if exit_code:
        failures.add(f"generator exited with status {exit_code}")
    recorded_exit = folder / "generator-exit.json"
    if recorded_exit.is_file() and read(recorded_exit) != exit_code:
        failures.add("supplied generator status differs from the recorded exit")
    try:
        resumed, final = preflight(args, trial, keys)
        for key in ("source_commit", "freeze_sha256", "roles", "live_sha256", "fixture_manifest_sha256", "expectations_sha256"):
            if resumed[key] != admitted[key]:
                failures.add(f"admission changed during this execution: {key}")
        if final != expected:
            failures.add("independent committed pages changed during the read workload")
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as err:
        failures.add(f"repeat admission or independent SQL verification failed: {err}")
    identity = {**trial["identity"], "source_commit": admitted["source_commit"], "freeze_sha256": admitted["freeze_sha256"],
                "runtime_register_sha256": canonical(admitted["roles"])}
    result = {"schema": "tweebyte.physical-trial.v1", "evidence_origin": "generator-output", "identity": identity,
              "observation": observation, "verification": "failed" if failures else "passed", "errors": sorted(failures),
              "generator_exit": exit_code, "raw_sha256": file_sha(raw) if raw.is_file() else None,
              "admission_sha256": file_sha(folder / "admission.json"), "trial_sha256": admitted["trial_sha256"],
              "expected_sha256": admitted["expectations_sha256"], "attempts_sha256": file_sha(ledger)}
    write_json(output / "receipt.json", result)
    if failures:
        raise ValueError("read trial failed verification; the physical receipt and attempt ledger were retained")


def generate_requests(prepared, tokens, trial, folder, network=None, ca_file=None):
    command = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}", "--workdir", "/bundle",
               "-e", "K6_NO_USAGE_REPORT=true"]
    for source, target in ((prepared, "/bundle"), (tokens, "/run/secrets/tokens.json"),
                           (folder / "expected.json", "/run/trial/expected.json")):
        command += ["--mount", f"type=bind,src={source.resolve(strict=True)},dst={target},readonly"]
    raw_folder = folder / "generator"
    raw_folder.mkdir()
    command += ["--mount", f"type=bind,src={raw_folder},dst=/results", "-e", "TWEEBYTE_OWNER_TOKENS=/run/secrets/tokens.json",
                "-e", "TWEEBYTE_EXPECTED=/run/trial/expected.json"]
    if ca_file:
        command += ["--mount", f"type=bind,src={ca_file.resolve(strict=True)},dst=/run/secrets/ca.pem,readonly",
                    "-e", "SSL_CERT_FILE=/run/secrets/ca.pem"]
    if network:
        command += ["--network", network]
    command += [trial["k6_image"], "run", "--no-summary", "--out", "json=/results/raw.json", SCRIPT.name]
    with (folder / "generator.log").open("x") as log:
        try:
            code = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT).returncode
        except OSError as err:
            print(err, file=log)
            code = 127
    write_json(folder / "generator-exit.json", code)
    return code


def run(args):
    trial, keys = bundle(args.bundle)
    tokens = read(args.tokens)
    if not all(isinstance(tokens.get(k["owner"]), str) and tokens[k["owner"]].strip() for k in keys):
        raise ValueError("missing token for a selected owner")
    folder = args.output_root.resolve() / trial["identity"]["physical_trial_id"]
    admit(args, folder)
    code = generate_requests(args.bundle, args.tokens, trial, folder, args.network, args.ca_file)
    finish(args, folder, code, folder / "verification")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    prep = commands.add_parser("prepare", help="generate portable inputs offline")
    prep.add_argument("--workload", choices=(PROFILE, FEED), required=True)
    for k in ("fixture", "plan", "out"):
        prep.add_argument("--" + k, type=Path, required=True)
    for k in ("gateway", "site", "block-id", "pair-id", "condition-id"):
        prep.add_argument("--" + k, required=True)
    prep.add_argument("--phase", choices=PHASES, required=True)
    prep.add_argument("--physical-id", type=UUID, required=True)
    prep.add_argument("--retry-of", type=UUID)
    for k in ("order", "key-count", *[s.replace("_", "-") for s in LOAD]):
        prep.add_argument("--" + k, type=int, required=True)
    check = commands.add_parser("admit", help="check the live host and materialize independent primary pages")
    start = commands.add_parser("run", help="admit, issue fixed-rate reads, repeat admission and export the physical receipt")
    end = commands.add_parser("finish", help="reconcile retained raw data after an interrupted verification")
    for parser in (check, start, end):
        for k in ("bundle", "fixture", "plan", "freeze", "live", "clients"):
            parser.add_argument("--" + k, type=Path, required=True)
    check.add_argument("--out", type=Path, required=True)
    start.add_argument("--tokens", type=Path, required=True)
    start.add_argument("--output-root", type=Path, required=True)
    start.add_argument("--ca-file", type=Path)
    start.add_argument("--network")
    end.add_argument("--execution", type=Path, required=True)
    end.add_argument("--generator-exit", type=int, required=True)
    end.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        if args.action == "prepare":
            prepare(args)
        elif args.action == "admit":
            admit(args, args.out)
        elif args.action == "run":
            run(args)
        else:
            finish(args, args.execution, args.generator_exit, args.out)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as err:
        cli.exit(2, f"{err}\n")


if __name__ == "__main__":
    main()
