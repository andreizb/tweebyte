"""Prepare or run native whole-website functional checks from one application revision."""
import argparse
import fcntl
import itertools
import json
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID

import database_platform
from catalog import ENGINES, HOSTS, REACTIVE_HIBERNATE, ROLES, ROOT, SOCIAL_HOSTS, has_social_target
from check_fixture import Server
from check_users import JDK
from cucumber import select_revision, source_tree
from package_matrix import bundle_key, matrix
from register import PINS, file_sha
from website_evidence import coverage


def repo_path(value):
    path = Path(value).resolve()
    return str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)


def register(revision, family, build, images, shared):
    family_hosts = [host for host in SOCIAL_HOSTS if bundle_key(host, "user") == family + "-user"]
    if not family_hosts:
        raise ValueError(f"{family}: unknown native package family")
    archive = json.loads(images.read_bytes())
    packages = json.loads((build / "package-register.json").read_bytes())["bundles"]
    if (archive["format"] != 2 or archive["host"] != family or archive["source_commit"] != revision
            or archive["jdk_image"] != JDK or archive["jdk"] != PINS["jdk"]
            or (build / "source-commit.txt").read_text().strip() != revision
            or set(archive["roles"]) != {"gateway", *ROLES}):
        raise ValueError(f"{family}: the portable images or application packages differ from the selected build")
    current = matrix(build / "bundles", [family])
    for profile in current["profiles"]:
        if has_social_target(family, profile["engine"]) and profile["package_check"] != "passed":
            raise ValueError(f"{family}/{profile['role']}/{profile['engine']}: {profile['reason']}")
    for role, record in archive["roles"].items():
        key = bundle_key(family, role)
        package = current["bundles"][key]
        if (set(record["platforms"]) != {"linux/amd64", "linux/arm64"}
                or package != packages[key] or record["app_sha256"] != package["packages"]["app.jar"]
                or record["tree_sha256"] != package["tree_sha256"]):
            raise ValueError(f"{key}: the image, application or dependency tree differs from the native package register")
        for coordinate, jar in package["shared"].items():
            identity = {field: jar[field] for field in ("version", "sha256")}
            if shared.setdefault(coordinate, identity) != identity:
                raise ValueError(f"{key}: shared dependency bytes differ for {coordinate}")
    return family_hosts


