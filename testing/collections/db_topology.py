#!/usr/bin/env python3
"""Prepare equally budgeted, private Collections service and router configurations for one database engine."""
import argparse
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory

from portable import TYPES
from replicas import address, nginx
from target import ROOT, positive, write_json

LAYOUTS = {"single": ("single-primary", "primary-only"),
           "passive": ("primary-standby", "primary-only"),
           "read": ("primary-standby", "controlled")}
POLICIES = tuple(LAYOUTS)


def axes(policy, count):
    topology, reads = LAYOUTS[policy]
    return {"applications": count, "databaseTopology": topology, "readPolicy": reads}


def selected_cases(args):
    topology = getattr(args, "database_topology", None)
    reads = getattr(args, "read_policy", None)
    counts = getattr(args, "applications", None) or (1, 2)
    selected = [(policy, count) for policy, (layout, route) in LAYOUTS.items()
                if topology in (None, layout) and reads in (None, route) for count in dict.fromkeys(counts)]
    if not selected:
        raise ValueError("controlled standby reads require a primary-standby database")
    return selected


def budget(total, count, routed):
    if any(value % count for value in total.values()):
        raise ValueError("the application count must divide every aggregate budget")
    per = {key: value // count for key, value in total.items()}
    if not 0 < per["heapMiB"] < per["memoryMiB"]:
        raise ValueError("leave space for JVM non-heap memory")
    if routed and per["connections"] % 2:
        raise ValueError("choose a pool divisible between both persistence units on every app")
    per["readerPool"] = per["connections"] // 2 if routed else 0
    per["writerPool"] = per["connections"] - per["readerPool"]
    return per


def member_files(case, name):
    host, port = case["members"][name].split(":")
    per = case["perReplica"]
    settings = {
        "COLLECTION_ENGINE":case["engine"], "SERVICE_PRIVATE_IP":host, "COLLECTION_PORT":port,
        "COLLECTION_POOL_SIZE":per["writerPool"], "COLLECTION_STORAGE_PROBE":"true",
        "COLLECTION_JAVA_OPTIONS":f"-Xms{per['heapMiB']}m -Xmx{per['heapMiB']}m -XX:ActiveProcessorCount={per['cpus']}",
        "REPLICA_CPUS":per["cpus"], "REPLICA_MEMORY_MIB":per["memoryMiB"],
    }
    compose = ["docker","compose","--project-directory",".","-p",
               f"twcoll-{case['engine']}-{case['stack']}-{case['policy']}-{len(case['members'])}-{name}",
               "-f","deployment/collections/portable.yml"]
    if case["policy"] == "read":
        settings["COLLECTION_READER_POOL"] = per["readerPool"]
        compose += ["-f","deployment/collections/portable-reader.yml"]
    if case["stack"] in ("jpa","loom"):
        settings["COLLECTION_THREADS"] = "virtual" if case["stack"] == "loom" else "platform"
        settings["COLLECTION_PLATFORM_THREADS"] = per["writerPool"]
        settings["COLLECTION_UUID_TYPE"] = "BINARY" if case["engine"] in ("mysql","mariadb","oracle") else "UUID"
        compose += ["-f","deployment/collections/portable-jpa.yml"]
    if case["stack"] == "spring":
        compose += ["-f","deployment/collections/portable-r2dbc.yml"]
    compose += ["-f","deployment/collections/replica-limits.yml"]
    exports = "".join(f"export {key}={shlex.quote(str(value))}\n" for key,value in settings.items())
    cmd = shlex.join(compose)
    return ("#!/bin/sh\nset -eu\n"+exports+'case "${1:-}" in\n'
            "  up) exec "+cmd+" up -d --build ;;\n"
            "  down) exec "+cmd+" down ;;\n"
            "  config) exec "+cmd+" config --quiet ;;\n"
            "  *) echo 'choose up, down or config' >&2; exit 2 ;;\nesac\n")


def prepare(args):
    addresses = [args.listen, *args.backend]
    selected = selected_cases(args)
    if len(set(addresses)) != len(addresses) or not max(count for _, count in selected) <= len(args.backend) <= 2:
        raise ValueError("supply distinct router and application endpoints for the selected application counts")
    totals = {"cpus":args.total_cpus, "memoryMiB":args.total_memory_mib,
              "heapMiB":args.total_heap_mib, "connections":args.total_pool}
    source = subprocess.check_output(["git","rev-parse","HEAD"], cwd=ROOT, text=True).strip()
    if args.out.exists():
        raise FileExistsError(args.out)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=args.out.parent) as temp:
        cases = Path(temp)/"cases"
        for policy, count in selected:
            directory = cases/f"{policy}-{count}"
            directory.mkdir(parents=True)
            case = {"format":2, "source":source, "engine":args.engine, "stack":args.stack,
                    "listen":args.listen, "policy":policy, "total":totals, **axes(policy, count),
                    "perReplica":budget(totals,count,policy=="read"),
                    "members":{f"r{i+1}":addr for i,addr in enumerate(args.backend[:count])}}
            write_json(directory/"case.json",case)
            (directory/"nginx.conf").write_text(nginx(case))
            for member in case["members"]:
                (directory/(member+".sh")).write_text(member_files(case,member))
        cases.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine",choices=TYPES,required=True)
    parser.add_argument("--stack",choices=("quarkus-orm","jpa","loom","spring"),default="quarkus-orm")
    parser.add_argument("--applications", type=int, nargs="+", choices=(1, 2))
    parser.add_argument("--database-topology", choices=("single-primary", "primary-standby"))
    parser.add_argument("--read-policy", choices=("primary-only", "controlled"))
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--listen",type=address,required=True)
    parser.add_argument("--backend",type=address,nargs="+",required=True)
    for name in ("cpus","memory-mib","heap-mib","pool"):
        parser.add_argument("--total-"+name,type=positive,required=True)
    args = parser.parse_args()
    os.umask(0o077)
    prepare(args)


if __name__ == "__main__":
    main()
