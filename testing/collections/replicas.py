#!/usr/bin/env python3
"""Prepare matched single- and dual-instance Collections fixtures and verify routed work."""
import argparse
from collections import Counter
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory

from replica_probe import check_peers
from target import ROOT, STACKS, positive, write_json


def address(raw):
    try:
        ip_text, port_text = raw.split(":")
        ip = ipaddress.IPv4Address(ip_text)
        port = int(port_text)
        if not (ip.is_loopback or ip in ipaddress.ip_network("10.0.0.0/8") or
                ip in ipaddress.ip_network("172.16.0.0/12") or ip in ipaddress.ip_network("192.168.0.0/16")):
            raise ValueError()
        if not 1 <= port <= 65535:
            raise ValueError()
        return f"{ip}:{port}"
    except ValueError:
        raise argparse.ArgumentTypeError("choose a private IPv4 address and TCP port") from None


def nginx(case):
    members = case["members"]
    servers = "\n".join(f"        server {addr} max_fails=0;" for addr in members.values())
    names = "\n".join(f"        {addr} {name};" for name, addr in members.items())
    # One upstream zone shares the round-robin state between nginx workers.
    return """worker_processes 1;
error_log stderr;
pid router.pid;
events { worker_connections 4096; }
http {
    client_body_temp_path body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    uwsgi_temp_path uwsgi;
    scgi_temp_path scgi;
    map $upstream_addr $replica {
        default unknown;
%s
    }
    log_format replicas escape=json '{"window":"$http_x_tweebyte_window","replica":"$replica",'
        '"method":"$request_method","readPreference":"$http_x_tweebyte_read_preference",'
        '"status":$status,"seconds":$request_time,"upstream":"$upstream_response_time"}';
    access_log requests.ndjson replicas;
    upstream api {
        zone api 64k;
%s
        keepalive 32;
    }
    server {
        listen %s;
        location /collections/ {
            proxy_next_upstream off;
            proxy_http_version 1.1;
            proxy_set_header Host $host;
            proxy_set_header Connection "";
            proxy_hide_header X-Tweebyte-Replica;
            add_header X-Tweebyte-Replica $replica always;
            proxy_pass http://api;
        }
        location / { return 404; }
    }
}
""" % (names, servers, case["listen"])


def service_script(case, name):
    host, port = case["members"][name].split(":")
    data_ip, proxy_port = case["primary"].split(":")
    budget = case["perReplica"]
    flags = ["--project",case["project"]+"-"+name,"--data-ip",data_ip,"--proxy-port",proxy_port,
             "--service-ip",host,"--port",port,"--stack",case["stack"],"--cache","direct",
             "--pool",str(budget["connections"]),"--cpus",str(budget["cpus"]),
             "--memory-mib",str(budget["memoryMiB"]),
             "--java=-Xms{heapMiB}m -Xmx{heapMiB}m -XX:ActiveProcessorCount={cpus}".format(**budget)]
    return ('#!/bin/sh\nset -eu\ncase "${1:-}" in up|down|snapshot) ;; *) echo "choose up, down or snapshot" >&2; exit 2 ;; esac\n'
            'action=$1\nshift\nexec python3 testing/collections/node.py service "$action" --password-file "${DB_PASSWORD_FILE:?}" '
            + shlex.join(flags) + ' "$@"\n')