def prepare(args):
    revision = select_revision([], args.revision)
    suite = select_revision([], args.cucumber_revision or revision)
    frontend = json.loads(args.frontend.read_bytes())
    if (frontend["component"] != "frontend" or frontend["format"] != 2 or set(frontend["roles"]) != {"frontend"}
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", args.browser_image)):
        raise ValueError("the website requires a portable frontend register and an immutable browser image ID")
    sizes = {}
    for engine, value in args.database_memory:
        if engine not in ENGINES or engine in sizes or int(value) < 1:
            raise ValueError(f"invalid or repeated functional database memory setting for {engine}")
        sizes[engine] = str(int(value))
    if args.feature:
        tree = suite + ":testing/functional-equivalence/src/test/resources/features"
        features = subprocess.check_output(["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", tree], text=True).splitlines()
        if len(set(args.feature)) != len(args.feature) or any(f not in features or not f.endswith(".feature") for f in args.feature):
            raise ValueError("the selected Cucumber features include an unknown or duplicate file")
    engines = args.engines or ENGINES
    if len(set(engines)) != len(engines):
        raise ValueError("select each database engine once")
    families, cases, shared, unavailable = {}, {}, {}, []
    for family, build_name, image_name in args.family:
        if family in families:
            raise ValueError(f"duplicate package family: {family}")
        build, images = Path(build_name), Path(image_name)
        hosts = register(revision, family, build, images, shared)
        families[family] = {"build_register_sha256": file_sha(build / "package-register.json"),
                            "image_register_sha256": file_sha(images)}
        for host in hosts:
            for engine, caller in itertools.product(engines, HOSTS[host][-1]):
                name = "-".join((host, engine, caller))
                if not has_social_target(host, engine):
                    unavailable.append({"case": name, "reason": "dialect unavailable in the packaged jOOQ Open Source Edition"})
                    continue
                cmd = ["python3", "testing/phase_b/check_gateway_social.py", "--host", host, "--caller", caller, "--engine", engine,
                       "--bundles", repo_path(build / "bundles"), "--runtime-images", repo_path(images), "--frontend-images", repo_path(args.frontend),
                       "--browser-image", args.browser_image, "--observer", repo_path(args.observer), "--fixture-id", str(args.fixture_id),
                       "--check-cleanup", "--check-collections", "--check-ai-database"]
                if host in REACTIVE_HIBERNATE:
                    cmd.append("--check-fetch-plans")
                if args.require_docker_platform:
                    cmd.extend(["--require-docker-platform", args.require_docker_platform])
                if engine in sizes:
                    cmd.extend(["--database-memory-mib", sizes[engine]])
                cmd.extend(["--cucumber-revision", suite, "--cucumber", *args.feature, "--out", repo_path(args.results / name)])
                cases[name] = cmd
    manifest = {"application_commit": revision, "cucumber_commit": suite, "cucumber_tree": source_tree(suite),
                "fixture_id": str(args.fixture_id), "frontend_register_sha256": file_sha(args.frontend),
                "observer_sha256": file_sha(args.observer), "browser_image": args.browser_image, "families": families,
                "shared_dependencies": shared, "cases": cases, "unavailable": unavailable}
    if args.engines or args.require_docker_platform:
        manifest["scope"] = {"engines": list(engines)}
        if args.require_docker_platform:
            manifest["scope"]["docker_server_platform"] = args.require_docker_platform
    return manifest


def reusable(path, manifest, case):
    if not path.is_file():
        return False
    try:
        record = json.loads(path.read_bytes())
    except (UnicodeDecodeError, json.JSONDecodeError):
        # A stopped writer may leave only the start of its receipt.
        return False
    if not isinstance(record, dict) or record.get("error"):
        return False
    suite = record.get("cucumber")
    if not isinstance(suite, dict) or not suite.get("passed"):
        return False
    command = manifest["cases"][case]
    selection = command[command.index("--cucumber") + 1:command.index("--out")] or ["all"]
    memory = int(command[command.index("--database-memory-mib") + 1]) if "--database-memory-mib" in command else None
    recorded_case = "-".join((record["host"], record["engine"], record["caller_requested"]))
    if (case != recorded_case or record["cucumber"]["features"] != selection
            or record["database_memory_mib"] != Server(record["engine"], memory).memory_mib):
        raise ValueError(f"{path}: profile, selected features or database configuration differs on resume")
    helpers = record["qualification_sha256"]
    if not {"check_gateway_social.py", "cucumber.py", "fixture.py", "register.py", "ai_routes.py"} <= helpers.keys():
        raise ValueError(f"{path}: missing qualification sources on resume")
    for name, digest in helpers.items():
        if Path(name).name != name or file_sha(Path(__file__).with_name(name)) != digest:
            raise ValueError(f"{path}: qualification source {name} changed on resume")
    coverage(manifest, [path], "available")
    return True


def run_case(manifest, case, resume, *, output=None):
    required = manifest.get("scope", {}).get("docker_server_platform")
    if required:
        database_platform.require_host(required)
    command = list(manifest["cases"][case])
    target_arg = command.index("--out") + 1
    base = ROOT / command[target_arg]
    base.parent.mkdir(parents=True, exist_ok=True)
    with base.with_name("." + base.name + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        target, number = base, 1
        while target.exists():
            if not resume:
                raise ValueError(f"{target}: results already exist; select a fresh directory or --resume")
            if not target.is_dir():
                raise ValueError(f"{target}: expected an evidence directory")
            receipt = target / "receipt.json"
            if reusable(receipt, manifest, case):
                return receipt
            number += 1
            target = base.with_name(f"{base.name}-attempt-{number}")
        command[target_arg] = repo_path(target)
        subprocess.run([sys.executable, *command[1:]], cwd=ROOT, stdout=output, check=True)
        receipt = target / "receipt.json"
        if not reusable(receipt, manifest, case):
            raise ValueError(f"{target}: missing passing website receipt after qualification")
        return receipt


def run_batch(manifest, engines, resume):
    results = {}
    for name, command in sorted(manifest["cases"].items()):
        if command[command.index("--engine") + 1] not in engines:
            continue
        try:
            receipt = run_case(manifest, name, resume, output=sys.stderr)
            results[name] = {"status": "passed", "receipt": repo_path(receipt), "sha256": file_sha(receipt)}
        except (OSError, KeyError, ValueError, subprocess.SubprocessError) as err:
            results[name] = {"status": "failed", "error": str(err)}
        print(f"{name}: {results[name]['status']}", file=sys.stderr, flush=True)
    return {"application_commit": manifest["application_commit"], "cucumber_commit": manifest["cucumber_commit"],
            "fixture_id": manifest["fixture_id"], "cases": results,
            "unavailable": [row for row in manifest["unavailable"] if row["case"].rsplit("-", 2)[1] in engines]}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--family", nargs=3, action="append", required=True, metavar=("HOST", "BUILD", "OCI_REGISTER"))
    cli.add_argument("--revision", required=True, help="application revision common to the package families")
    cli.add_argument("--frontend", type=Path, required=True)
    cli.add_argument("--browser-image", required=True)
    cli.add_argument("--observer", type=Path, required=True)
    cli.add_argument("--fixture-id", type=UUID, required=True)
    cli.add_argument("--cucumber-revision", help="functional suite revision (defaults to the application revision)")
    cli.add_argument("--feature", action="append", default=[], help="select one Cucumber feature; repeat for a subset")
    cli.add_argument("--database-memory", action="append", nargs=2, default=[], metavar=("ENGINE", "MIB"))
    cli.add_argument("--engines", nargs="+", choices=ENGINES, help="restrict commands and required evidence to the selected engines")
    cli.add_argument("--require-docker-platform", choices=database_platform.PLATFORMS,
                     help="require both the Docker server and the running database to use this platform")
    cli.add_argument("--results", type=Path, required=True, help="parent of the fresh per-case result directories")
    execution = cli.add_mutually_exclusive_group()
    execution.add_argument("--case", help="run one listed functional case")
    execution.add_argument("--batch", nargs="+", choices=("all", *ENGINES), metavar="ENGINE",
                           help="run each native functional case for these engines, or all; the default only prints commands")
    cli.add_argument("--resume", action="store_true", help="recheck a passing case or retry an incomplete case in a fresh attempt directory")
    args = cli.parse_args()
    try:
        manifest = prepare(args)
        if args.resume and not (args.case or args.batch):
            cli.error("--resume needs --case or --batch")
        if args.batch:
            if len(set(args.batch)) != len(args.batch) or ("all" in args.batch and len(args.batch) != 1):
                cli.error("use --batch all or name each selected engine once")
            if args.engines and args.batch != ["all"] and not set(args.batch) <= set(args.engines):
                cli.error("the requested batch includes an engine outside the selected matrix")
            result = run_batch(manifest, ENGINES if args.batch == ["all"] else args.batch, args.resume)
            print(json.dumps(result, indent=2, sort_keys=True))
            if not result["cases"] or any(case["status"] != "passed" for case in result["cases"].values()):
                sys.exit(1)
        elif args.case is None:
            print(json.dumps(manifest, indent=2, sort_keys=True))
        elif args.case not in manifest["cases"]:
            cli.error(f"unknown or unsupported website case: {args.case}")
        else:
            receipt = run_case(manifest, args.case, args.resume)
            if args.resume:
                print(repo_path(receipt))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        cli.exit(1, str(error) + "\n")
