"""Register the produced service bundles and identify engine-specific missing dependencies."""
import argparse
import json
from pathlib import Path
import sys

from catalog import BLOCKING, ENGINES, JOOQ_ENGINES, ROLES
from register import file_sha, packaged, verify_contents

NONBLOCKING = ("spring-r2dbc", "jooq", "hibernate-stage", "hibernate-mutiny", "micronaut")


def bundle_key(host, role):
    if host in BLOCKING:
        return "spring-jpa-" + role
    if role == "gateway":
        return "spring-r2dbc-gateway"
    return ("hibernate-stage" if host == "hibernate-mutiny" else host) + "-" + role


def matrix(directory, hosts=BLOCKING + NONBLOCKING):
    rows, bundles, contents = [], {}, {}
    for host in hosts:
        for role in ("gateway", *ROLES):
            key = bundle_key(host, role)
            root = directory / key
            artifact = root if (root / "lib").is_dir() or (root / "quarkus-run.jar").is_file() else root / "app.jar"
            tree = root / "runtime-tree.json"
            if not tree.is_file() or not artifact.exists():
                raise ValueError("missing bundle " + key)
            if key not in bundles:
                contents[key] = packaged(artifact)
                bundles[key] = {"artifact": artifact.relative_to(directory).as_posix(), "tree_sha256": file_sha(tree)}
            for engine in ENGINES:
                row = {"role": role, "host": host, "engine": engine, "bundle": key}
                if host == "jooq" and role in ROLES:
                    row["application_dialect"] = ("supported" if engine in JOOQ_ENGINES
                                                  else "unavailable in the packaged jOOQ Open Source Edition")
                try:
                    result = verify_contents(*contents[key], tree, host, engine, role)
                    row["package_check"] = "passed"
                    if "shared" not in bundles[key]:
                        for field in ("shared", "packages", "libraries"):
                            bundles[key][field] = result[field]
                except ValueError as error:
                    row.update(package_check="blocked", reason=str(error))
                rows.append(row)
    return {"bundles": bundles, "profiles": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundles", type=Path, required=True)
    parser.add_argument("--host", action="append", choices=BLOCKING + NONBLOCKING)
    parser.add_argument("--require-supported", action="store_true", help="fail if any applicable package profile is blocked")
    args = parser.parse_args()
    result = matrix(args.bundles, args.host or BLOCKING + NONBLOCKING)
    print(json.dumps(result, indent=2, sort_keys=True))
    if args.require_supported:
        failures = [r for r in result["profiles"] if r["package_check"] != "passed"
                    and not (r["host"] == "jooq" and r["engine"] not in JOOQ_ENGINES)]
        for row in failures:
            print(f"{row['host']}/{row['role']}/{row['engine']}: {row['reason']}", file=sys.stderr)
        if failures:
            sys.exit(1)
