#!/usr/bin/env python3
"""Run explicitly selected Tweebyte workloads with a reproducible per-round stack order."""
import argparse
import json
from pathlib import Path
import random
import re
import statistics
import subprocess
import sys
from uuid import uuid4

from target import ARTIFACTS, PRESETS, ROOT, STACKS, positive, write_json

CASES = ("lookup","page","catalog","tree","bookmark","edit","mixed")


def summarize(samples, seed):
    result = {}
    for metric in ("p95","p99"):
        values = [row[metric] for row in samples]
        median = statistics.median(values)
        bounds = None
        if len(values) >= 3:
            rng = random.Random(seed)
            draws = sorted(statistics.median(rng.choices(values,k=len(values))) for _ in range(2000))
            bounds = [draws[49], draws[1949]]
        result[metric] = {"medianMs":median,"perRunMs":values,"bootstrap95Ms":bounds}
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stacks",nargs="+",choices=STACKS,required=True)
    p.add_argument("--workloads",nargs="+",choices=CASES,required=True)
    p.add_argument("--project",required=True)
    p.add_argument("--seed",type=int,required=True)
    p.add_argument("--preset",choices=PRESETS,default="sample")
    p.add_argument("--mode",choices=("open","closed"),default="open")
    p.add_argument("--read-percent",type=int,choices=range(101),metavar="0-100",default=80)
    for name,default in (("rounds",2),("warmup",3),("seconds",5),("level",1),("writers",1024),("pool",16)):
        p.add_argument("--"+name,type=positive,default=default)
    p.add_argument("--latency",type=int,default=0)
    p.add_argument("--java",default="-Xms512m -Xmx512m -XX:ActiveProcessorCount=2")
    args=p.parse_args()
    if (not re.fullmatch(r"[a-z][a-z0-9-]{0,29}",args.project) or len(set(args.stacks))!=len(args.stacks)
            or len(set(args.workloads))!=len(args.workloads)):
        p.error("Use a unique project name and distinct stack and workload names")
    rng=random.Random(args.seed)
    output=ARTIFACTS/args.project/"pairs"/uuid4().hex
    output.mkdir(parents=True,mode=0o700)
    order=[]
    for rep in range(args.rounds):
        workloads=args.workloads.copy()
        rng.shuffle(workloads)
        for workload in workloads:
            stacks=args.stacks.copy()
            rng.shuffle(stacks)
            order.extend({"round":rep+1,"workload":workload,"stack":stack} for stack in stacks)
    write_json(output/"plan.json",{"arguments":vars(args),"order":order})
    cmd=[sys.executable,str(Path(__file__).with_name("target.py")),"--project",args.project]
    groups={}
    for index,row in enumerate(order):
        case=row["workload"]
        try:
            subprocess.run(cmd+["up","--stack",row["stack"],"--preset",args.preset,"--writers",str(args.writers),
                               "--pool",str(args.pool),"--latency",str(args.latency),"--java="+args.java],
                           cwd=ROOT,check=True)
            result=subprocess.run(cmd+["trial","--workload",case,"--mode",args.mode,"--level",str(args.level),
                                      "--read-percent",str(args.read_percent),"--warmup",str(args.warmup),
                                      "--seconds",str(args.seconds),"--repeats","1"],
                                  cwd=ROOT,check=True,text=True,stdout=subprocess.PIPE)
            trial=Path(result.stdout.strip().splitlines()[-1])
            summary=json.loads((trial/"1"/"measure.json").read_text())["metrics"]["successful_operation_ms"]
            groups.setdefault((case,row["stack"]),[]).append({"p95":summary["p(95)"],"p99":summary["p(99)"]})
            write_json(output/f"{index:04}.json",{**row,"trial":str(trial.relative_to(ARTIFACTS)),"status":"passed"})
        except Exception as error:
            write_json(output/f"{index:04}.json",{**row,"status":"failed","cause":type(error).__name__})
            raise
    write_json(output/"summary.json",
               {case:{stack:summarize(groups[case,stack],args.seed) for stack in args.stacks} for case in args.workloads})
    print(output)


if __name__ == "__main__":
    main()