def prepare(a):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,17}",a.project):
        raise ValueError("use a short lowercase project name")
    addresses = [a.listen, a.primary, *a.backend]
    if len(set(addresses)) != len(addresses):
        raise ValueError("the router, primary proxy and two API endpoints must be distinct")
    totals = {"cpus":a.total_cpus,"memoryMiB":a.total_memory_mib,"heapMiB":a.total_heap_mib,
              "connections":a.total_pool}
    if any(n % 2 for n in totals.values()) or totals["heapMiB"] >= totals["memoryMiB"]:
        raise ValueError("choose even aggregate budgets and leave non-heap memory")
    source = subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    if a.out.exists():
        raise FileExistsError(a.out)
    a.out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=a.out.parent) as temp:
        prepared = Path(temp)/"cases"
        for label, count in (("one",1),("two",2)):
            case = {"source":source,"project":a.project,"stack":a.stack,"listen":a.listen,
                    "primary":a.primary,"total":totals,"perReplica":{k:v//count for k,v in totals.items()},
                    "members":{f"r{i+1}":addr for i,addr in enumerate(a.backend[:count])}}
            directory = prepared/label
            directory.mkdir(parents=True)
            write_json(directory/"case.json",case)
            (directory/"nginx.conf").write_text(nginx(case))
            for name in case["members"]:
                (directory/(name+".sh")).write_text(service_script(case,name))
        prepared.rename(a.out)
    print(a.out)


def audit(case, directory, summary_file, window, max_skew):
    metrics = json.loads(summary_file.read_text())["metrics"]
    counts = Counter()
    statuses = Counter()
    with (directory/"requests.ndjson").open() as lines:
        for line in lines:
            event = json.loads(line)
            if event["window"] == window:
                counts[event["replica"]] += 1
                statuses[str(event["status"])] += 1
    expected = {}
    for name in case["members"]:
        metric = metrics.get("replica_http_requests{instance:"+name+"}",{})
        expected[name] = int(metric.get("count",0))
    total = sum(counts.values())
    completed = int(metrics["iterations"]["count"])
    failures = metrics["operation_failed"]["value"]
    drops = int(metrics.get("dropped_iterations",{}).get("count",0))
    if (counts != expected or not all(expected.values()) or total != int(metrics["http_reqs"]["count"])
            or completed == 0 or failures != 0 or drops != 0):
        raise ValueError(f"router/k6 mismatch or failed load: router={dict(counts)}, k6={expected}, drops={drops}")
    skew = (max(counts.values())-min(counts.values()))/total
    if max_skew is not None and skew > max_skew:
        raise ValueError(f"request-share spread {skew:.4f} exceeded {max_skew:.4f}")
    return {"source":case["source"],"kind":"replica-routing-v1","window":window,"status":"passed",
            "httpRequests":total,"completedOperations":completed,"requestsPerReplica":dict(counts),
            "requestShareSpread":skew,"httpStatuses":dict(statuses),"totalBudget":case["total"]}


def measured_resources(case, before_files, after_files):
    def index(files):
        values = [json.loads(path.read_text()) for path in files]
        rows = {r["endpoint"]:r for r in values}
        if len(values) != len(rows) or set(rows) != set(case["members"].values()):
            raise ValueError("snapshots must cover every serving endpoint exactly once")
        return rows
    before, after = index(before_files), index(after_files)
    budget = case["perReplica"]
    expected = (budget["cpus"]*10**9,budget["memoryMiB"]*1024**2,budget["connections"])
    java = "-Xms{heapMiB}m -Xmx{heapMiB}m -XX:ActiveProcessorCount={cpus}".format(**budget)
    usage = {}
    images = set()
    for member, addr in case["members"].items():
        start, end = before[addr], after[addr]
        for row in (start,end):
            if ((row["nanoCpus"],row["memoryBytes"],row["pool"]) != expected or row["java"] != java
                    or row["source"] != case["source"] or row["stack"] != case["stack"]
                    or row["proxy"] != case["primary"] or row["role"] != "service"):
                raise ValueError("observed configuration differs from the case for "+member)
        if any(start[k] != end[k] for k in ("container","startedAt","image")) or end["timeNs"] <= start["timeNs"]:
            raise ValueError("replica restarted or samples were reversed for "+member)
        images.add(start["image"])
        usage[member] = end["cpuMicros"]-start["cpuMicros"]
        if usage[member] < 0:
            raise ValueError("non-monotonic CPU counter on "+member)
    if len(images) != 1:
        raise ValueError("replicas use different images")
    return {"cpuMicrosPerReplica":usage,"cpuMicros":sum(usage.values()),"runningImage":images.pop()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    plan = sub.add_parser("prepare")
    plan.add_argument("--out",type=Path,required=True)
    plan.add_argument("--project",default="replicas")
    plan.add_argument("--stack",choices=STACKS,default="spring")
    plan.add_argument("--listen",type=address,required=True)
    plan.add_argument("--primary",type=address,required=True,help="private address of the database proxy")
    plan.add_argument("--backend",type=address,nargs=2,required=True,metavar=("FIRST","SECOND"))
    for name in ("cpus","memory-mib","heap-mib","pool"):
        plan.add_argument("--total-"+name,type=positive,required=True)
    check = sub.add_parser("check")
    check.add_argument("--consistency",choices=("immediate","bounded"),default="immediate")
    check.add_argument("--freshness-ms",type=positive,default=100)
    results = sub.add_parser("audit")
    results.add_argument("--summary",type=Path,required=True)
    results.add_argument("--window",required=True,help="same unique REPLICA_WINDOW used by k6")
    results.add_argument("--before",nargs="+",type=Path,help="per-instance snapshot files taken before the window")
    results.add_argument("--after",nargs="+",type=Path,help="matching snapshot files taken after the window")
    results.add_argument("--max-share-spread",type=float,help="maximum allowed difference in request shares")
    for p in (check,results):
        p.add_argument("--case",type=Path,required=True,help="one or two directory produced by prepare")
        p.add_argument("--output",type=Path,required=True,help="new receipt path")
    a = parser.parse_args()
    os.umask(0o077)
    if a.action == "prepare":
        prepare(a)
        return
    if a.action == "audit" and (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",a.window)
            or (a.max_share_spread is not None and not 0 <= a.max_share_spread <= 1)):
        parser.error("use a valid window ID and a share spread between zero and one")
    if a.action == "audit" and bool(a.before) != bool(a.after):
        parser.error("--before and --after must be supplied together")
    case = json.loads((a.case/"case.json").read_text())
    # Reserve the receipt before the first write to the synthetic fixture.
    with a.output.open("x") as receipt:
        verdict = {"status":"failed","source":case["source"],"action":a.action}
        try:
            if a.action == "check":
                verdict = check_peers(case,a.consistency,a.freshness_ms)
            else:
                routed = audit(case,a.case,a.summary,a.window,a.max_share_spread)
                routed["observedResources"] = measured_resources(case,a.before,a.after) if a.before else None
                verdict = routed
        except Exception as error:
            verdict["reason"] = str(error)
            raise
        finally:
            json.dump(verdict,receipt,indent=2,sort_keys=True)
            receipt.write("\n")


if __name__ == "__main__":
    main()
