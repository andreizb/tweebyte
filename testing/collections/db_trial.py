#!/usr/bin/env python3
"""Warm up and repeat a portable Collections workload, checking every window against the writer database."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import resource as process_resources
import subprocess
import sys
import time
from uuid import UUID, uuid4

from db_client import contents
from db_topology import axes
from db_witness import standby_environment, topology_sample
from paired import CASES, summarize
from replicas import audit
from storage_check import qualify
from target import ROOT, TOOLS, file_hash, positive, write_json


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
            "memoryUsedBytes":int(run("exec",cid,"cat","/sys/fs/cgroup/memory.current")),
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
        if (any(first[key]!=last[key] for key in first if key not in ("cpuMicros","memoryUsedBytes"))
                or last["cpuMicros"]<first["cpuMicros"]):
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


def case_axes(case):
    actual = axes(case["policy"], len(case["members"]))
    if any(key in case and case[key] != value for key, value in actual.items()):
        raise ValueError("case axes disagree with the application membership or routing configuration")
    return actual


def driver_evidence(case, endpoints):
    if set(endpoints) != set(case["members"]):
        raise ValueError("diagnostics omitted an application member")
    result = {}
    for member, routes in endpoints.items():
        required = {"primary","default","standby"} if case["policy"] == "read" else {"primary","default"}
        if set(routes) != required:
            raise ValueError(f"{member} diagnostics omitted an active route")
        result[member] = {}
        for route, row in routes.items():
            keys = ("stack","engine","route","serverRole","serverVersion","serverEdition","driverName","driverBuild")
            if row.get("stack") != case["stack"] or any(
                    not isinstance(row.get(key), str) or row[key].strip().lower() in ("","unknown","unavailable")
                    for key in keys):
                raise ValueError(f"{member}/{route} has missing or inconsistent stack, driver or database identity")
            result[member][route] = {key:row[key] for key in keys}
    return result


def distribution(engine, clients, proof, measured):
    rows = [row for member in clients.values() for row in member.values()]
    banners = sorted({row["serverEdition"] for row in rows})
    if proof is None:
        if engine in ("oracle","sqlserver") or all(re.search(r"community|enterprise",b,re.I) for b in banners):
            return {"source":"server","editions":banners}
        if measured:
            raise ValueError("the server banner is ambiguous; supply the database distribution proof")
        return {"source":"server","editionUnresolved":True,"banners":banners}
    data = json.loads(proof.read_text())
    kind, edition, version = (data[key] for key in ("kind","edition","version"))
    digest = data["sha256"]
    if (data["engine"] != engine or kind not in ("package","source","image-manifest","provider-inventory")
            or not isinstance(edition,str) or not edition.strip() or len(edition)>160
            or not isinstance(version,str) or not re.fullmatch(r"[0-9][0-9A-Za-z._+-]*",version)
            or not re.fullmatch(r"[0-9a-f]{64}",digest)):
        raise ValueError("invalid database distribution metadata")
    # Vendor APIs can report a numeric version or a longer build banner.
    token = r"(?<![0-9.])"+re.escape(version)+r"(?![0-9.])"
    if any(not re.search(token, row["serverVersion"]) for row in rows):
        raise ValueError("distribution version differs from the live database")
    observed = sha256()
    with (proof.parent/data["artifact"]).open("rb") as src:
        for block in iter(lambda:src.read(1024*1024),b""):
            observed.update(block)
    if observed.hexdigest() != digest:
        raise ValueError("distribution artifact digest differs from its manifest")
    return {"source":kind,"edition":edition,"version":version,"artifactSha256":digest,"serverBanners":banners}


def sql_receipt(db, action, file, fixture, fixture_id, *options, env=None):
    observed = json.loads(subprocess.check_output(db+[action,*options],env=env,text=True))
    if (observed.get("status"),observed.get("action"),observed.get("engine"),observed.get("fixtureId")) != (
            "passed",action,fixture["engine"],str(fixture_id)):
        raise ValueError(f"invalid {action} receipt from the native SQL client")
    write_json(file,observed)
    return observed


def measurements(metrics, router, *, require_conflicts=True):
    def count(name):
        return int(metrics.get(name,{}).get("count",0))
    iterations = metrics.get("iterations",{"count":0,"rate":0})
    successful = count("completed_reads") + count("committed_writes")
    # k6 assigns the same interval to all counters, excluding CLI setup.
    seconds = iterations["count"]/iterations["rate"] if iterations["rate"] else None
    conflicts = count("stale_attempts")
    statuses = router["httpStatuses"]
    if require_conflicts and conflicts != statuses.get("409",0):
        raise ValueError("the optimistic conflict count differs between the client and the router")
    latency = metrics.get("successful_operation_ms",{})
    return {"successfulOperations":successful,"successfulOperationsPerSecond":successful/seconds if seconds else 0,
            "completedReads":count("completed_reads"),"commits":count("committed_writes"),
            "conflicts":conflicts,"failedOperations":iterations["count"]-successful,
            "failedRate":metrics.get("operation_failed",{}).get("value"),"droppedArrivals":count("dropped_iterations"),
            "conflictsAtRouter":statuses.get("409",0),"httpStatuses":statuses,
            "unexpectedHttpResponses":sum(n for status,n in statuses.items() if status not in ("200","409")),
            "p50":latency.get("med"),"p95":latency.get("p(95)"),"p99":latency.get("p(99)"),"p999":latency.get("p(99.9)"),
            "operationsPerSecond":iterations["rate"]}


def rejected_window(path, log, window, summary):
    statuses = Counter()
    with log.open() as stream:
        for line in stream:
            event = json.loads(line)
            if event["window"] == window:
                statuses[str(event["status"])] += 1
    metrics = json.loads(summary.read_text())["metrics"] if summary.is_file() else {}
    result = measurements(metrics,{"httpStatuses":dict(statuses)},require_conflicts=False)
    write_json(path/"failed-window.json",{"status":"failed","window":window,"summaryAvailable":summary.is_file(),**result})


def generator_cpu():
    usage = process_resources.getrusage(process_resources.RUSAGE_CHILDREN)
    return round((usage.ru_utime+usage.ru_stime)*1e6)


def trial(args, case, fixture, contexts):
    if case["engine"] != fixture["engine"] or (case["policy"]!="read" and args.standby_read_percent):
        raise ValueError("fixture engine and read policy must match the case")
    dimensions = case_axes(case)
    if (args.standby_client is not None) != (dimensions["databaseTopology"] == "primary-standby"):
        raise ValueError("a replicated database requires an independent standby SQL client")
    engine = case["engine"]
    standby = standby_environment(engine,args.standby_client) if args.standby_client else None
    db = [sys.executable,str(TOOLS/"db_client.py"),"--fixture",str(args.fixture),"--fixture-id",str(args.fixture_id)]
    def sql(action, file, *opts, env=None):
        return sql_receipt(db,action,file,fixture,args.fixture_id,*opts,env=env)
    runner = subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    design = {"source":case["source"],"runnerSource":runner,"engine":engine,"stack":case["stack"],**dimensions,
              "workload":args.workload,"workloadSha256":file_hash(TOOLS/"load.js"),"level":args.level,"mode":args.mode,
              "warmupSeconds":args.warmup,"measureSeconds":args.seconds,"repeats":args.repeats,
              "readPercent":args.read_percent,"standbyReadPercent":args.standby_read_percent,
              "pageSize":args.page_size,"treeWidth":args.tree_width,"treeDepth":args.tree_depth,
              "batchSize":args.batch_size,"vus":args.vus,"maxVus":args.max_vus,"bootstrapSeed":args.seed,
              "fixtureId":str(args.fixture_id),"owners":fixture["owners"],"writers":fixture["writers"],
              "maxStalenessMs":args.max_staleness_ms,"maxShareSpread":args.max_share_spread,
              "purpose":"resource-observed workload" if contexts else "functional readiness",
              "generator":subprocess.check_output(["k6","version"],text=True).strip()}
    write_json(args.out/"inputs.json",{**design,"case":case,"fixture":fixture,"appResourcesMeasured":bool(contexts)})
    write_json(args.out/"database-preflight.json",topology_sample(engine,standby))
    sql("reset-writes",args.out/"initial-reset.json")
    dataset = sql("verify-dataset",args.out/"dataset.json")["tables"]
    visibility = {"engine":engine,"status":"failed","maxStalenessMs":args.max_staleness_ms,
                  "probe":"collections-visibility-v1"}
    receipt = args.out/"visibility.json"
    readable_standby = bool(standby) and (case["policy"]=="read" or engine in ("postgresql","mysql","mariadb"))
    def standby_row(action, file):
        deadline = time.monotonic()+args.max_staleness_ms/1000
        while True:
            try:
                sql(action,args.out/file,"--receipt",str(receipt),env=standby)
                return
            except subprocess.CalledProcessError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
    try:
        try:
            qualify(case,args.max_staleness_ms,visibility)
            clients = driver_evidence(case,visibility["databaseEndpoints"])
            package = distribution(engine,clients,args.distribution_proof,bool(contexts))
            write_json(args.out/"distribution.json",package)
            visibility["status"] = "passed"
        finally:
            write_json(receipt,visibility)
        sql("verify-row",args.out/"visible-on-writer.json","--receipt",str(receipt))
        if readable_standby:
            standby_row("verify-row","visible-on-standby.json")
    finally:
        if visibility.get("stored"):
            sql("remove-probe",args.out/"removed-on-writer.json","--receipt",str(receipt))
            if readable_standby:
                standby_row("verify-probe-removed","removed-on-standby.json")
    sql("verify",args.out/"ready-for-load.json")
    measures=[]
    for rep in range(1,args.repeats+1):
        for label,seconds in (("warmup",args.warmup),("measure",args.seconds)):
            path=args.out/str(rep)/label
            path.mkdir(parents=True)
            window=uuid4().hex
            # Warmup writes use the same destinations as measurement, so restore first every time.
            sql("reset-writes",path/"reset.json")
            write_json(path/"database-before.json",topology_sample(engine,standby))
            before=snapshot(case,contexts) if contexts else {}
            summary=path/"k6.json"
            env={**os.environ,"K6_NO_USAGE_REPORT":"true","BASE_URL":"http://"+case["listen"],"WORKLOAD":args.workload,"MODE":args.mode,
                 "LEVEL":str(args.level),"WINDOW":str(seconds)+"s","OWNERS":str(fixture["owners"]),
                 "WRITERS":str(fixture["writers"]),"BATCH_SIZE":str(args.batch_size),"READ_PERCENT":str(args.read_percent),
                 "PAGE_SIZE":str(args.page_size),"TREE_WIDTH":str(args.tree_width),"TREE_DEPTH":str(args.tree_depth),
                 "VUS":str(args.vus),"MAX_VUS":str(args.max_vus),"STANDBY_READ_PERCENT":str(args.standby_read_percent),
                 "REPLICA_IDS":",".join(case["members"]),"REPLICA_WINDOW":window}
            start=time.monotonic_ns()
            cpu=generator_cpu()
            run = subprocess.run(["k6","run","--quiet","--summary-export",str(summary),str(TOOLS/"load.js")],env=env)
            generator_micros=generator_cpu()-cpu
            elapsed=(time.monotonic_ns()-start)/1e9
            after=snapshot(case,contexts) if contexts else {}
            write_json(path/"resources.json",{"before":before,"after":after,"generatorCpuMicros":generator_micros})
            write_json(path/"generator.json",{"exitCode":run.returncode,"hasSummary":summary.is_file(),
                       "window":window,"kind":label,"wallSeconds":elapsed})
            write_json(path/"database-after.json",topology_sample(engine,standby))
            if run.returncode:
                rejected_window(path,args.router_log,window,summary)
                run.check_returncode()
            routed=audit(case,args.router_log.parent,summary,window,args.max_share_spread)
            sql("verify-window",path/"sql.json","--summary",str(summary),"--workload",args.workload,
                "--batch-size",str(args.batch_size))
            metrics=json.loads(summary.read_text())["metrics"]
            selected = read_shares(args.router_log,window,metrics)
            if args.standby_read_percent == 0 and selected["standby"]:
                raise ValueError("a primary-only workload sent a read to the standby")
            stats = measurements(metrics,routed)
            cpu_micros = cpu_delta(before,after) if contexts else None
            result={"window":window,"kind":label,"router":routed,"readRequestsByRoute":selected,
                    "wallSeconds":elapsed,**stats,"appCpuMicros":cpu_micros,"generatorCpuMicros":generator_micros,
                    "appCpuMicrosPerOperation":cpu_micros/stats["successfulOperations"] if contexts else None,
                    "resourcesBefore":before,"resourcesAfter":after}
            write_json(path/"observations.json",result)
            if label=="measure":
                measures.append(result)
    return {"status":"passed",**design,"clients":clients,"distribution":package,"dataset":dataset,"latency":summarize(measures,args.seed),
            "measurements":measures,"successfulOperationsPerSecond":[s["successfulOperationsPerSecond"] for s in measures],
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
    parser.add_argument("--standby-client",type=Path,help="private JSON with native standby connection selectors")
    parser.add_argument("--max-staleness-ms",type=positive,default=2000)
    parser.add_argument("--distribution-proof",type=Path,help="bind a package, image or inventory digest to the observed database version")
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
