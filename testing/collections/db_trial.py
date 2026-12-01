#!/usr/bin/env python3
"""Warm up and repeat a portable Collections workload, checking every window against the writer database."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import UUID, uuid4

from db_client import contents, validate_summary
from paired import CASES, summarize
from replicas import audit
from storage_check import roles
from target import TOOLS, positive, write_json


def resource(case, member, context):
    docker = ["docker","--context",context]
    project = f"twcoll-{case['engine']}-{case['stack']}-{case['policy']}-{len(case['members'])}-{member}"
    def run(*cmd):
        return subprocess.check_output(docker+list(cmd),text=True).strip()
    cid = run("ps","-q","--filter","label=com.docker.compose.project="+project,
              "--filter","label=com.docker.compose.service=api")
    if len(cid.splitlines()) != 1 or not cid:
        raise ValueError(f"{member} has no unique running api container")
    fields = run("inspect","--format","{{.Image}} {{.HostConfig.NanoCpus}} {{.HostConfig.Memory}} {{.State.StartedAt}}",cid).split()
    usage = dict(row.split() for row in run("exec",cid,"cat","/sys/fs/cgroup/cpu.stat").splitlines())
    per = case["perReplica"]
    if int(fields[1]) != per["cpus"]*10**9 or int(fields[2]) != per["memoryMiB"]*1024**2:
        raise ValueError(f"{member} CPU or memory quota differs from its manifest")
    writer = int(run("exec",cid,"printenv","COLLECTION_POOL_SIZE"))
    reader = int(run("exec",cid,"printenv","COLLECTION_READER_POOL")) if per["readerPool"] else 0
    heap = run("exec",cid,"printenv","JAVA_TOOL_OPTIONS")
    wanted_heap = f"-Xms{per['heapMiB']}m -Xmx{per['heapMiB']}m -XX:ActiveProcessorCount={per['cpus']}"
    if (writer,reader,heap) != (per["writerPool"],per["readerPool"],wanted_heap):
        raise ValueError(f"{member} pool or heap differs from its manifest")
    return {"container":cid,"image":fields[0],"startedAt":fields[3],"cpuMicros":int(usage["usage_usec"]),
            "nanoCpus":int(fields[1]),"memoryBytes":int(fields[2]),"writerPool":writer,"readerPool":reader,"jvm":heap}


def snapshot(case, contexts):
    with ThreadPoolExecutor(max_workers=len(contexts)) as pool:
        jobs = {name:pool.submit(resource,case,name,context) for name,context in contexts.items()}
        return {name:job.result() for name,job in jobs.items()}


def cpu_delta(start, end):
    images = {s["image"] for s in start.values()}
    if len(images) != 1:
        raise ValueError("application instances ran different images")
    total = 0
    for name, first in start.items():
        last = end[name]
        if any(first[key]!=last[key] for key in first if key!="cpuMicros") or last["cpuMicros"]<first["cpuMicros"]:
            raise ValueError(f"{name} restarted or changed resources during the window")
        total += last["cpuMicros"]-first["cpuMicros"]
    return total


def read_shares(log, window, metrics):
    routed=Counter()
    with log.open() as stream:
        for line in stream:
            event=json.loads(line)
            if event["window"]==window and event["method"]=="GET":
                routed[event["readPreference"]]+=1
    selected={key:int(metrics.get("selected_read_route{route:"+key+"}",{}).get("count",0))
              for key in ("primary","standby")}
    if routed!=Counter(selected) or sum(routed.values())!=int(metrics.get("selected_read_route",{}).get("count",0)):
        raise ValueError(f"database route selection differed at k6 and nginx: {selected} vs {dict(routed)}")
    return selected


def trial(args, case, fixture, contexts):
    if case["engine"] != fixture["engine"] or (case["policy"]!="read" and args.standby_read_percent):
        raise ValueError("fixture engine and read policy must match the case")
    db = [sys.executable,str(TOOLS/"db_client.py"),"--fixture",str(args.fixture),"--fixture-id",str(args.fixture_id)]
    app_roles = roles(case)
    write_json(args.out/"inputs.json",{"case":case,"fixture":fixture,"databaseEndpoints":app_roles,
               "workload":args.workload,"level":args.level,"mode":args.mode,"warmupSeconds":args.warmup,
               "measureSeconds":args.seconds,"repeats":args.repeats,"batchSize":args.batch_size,
               "readPercent":args.read_percent,"standbyReadPercent":args.standby_read_percent,
               "generator":subprocess.check_output(["k6","version"],text=True).strip(),
               "appResourcesMeasured":bool(contexts)})
    measures=[]
    for rep in range(1,args.repeats+1):
        for label,seconds in (("warmup",args.warmup),("measure",args.seconds)):
            path=args.out/str(rep)/label
            path.mkdir(parents=True)
            window=uuid4().hex
            # Warmup writes use the same destinations as measurement, so restore first every time.
            subprocess.run(db+["reset-writes"],check=True,stdout=subprocess.DEVNULL)
            before=snapshot(case,contexts) if contexts else {}
            summary=path/"k6.json"
            env={**os.environ,"BASE_URL":"http://"+case["listen"],"WORKLOAD":args.workload,"MODE":args.mode,
                 "LEVEL":str(args.level),"WINDOW":str(seconds)+"s","OWNERS":str(fixture["owners"]),
                 "WRITERS":str(fixture["writers"]),"BATCH_SIZE":str(args.batch_size),"READ_PERCENT":str(args.read_percent),
                 "PAGE_SIZE":str(args.page_size),"TREE_WIDTH":str(args.tree_width),"TREE_DEPTH":str(args.tree_depth),
                 "VUS":str(args.vus),"MAX_VUS":str(args.max_vus),"STANDBY_READ_PERCENT":str(args.standby_read_percent),
                 "REPLICA_IDS":",".join(case["members"]),"REPLICA_WINDOW":window}
            start=time.monotonic_ns()
            subprocess.run(["k6","run","--quiet","--summary-export",str(summary),str(TOOLS/"load.js")],env=env,check=True)
            elapsed=(time.monotonic_ns()-start)/1e9
            after=snapshot(case,contexts) if contexts else {}
            routed=audit(case,args.router_log.parent,summary,window,args.max_share_spread)
            subprocess.run(db+["verify-window","--summary",str(summary),"--workload",args.workload,
                               "--batch-size",str(args.batch_size)],check=True,stdout=subprocess.DEVNULL)
            metrics=json.loads(summary.read_text())["metrics"]
            total=routed["completedOperations"]
            latency=metrics["successful_operation_ms"]
            result={"window":window,"kind":label,"router":routed,"readRequestsByRoute":read_shares(args.router_log,window,metrics),
                    "wallSeconds":elapsed,"commits":validate_summary(summary),
                    "p95":latency["p(95)"],"p99":latency["p(99)"],"operationsPerSecond":metrics["iterations"]["rate"],
                    "failedRate":metrics["operation_failed"]["value"],
                    "appCpuMicrosPerOperation":cpu_delta(before,after)/total if contexts else None,
                    "resourcesBefore":before,"resourcesAfter":after}
            write_json(path/"observations.json",result)
            if label=="measure":
                measures.append(result)
    return {"status":"passed","engine":case["engine"],"stack":case["stack"],"latency":summarize(measures,args.seed),
            "operationsPerSecond":[s["operationsPerSecond"] for s in measures],
            "appCpuMicrosPerOperation":[s["appCpuMicrosPerOperation"] for s in measures],
            "scope":"routed workload and SQL assertions" if not contexts else "routed workload, SQL assertions and application cgroups"}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",type=Path,required=True)
    parser.add_argument("--fixture",type=Path,required=True)
    parser.add_argument("--fixture-id",type=UUID,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--router-log",type=Path,required=True,help="readable path to nginx requests.ndjson")
    parser.add_argument("--workload",choices=CASES,required=True)
    parser.add_argument("--mode",choices=("open","closed"),default="open")
    parser.add_argument("--seed",type=int,default=1,help="bootstrap seed for per-run latency summaries")
    parser.add_argument("--read-percent",type=int,default=80)
    parser.add_argument("--standby-read-percent",type=int,required=True)
    parser.add_argument("--tree-depth",type=int,default=2)
    parser.add_argument("--max-share-spread",type=float,default=1.0)
    for name,default in (("level",2),("warmup",3),("seconds",5),("repeats",2),("batch-size",4),
                         ("vus",8),("max-vus",32),("page-size",3),("tree-width",2)):
        parser.add_argument("--"+name,type=positive,default=default)
    resources=parser.add_mutually_exclusive_group(required=True)
    resources.add_argument("--app-context",nargs="+",help="member=docker-context for each application")
    resources.add_argument("--functional-only",action="store_true",help="collect functional evidence without application CPU admission")
    args=parser.parse_args()
    if (args.router_log.name!="requests.ndjson" or not args.router_log.is_file() or
            not 0<=args.standby_read_percent<=100 or not 0<=args.read_percent<=100 or not 0<=args.max_share_spread<=1 or
            args.batch_size>64 or args.page_size>64 or args.tree_width>5 or not 0<=args.tree_depth<=3 or args.vus>args.max_vus):
        parser.error("invalid workload settings or missing nginx requests.ndjson")
    case=json.loads((args.case/"case.json").read_text())
    contexts={}
    for entry in args.app_context or []:
        parts=entry.split("=",1)
        if len(parts)!=2 or parts[0] in contexts or not re.fullmatch(r"[a-zA-Z0-9._-]+",parts[1]):
            parser.error("supply each member=docker-context once")
        contexts[parts[0]]=parts[1]
    if not args.functional_only and set(contexts)!=set(case["members"]):
        parser.error("Docker contexts must cover every app member")
    os.umask(0o077)
    args.out.mkdir(parents=True,exist_ok=False)
    try:
        result=trial(args,case,contents(args.fixture),contexts)
    except Exception as error:
        write_json(args.out/"failed.json",{"status":"failed","reason":str(error)})
        raise
    write_json(args.out/"finished.json",result)
    print(args.out/"finished.json")


if __name__=="__main__":
    main()
