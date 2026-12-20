"""Verify the effective Compose configuration and fixture before starting a target. Never emit expanded credentials."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import re
import shlex
import sys

from catalog import ROLES
from fixture import stream_hash
from render import IDENTITY, PORT, ROUTING_PATH, ROUTING_XML, TLS, database_trust, identity_files, runtime


def verify_fixture(directory, engine):
    manifest = directory / "manifest.json"
    bundle = json.loads(manifest.read_text())
    if bundle["format"] not in (1, 2) or (bundle["format"] == 2 and
            not re.fullmatch(r"[a-f0-9]{64}", str(bundle.get("logical_seed_sha256", "")))):
        raise ValueError("unrecognized fixture format or missing logical seed digest")
    if bundle["engine"] != engine or set(bundle["roles"]) != set(ROLES):
        raise ValueError("fixture engine or service ownership differs from the plan")
    files = set()
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError("fixture contains a symbolic link")
        if path.is_file() and path != manifest:
            files.add(path.relative_to(directory).as_posix())
    required = {role + "/" + name + ".sql" for role in ROLES for name in ("identity", "seed", "reset", "verify")}
    if files != set(bundle["sha256"]) or not required <= files:
        raise ValueError("fixture file inventory differs from its manifest or is missing service SQL")
    for name in sorted(files):
        if stream_hash(directory / name) != bundle["sha256"][name]:
            raise ValueError("fixture digest mismatch for " + name)
    return stream_hash(manifest)


def check(model, plan, images, fixture):
    services = model["services"]
    required = {"frontend", "application-router", "redis", "vault", "vault-init", *IDENTITY,
                *(role + "-instances" for role in PORT)}
    if "external_data" in plan:
        from local_replication import check_external
        check_external(model, plan)
        required.remove("redis")
    if required - services.keys():
        raise ValueError("inactive required services: " + ", ".join(sorted(required - services.keys())))
    pinned = {**images["infrastructure"], "frontend": images["frontend"], "application-router": images["router"],
              **{role + "-instances": images[role] for role in PORT}}
    for name, service in services.items():
        if "build" in service or service["image"] != pinned.get(name):
            raise ValueError("active service differs from its frozen image: " + name)
    numbers = plan["per_instance"]
    routed_pools = plan.get("read_routing") == "eligible" or plan.get("postgresql_replication_ack") == "remote_apply"
    if routed_pools:
        config = model.get("configs", {}).get("postgresql-read-routing", {})
        if not config.get("file") or stream_hash(Path(config["file"])) != stream_hash(ROUTING_XML):
            raise ValueError("the read-routing configuration differs from the versioned Spring configuration")
    for role in PORT:
        service = services[role + "-instances"]
        if (service["deploy"]["replicas"] != plan["instances_per_role"]
                or Decimal(str(service["cpus"])) * 1000 != numbers["millicpu"]
                or int(service["mem_limit"]) != numbers["memory_mib"] * 1024**2):
            raise ValueError(role + " instance count or resource limits differ from the plan")
        if not re.fullmatch(r"[1-9][0-9]*:[1-9][0-9]*", service["user"]):
            raise ValueError(role + " requires a non-root numeric UID:GID to read its mounted keystore")
        targets = {v["target"]: v for v in service["volumes"]}
        trust = database_trust(plan, role)
        paths = {TLS + "/" + name for name in identity_files(role)}
        if trust:
            paths.add(trust)
        for path in paths:
            mount = targets.get(path)
            if not mount or mount["type"] != "bind" or not mount["read_only"]:
                raise ValueError(role + " requires read-only TLS material at " + path)
        env = service["environment"]
        settings = json.loads(env["SPRING_APPLICATION_JSON"])
        if any(settings.get(k) != v for k, v in runtime(plan, role).items()):
            raise ValueError(role + " effective Spring configuration differs from the plan")
        options = shlex.split(env["JAVA_TOOL_OPTIONS"])
        for flag, value in (("-Xmx", f"{numbers['heap_mib']}m"), ("-Dreactor.netty.ioWorkerCount=", str(numbers["workers"]))):
            if [opt for opt in options if opt.startswith(flag)] != [flag + value]:
                raise ValueError(role + " has a missing or conflicting JVM budget for " + flag)
        if role in ROLES:
            if routed_pools:
                mounts = [c.get("source") for c in service.get("configs", []) if c.get("target") == ROUTING_PATH]
                if mounts != ["postgresql-read-routing"]:
                    raise ValueError(role + " lacks its unique PostgreSQL read-routing configuration")
            mount = targets["/etc/tweebyte/migrations"]
            if not mount["read_only"] or Path(mount["source"]).resolve() != (fixture / role / "migration").resolve():
                raise ValueError(role + " uses a different migration directory")
    return {"engine": plan["engine"], "host": plan["host"], "instances_per_role": plan["instances_per_role"],
            "fixture_manifest_sha256": verify_fixture(fixture, plan["engine"]), "active_services": sorted(services),
            **({"read_routing_config_sha256": stream_hash(ROUTING_XML)} if routed_pools else {})}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "images", "fixture"):
        cli.add_argument("--" + name, required=True, type=Path)
    args = cli.parse_args()
    try:
        result = check(json.load(sys.stdin), json.loads(args.plan.read_text()), json.loads(args.images.read_text()), args.fixture)
    except (OSError, KeyError, TypeError, ValueError) as err:
        cli.exit(2, f"Target check failed: {err}\n")
    print(json.dumps(result, sort_keys=True))
