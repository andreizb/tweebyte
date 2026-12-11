"""Verify a generated workload bundle and load its plans with JMeter and k6 without sending requests."""
import argparse
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

from catalog import ROOT, workloads
from check_users import JDK
from jmeter_runtime import TOOLS, verify_driver
from register import file_sha

K6 = TOOLS["k6_image"]


def verified_cases(root):
    root = root.resolve()
    index = json.loads((root / "workloads.json").read_bytes())
    catalog = {row["id"]: row for row in workloads()}
    if index.get("format") != 1 or set(index["cases"]) != set(catalog):
        raise ValueError("the bundle must contain one descriptor for every registered workload")
    configs = {}
    for name, spec in catalog.items():
        folder = root / name
        descriptor = folder / "workload.json"
        if file_sha(descriptor) != index["cases"][name]:
            raise ValueError(f"{name}: workload descriptor digest mismatch")
        cfg = json.loads(descriptor.read_bytes())
        if (cfg["workload"] != name or cfg["source"] != spec["entry"] or cfg["tool"] != spec["tool"]
                or cfg["engine"] != index["engine"] or cfg["fixture_id"] != index["fixture_id"]
                or cfg["entry_sha256"] != file_sha(ROOT / spec["entry"])):
            raise ValueError(f"{name}: workload source or fixture identity mismatch")
        entry = "plan.jmx" if spec["tool"] == "jmeter" else "script.js"
        expected = cfg["plan_sha256"] if spec["tool"] == "jmeter" else cfg["entry_sha256"]
        if cfg["files_sha256"].get(entry) != expected:
            raise ValueError(f"{name}: generated entry digest mismatch")
        for relative, digest in cfg["files_sha256"].items():
            path = (folder / relative).resolve()
            if Path(relative).is_absolute() or not path.is_relative_to(root) or file_sha(path) != digest:
                raise ValueError(f"{name}: bundle file digest mismatch for {relative}")
        configs[name] = cfg
    return index, configs


def checked(args):
    p = subprocess.run(args, text=True, capture_output=True)
    if p.returncode:
        raise ValueError((p.stderr + "\n" + p.stdout).strip()[-6000:])
    return p.stdout


def inspect(root, jmeter, output):
    root = root.resolve()
    if output.exists():
        raise FileExistsError(output)
    index, configs = verified_cases(root)
    driver_digest = verify_driver(jmeter)
    output.parent.mkdir(parents=True, exist_ok=True)
    docker = ["docker", "run", "--rm", "--network", "none", "--hostname", "localhost", "--read-only", "--tmpfs", "/tmp",
              "--mount", f"type=bind,src={root},dst=/bundle,readonly"]
    checks = {}
    source = Path(__file__).with_name("InspectJmeter.java").resolve()
    jmx = [n for n, cfg in configs.items() if cfg["tool"] == "jmeter"]
    logs = checked([*docker, "--mount", f"type=bind,src={jmeter.resolve()},dst=/jmeter,readonly", "--mount",
                    f"type=bind,src={source},dst=/InspectJmeter.java,readonly", "--workdir", "/tmp",
                    JDK, "java", "-cp", "/jmeter/lib/*:/jmeter/lib/ext/*", "/InspectJmeter.java", "/jmeter",
                    *("/bundle/" + n for n in jmx)])
    for line in logs.splitlines():
        if line.startswith("TWEEBYTE_INSPECT "):
            result = json.loads(line.removeprefix("TWEEBYTE_INSPECT "))
            name = result.pop("workload")
            if name in checks or result["jmeter"] != TOOLS["jmeter"] or result["groovy"] != TOOLS["groovy"]:
                raise ValueError(f"duplicate result or unexpected JMeter or Groovy version for {name}")
            prefix = urlsplit(configs[name]["request_base"]).path + "/"
            if not result["path"].startswith(prefix) or (name == "dbwrite-light-follow-create" and result["follow_pairs_checked"] != 2):
                raise ValueError(f"{name}: sampler route or follow cohort did not match the target")
            checks[name] = result
    if set(checks) != set(jmx):
        raise ValueError("JMeter did not parse every generated plan")
    version = checked([*docker, K6, "version"]).strip()
    for name, cfg in configs.items():
        if cfg["tool"] == "k6":
            flags = [arg for key, value in cfg["environment"].items() for arg in ("--env", f"{key}={value}")]
            opts = json.loads(checked([*docker, "--workdir", "/bundle/" + name, K6, "inspect",
                                       "--execution-requirements", *flags, "script.js"]))
            executors = {k: v["executor"] for k, v in opts.get("scenarios", {}).items()}
            if name.startswith("collections-"):
                expected = {"work": "constant-arrival-rate"}
            elif name.startswith("ai-"):
                expected = {"warmup": "ramping-arrival-rate", "main": "constant-arrival-rate"}
            else:
                expected = {"warmup": "constant-vus", "main": "constant-vus"}
            if executors != expected:
                raise ValueError(f"{name}: k6 loaded an unexpected set of execution phases: {executors}")
            checks[name] = {"scenarios": opts["scenarios"], "k6": version}
    record = {"check": "offline plan loading", "workload_requests": 0, "engine": index["engine"],
              "fixture_id": index["fixture_id"], "fixture_manifest_sha256": index["fixture_manifest_sha256"],
              "workloads_sha256": file_sha(root / "workloads.json"), "jdk_image": JDK, "k6_image": K6,
              "jmeter_distribution_sha256": driver_digest, "jmeter_inspector_sha256": file_sha(source), "cases": checks}
    with output.open("x") as stream:
        json.dump(record, stream, indent=2, sort_keys=True)
        stream.write("\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--launchers", type=Path, required=True)
    cli.add_argument("--jmeter-home", type=Path, required=True, help="the distribution assembled by jmeter_runtime.py")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        inspect(args.launchers, args.jmeter_home, args.out)
    except (OSError, ValueError, KeyError) as err:
        cli.error(str(err))
