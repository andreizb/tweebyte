"""Prepare, admit and reconcile a revision-checked Tweebyte gateway edit trial."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from hashlib import sha256
from itertools import groupby
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID

from admission import admission, file_ref
from check_target import verify_fixture
from edit_graph import verify_graphs
from fixture import initial_tweet_content, uuid_text
from db_client import execute
from jmeter_runtime import TOOLS
from register import file_sha
from trial_register import quantiles

HERE = Path(__file__).resolve().parent
WORKLOAD = "conditional-tweet-edit"
PHASES = ("functional", "warmup", "pilot", "measurement")


def canonical(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def write_json(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def selected_keys(fixture, owners, count):
    if not 1 <= count <= owners:
        raise ValueError("the number of edit keys must fit the seeded owner cohort")
    keys = []
    with (fixture / "inputs/updates.csv").open(newline="") as stream:
        rows = groupby(csv.DictReader(stream), lambda row: (row["user_id"], row["tweet_id"]))
        for n in range(1, count + 1):
            owner, tweet = uuid_text(1, n), uuid_text(6, n)
            pair, group = next(rows, (None, ()))
            edits = [row["content"] for row in group]
            if pair != (owner, tweet) or not edits or not all(edits):
                raise ValueError("the update cohort differs from the seeded owners and tweets")
            keys.append({"owner": owner, "tweet": tweet, "initial": initial_tweet_content(n, owners), "edits": edits})
    return keys


def plan_identity(plan):
    return {"engine": plan["engine"], "host": plan["host"], "api": plan["api"], "caller": plan["caller"],
            "executor": plan["executor"], "arm": plan["arm"], "platform": plan.get("quarkus_platform", ""),
            "instances": plan["instances_per_role"], "db_topology": plan["database_topology"], "read_routing": plan["read_routing"],
            **({"postgresql_replication_ack": plan["postgresql_replication_ack"]} if plan.get("postgresql_replication_ack") else {}),
            "requested_isolation": plan["isolation"]["requested"], "effective_isolation": plan["isolation"]["expected_effective"],
            "aggregate_budget_sha256": canonical(plan["aggregate_budget_per_role"])}


def fixture_identity(manifest, keys):
    fields = [manifest["fixture_id"], manifest["scale"], manifest["owners"], manifest["writers"], keys]
    if manifest["format"] == 2:
        fields.append(manifest["logical_seed_sha256"])
    return canonical(fields)


def schedule_identity(load, count):
    return canonical([WORKLOAD, 1, count, load, file_sha(HERE / "conditional_edit.js")])


def prepare(args):
    plan = json.loads(args.plan.read_text())
    manifest_hash = verify_fixture(args.fixture, plan["engine"])
    manifest = json.loads((args.fixture / "manifest.json").read_text())
    url = urlsplit(args.gateway)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("supply the gateway base address without credentials, query or fragment")
    load = {name: getattr(args, name) for name in ("rate_per_second", "seconds", "contenders", "preallocated_vus",
                                                   "max_vus", "timeout_seconds", "drain_seconds")}
    if any(type(n) is not int or n <= 0 for n in load.values()) or args.max_vus < args.preallocated_vus:
        raise ValueError("rate, durations, contenders and VUs must be positive with max VUs at least preallocated VUs")
    offered = args.rate_per_second * args.seconds
    if offered > 2**53 - 1 or offered < args.key_count or args.drain_seconds < args.timeout_seconds or args.order < 1:
        raise ValueError("schedule must visit every key, use safe integer ordinals and allow outstanding requests to drain")
    keys = selected_keys(args.fixture, manifest["owners"], args.key_count)
    physical = str(UUID(str(args.physical_id)))
    identity = {"physical_trial_id": physical, "phase": args.phase, "site": args.site, "block_id": args.block_id,
                "pair_id": args.pair_id, "condition_id": args.condition_id, "order_in_pair": args.order,
                "retry_of": str(args.retry_of) if args.retry_of else "", "workload": WORKLOAD, **plan_identity(plan),
                "fixture_id": str(UUID(manifest["fixture_id"])), "fixture_manifest_sha256": manifest_hash,
                "logical_fixture_sha256": fixture_identity(manifest, keys), "key_count": len(keys), **load,
                "offered_schedule_sha256": schedule_identity(load, len(keys))}
    if any(not isinstance(identity[k], str) or not identity[k].strip() for k in ("site", "block_id", "pair_id", "condition_id")):
        raise ValueError("site, block, pair and condition identifiers must be nonempty")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        raise FileExistsError(args.out)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        stage = Path(tmp) / "bundle"
        stage.mkdir()
        write_json(stage / "keys.json", keys)
        shutil.copyfile(HERE / "conditional_edit.js", stage / "conditional_edit.js")
        trial = {"format": 1, "identity": identity, "physical_trial_id": physical, "gateway": args.gateway.rstrip("/"),
                 "load": load, "key_count": len(keys), "offered": offered, "k6_image": TOOLS["k6_image"],
                 "keys_sha256": file_sha(stage / "keys.json"), "plan_sha256": file_sha(args.plan),
                 "script_sha256": file_sha(stage / "conditional_edit.js")}
        write_json(stage / "trial.json", trial)
        stage.rename(args.out)


def read_bundle(folder):
    trial = json.loads((folder / "trial.json").read_text())
    keys = json.loads((folder / "keys.json").read_text())
    if (trial["format"] != 1 or trial["identity"]["workload"] != WORKLOAD
            or trial["physical_trial_id"] != trial["identity"]["physical_trial_id"]
            or not keys or len(keys) != trial["key_count"] or trial["identity"]["key_count"] != len(keys)
            or any(trial["identity"].get(k) != v for k, v in trial["load"].items())
            or trial["offered"] != trial["load"]["rate_per_second"] * trial["load"]["seconds"]
            or schedule_identity(trial["load"], len(keys)) != trial["identity"]["offered_schedule_sha256"]
            or file_sha(folder / "keys.json") != trial["keys_sha256"]
            or file_sha(folder / "conditional_edit.js") != trial["script_sha256"]
            or trial["script_sha256"] != file_sha(HERE / "conditional_edit.js") or trial["k6_image"] != TOOLS["k6_image"]):
        raise ValueError("prepared edit trial input, generator or workload identity changed")
    return trial, keys


def baseline(keys):
    return [(key["owner"], key["tweet"], 0, key["initial"]) for key in keys]


def offer(keys, contenders, ordinal):
    wave, position = divmod(ordinal, len(keys))
    revision, contender = divmod(wave, contenders)
    key = keys[position]
    content = f"{key['edits'][revision % len(key['edits'])]} #choice{contender} edit {ordinal}"
    return position, revision, content


def admit(args):
    trial, keys = read_bundle(args.bundle)
    plan, freeze, live = (json.loads(p.read_text()) for p in (args.plan, args.freeze, args.live))
    if file_sha(args.plan) != trial["plan_sha256"] or verify_fixture(args.fixture, plan["engine"]) != trial["identity"]["fixture_manifest_sha256"]:
        raise ValueError("plan or seeded dataset differs from preparation")
    manifest = json.loads((args.fixture / "manifest.json").read_text())
    if (trial["identity"].get("postgresql_replication_ack") != plan.get("postgresql_replication_ack")
            or any(trial["identity"].get(k) != v for k, v in plan_identity(plan).items())
            or trial["identity"]["fixture_id"] != manifest["fixture_id"] or keys != selected_keys(args.fixture, manifest["owners"], len(keys))
            or trial["identity"]["logical_fixture_sha256"] != fixture_identity(manifest, keys)):
        raise ValueError("trial condition, selected keys or logical fixture differs from preparation")
    root = args.live.resolve().parent
    admitted = admission(root, plan, freeze, live, fixture_id=manifest["fixture_id"])
    count = verify_graphs(plan["engine"], trial["identity"]["fixture_id"], baseline(keys), lambda sql: execute(plan["engine"], sql))
    loaded = {}
    for role, files in live["roles"].items():
        runtime = json.loads(file_ref(root, files["runtime"]).read_text())
        loaded[role] = {"packages": freeze["roles"][role]["packages"], "tree_sha256": freeze["roles"][role]["tree_sha256"],
                        "jdk": runtime["jdk"], "libraries": runtime.get("loaded", {}),
                        "database": runtime.get("server", {})}
    write_json(args.out, {**admitted, "physical_trial_id": trial["physical_trial_id"], "phase": trial["identity"]["phase"],
                          "trial_sha256": file_sha(args.bundle / "trial.json"), "live_sha256": file_sha(args.live),
                          "roles": loaded, "initial_graphs": count, "utc": datetime.now(timezone.utc).isoformat()})


def read_samples(raw, trial):
    samples = {}
    dropped = requests = 0
    with raw.open() as stream:
        for line in stream:
            obj = json.loads(line)
            metric = obj.get("metric")
            if obj.get("type") != "Point" or metric not in ("http_req_duration", "http_reqs", "dropped_iterations"):
                continue
            data = obj["data"]
            tags = data["tags"]
            if tags.get("physical_trial_id") != trial["physical_trial_id"] or tags.get("scenario") != "edits":
                raise ValueError("raw file contains another physical execution or scenario")
            value = data["value"]
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
                raise ValueError("invalid raw duration or count")
            if metric == "dropped_iterations":
                if int(value) != value:
                    raise ValueError("invalid dropped iteration count")
                dropped += int(value)
                continue
            if tags.get("name") != WORKLOAD or tags.get("method") != "PUT":
                raise ValueError("setup, redirects or unrelated HTTP calls entered the measurement file")
            if metric == "http_reqs":
                if int(value) != value:
                    raise ValueError("invalid HTTP request count")
                requests += int(value)
                continue
            ordinal = int(data["metadata"]["edit_attempt"])
            if ordinal < 0 or ordinal >= trial["offered"] or ordinal in samples:
                raise ValueError("duplicate or out-of-range edit attempt")
            samples[ordinal] = (int(tags["status"]), value, data["time"], tags.get("error_code", ""))
    return samples, dropped, requests


def reconcile(trial, keys, samples, dropped, requests, ledger):
    winners = [{} for key in keys]
    latency = {"commit": [], "conflict": [], "other": []}
    codes = Counter()
    errors = set()
    contenders = trial["load"]["contenders"]
    ledger.writerow(("attempt", "owner", "tweet", "expected_revision", "status", "duration_ms", "completed_at", "error_code"))
    for ordinal in sorted(samples):
        status, duration, completed, error_code = samples[ordinal]
        index, revision, content = offer(keys, contenders, ordinal)
        key = keys[index]
        ledger.writerow((ordinal, key["owner"], key["tweet"], revision, status, duration, completed, error_code))
        codes[status] += 1
        outcome = "commit" if status == 200 else "conflict" if status == 409 else "other"
        latency[outcome].append(duration)
        if status == 200:
            if revision in winners[index]:
                errors.add("multiple HTTP successes for the same tweet revision")
            winners[index][revision] = content
    missing = trial["offered"] - len(samples)
    if missing or dropped or requests != len(samples) or latency["other"]:
        errors.add("incomplete offers, dropped arrivals, HTTP errors or unmatched request counts")
    states = baseline(keys)
    for n, versions in enumerate(winners):
        expected = 1 + (trial["offered"] - 1 - n) // (len(keys) * contenders)
        if (len(versions) != expected or any(rev != i for i, rev in enumerate(sorted(versions)))):
            errors.add("one or more offered revision groups lack exactly one committed edit")
        if versions:
            last = max(versions)
            states[n] = (keys[n]["owner"], keys[n]["tweet"], last + 1, versions[last])
    observation = {"offered": trial["offered"], "started": requests, "commits": codes[200], "conflicts": codes[409],
                   "other": len(latency["other"]), "dropped": dropped, "missing_samples": missing, "status_counts": dict(codes),
                   "request_latency_ms": {name: quantiles(values) for name, values in latency.items()}}
    return states, observation, errors


def finish(args):
    trial, keys = read_bundle(args.bundle)
    admitted = json.loads(args.admission.read_text())
    if (admitted["physical_trial_id"] != trial["physical_trial_id"] or admitted["trial_sha256"] != file_sha(args.bundle / "trial.json")
            or admitted["initial_graphs"] != len(keys) or admitted["phase"] != trial["identity"]["phase"]):
        raise ValueError("admission and measured execution do not match")
    args.out.mkdir(parents=True, exist_ok=False)
    parse_error = None
    try:
        samples, dropped, requests = read_samples(args.raw, trial)
    except (OSError, KeyError, TypeError, ValueError) as err:
        parse_error = f"raw k6 data rejected: {err}"
        samples, dropped, requests = {}, 0, 0
    attempts = args.out / "attempts.csv"
    with attempts.open("x", newline="") as out:
        states, observation, errors = reconcile(trial, keys, samples, dropped, requests, csv.writer(out))
    if parse_error:
        errors.add(parse_error)
    if args.generator_exit != 0:
        errors.add(f"k6 exited with status {args.generator_exit}")
    try:
        engine = trial["identity"]["engine"]
        verified = verify_graphs(engine, trial["identity"]["fixture_id"], states, lambda sql: execute(engine, sql))
    except (OSError, ValueError, RuntimeError) as err:
        verified = 0
        errors.add(str(err))
    except subprocess.CalledProcessError:
        verified = 0
        errors.add("independent vendor SQL client failed")
    receipt = {"schema": "tweebyte.physical-trial.v1", "evidence_origin": "generator-output",
               "identity": {**trial["identity"], "source_commit": admitted["source_commit"], "freeze_sha256": admitted["freeze_sha256"],
                            "runtime_register_sha256": canonical(admitted["roles"])},
               "observation": observation, "verification": "failed" if errors else "passed", "errors": sorted(errors),
               "verified_graphs": verified, "raw_sha256": file_sha(args.raw) if args.raw.is_file() else None,
               "generator_exit": args.generator_exit, "attempts_sha256": file_sha(attempts),
               "admission_sha256": file_sha(args.admission), "trial_sha256": admitted["trial_sha256"]}
    write_json(args.out / "receipt.json", receipt)
    if errors:
        raise ValueError("trial failed verification; the attempt ledger and receipt are retained")


def run(args):
    trial, keys = read_bundle(args.bundle)
    tokens = json.loads(args.tokens.read_text())
    if not all(isinstance(tokens.get(k["owner"]), str) and tokens[k["owner"]].strip() for k in keys):
        raise ValueError("missing a token for a selected owner")
    folder = args.output_root.resolve() / trial["physical_trial_id"]
    folder.mkdir(parents=True, exist_ok=False)
    args.out = folder / "admission.json"
    admit(args)
    cmd = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}", "--workdir", "/bundle",
           "--mount", f"type=bind,src={args.bundle.resolve()},dst=/bundle,readonly",
           "--mount", f"type=bind,src={args.tokens.resolve()},dst=/run/secrets/tokens.json,readonly",
           "--mount", f"type=bind,src={folder},dst=/results", "-e", "TWEEBYTE_OWNER_TOKENS=/run/secrets/tokens.json"]
    if args.network:
        cmd += ["--network", args.network]
    if args.ca_file:
        cmd += ["--mount", f"type=bind,src={args.ca_file.resolve(strict=True)},dst=/run/secrets/ca.pem,readonly",
                "-e", "SSL_CERT_FILE=/run/secrets/ca.pem"]
    cmd += [trial["k6_image"], "run", "--no-summary", "--out", "json=/results/raw.json", "conditional_edit.js"]
    with (folder / "generator.log").open("x") as log:
        status = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode
    finish(SimpleNamespace(bundle=args.bundle, admission=args.out, raw=folder / "raw.json",
                           out=folder / "verification", generator_exit=status))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    prep = commands.add_parser("prepare", help="generate portable inputs without starting applications or sending requests")
    for name in ("fixture", "plan", "out"):
        prep.add_argument("--" + name, type=Path, required=True)
    prep.add_argument("--gateway", required=True)
    prep.add_argument("--physical-id", type=UUID, required=True)
    prep.add_argument("--phase", choices=PHASES, required=True)
    prep.add_argument("--order", type=int, required=True, help="physical execution position in the paired block")
    prep.add_argument("--retry-of", type=UUID, help="physical ID of the earlier attempt, when retrying")
    for name in ("site", "block-id", "pair-id", "condition-id"):
        prep.add_argument("--" + name, required=True)
    for name in ("rate-per-second", "seconds", "key-count", "contenders", "preallocated-vus", "max-vus"):
        prep.add_argument("--" + name, required=True, type=int)
    prep.add_argument("--timeout-seconds", type=int, default=30)
    prep.add_argument("--drain-seconds", type=int, default=30)
    check = commands.add_parser("admit", help="verify the frozen packages, live host and initial primary rows")
    launch = commands.add_parser("run", help="admit the physical execution, run k6, then reconcile final primary rows")
    for parser in (check, launch):
        for name in ("bundle", "fixture", "plan", "freeze", "live"):
            parser.add_argument("--" + name, type=Path, required=True)
    check.add_argument("--out", type=Path, required=True)
    launch.add_argument("--output-root", type=Path, required=True)
    launch.add_argument("--tokens", type=Path, required=True, help="external JSON map from fixture owner UUID to bearer token")
    launch.add_argument("--ca-file", type=Path, help="PEM trust anchors for the HTTPS gateway")
    launch.add_argument("--network", help="Docker network from which the configured gateway is reachable")
    end = commands.add_parser("finish", help="reconcile a retained raw file after the generator exits")
    for name in ("bundle", "admission", "raw", "out"):
        end.add_argument("--" + name, type=Path, required=True)
    end.add_argument("--generator-exit", type=int, required=True)
    args = cli.parse_args()
    try:
        {"prepare": prepare, "admit": admit, "run": run, "finish": finish}[args.action](args)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as err:
        cli.exit(2, f"{err}\n")


if __name__ == "__main__":
    main()
