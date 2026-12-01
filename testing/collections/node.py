#!/usr/bin/env python3
"""Deploy the collection fixture on separate private database and application hosts."""
import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import time
from uuid import UUID
from urllib.error import URLError
from urllib.request import urlopen

from target import Platform, PRESETS, ROOT, STACKS, positive, run, write_json


def address(raw):
    value=ipaddress.ip_address(raw)
    if value.version!=4 or not value.is_private or value.is_unspecified or value.is_multicast:
        raise argparse.ArgumentTypeError("choose a private IPv4 interface")
    return str(value)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("role",choices=("data","service"))
    p.add_argument("verb",choices=("up","down","reset-writes","verify-writes","verify-replica","snapshot"))
    p.add_argument("--output",type=Path)
    p.add_argument("--receipt",type=Path)
    p.add_argument("--cpus",type=positive)
    p.add_argument("--memory-mib",type=positive)
    p.add_argument("--workload",choices=("bookmark","edit","mixed"))
    p.add_argument("--commits",type=int)
    p.add_argument("--batch",type=positive,default=4)
    p.add_argument("--cpuset")
    p.add_argument("--project",required=True)
    p.add_argument("--data-ip",required=True,type=address)
    p.add_argument("--service-ip",type=address)
    p.add_argument("--password-file",required=True,type=Path)
    p.add_argument("--stack",choices=STACKS,default="spring")
    p.add_argument("--preset",choices=PRESETS,default="sample")
    p.add_argument("--writers",type=positive,default=1024)
    p.add_argument("--pool",type=positive,default=16)
    p.add_argument("--fetch-batch",type=positive,default=1)
    p.add_argument("--entity-cache",action="store_true")
    p.add_argument("--cache",choices=("direct","pass","local","redis"),default="direct")
    p.add_argument("--ttl",type=positive,default=100)
    p.add_argument("--latency",type=int,choices=range(1001),metavar="ONE_WAY_MS",default=0)
    p.add_argument("--port",type=positive,default=9192)
    p.add_argument("--proxy-port",type=positive,default=25432)
    p.add_argument("--java",default="-Xms512m -Xmx512m -XX:ActiveProcessorCount=2")
    a=p.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,22}",a.project) or (a.role=="service" and not a.service_ip):
        p.error("choose a short project name and set --service-ip on the application host")
    info=a.password_file.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        p.error("password-file must be an owner-only regular file")
    password=a.password_file.read_text().strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{24,128}",password):
        p.error("use a generated 24–128 character database password")
    if a.port>=65535 or a.proxy_port>65535:
        p.error("choose ports in the usable range")
    os.umask(0o077)
    a.project+="-"+a.role
    if bool(a.cpus) != bool(a.memory_mib) or (a.cpus and a.role != "service"):
        p.error("--cpus and --memory-mib apply together to a service")
    if a.verb == "snapshot" and a.output is None:
        p.error("--output is required for snapshot")
    if a.verb == "verify-replica" and a.receipt is None:
        p.error("--receipt is required for verify-replica")
    if a.verb in ("reset-writes","verify-writes","verify-replica") and a.role!="data":
        p.error("The data host owns write fixtures")
    if a.verb=="verify-writes" and (a.workload is None or a.commits is None or a.commits<0):
        p.error("Supply --workload and the acknowledged --commits count")
    a.action=a.verb
    target=Platform(a)
    target.area.mkdir(parents=True,exist_ok=True)
    with (target.area/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        target.initialize()
        target.variables.update(TWEEBYTE_DB_PASSWORD=password,DATA_PRIVATE_IP=a.data_ip,
                                DATA_PROXY_PORT=str(a.proxy_port),SERVICE_PRIVATE_IP=a.service_ip or "127.0.0.1",
                                COLLECTION_PORT=str(a.port),COLLECTION_CACHE_PORT=str(a.port+1))
        layer="data-host.yml" if a.role=="data" else "service-host.yml"
        target.base+=["-f",str(ROOT/"deployment"/"collections"/layer)]
        if a.cpus:
            target.base += ["-f",str(ROOT/"deployment/collections/replica-limits.yml")]
            target.variables.update(REPLICA_CPUS=str(a.cpus),REPLICA_MEMORY_MIB=str(a.memory_mib))
        if a.verb=="down":
            target.compose("down")
        elif a.verb=="snapshot":
            snapshot = {"source":target.settings["source"],"stack":target.settings["stack"],"timeNs":time.time_ns(),
                        "role":a.role,"project":a.project,"proxy":f"{a.data_ip}:{a.proxy_port}"}
            if a.role=="service":
                cid = target.compose("ps","-q","api",capture=True)
                values = run(["docker","inspect","--format",
                              "{{.Image}} {{.HostConfig.NanoCpus}} {{.HostConfig.Memory}} {{.State.StartedAt}}",cid],
                             capture=True).split()
                cpu = target.compose("exec","-T","api","cat","/sys/fs/cgroup/cpu.stat",capture=True)
                snapshot.update(container=cid,image=values[0],nanoCpus=int(values[1]),memoryBytes=int(values[2]),
                                startedAt=values[3],pool=target.settings["pool"],java=target.settings["java"],
                                endpoint=f"{a.service_ip}:{a.port}",cpuMicros=int(dict(s.split() for s in cpu.splitlines())["usage_usec"]))
            else:
                snapshot["database"] = json.loads(target.psql("""select json_build_object(
                    'isPrimary',not pg_is_in_recovery(), 'maxConnections',current_setting('max_connections')::int,
                    'clients',count(*),'activeClients',count(*) filter(where state='active'))
                    from pg_stat_activity where datname=current_database() and backend_type='client backend'
                    and pid<>pg_backend_pid();"""))
            write_json(a.output,snapshot)
        elif a.verb=="reset-writes":
            target.psql((ROOT/"testing/collections/reset-writes.sql").read_text())
        elif a.verb=="verify-replica":
            record = json.loads(a.receipt.read_text())
            if record["kind"] != "replica-check-v1" or record["status"] != "passed":
                raise ValueError("A passed replica check is required")
            state = record["stored"]
            result = target.psql((ROOT/"testing/collections/replica-oracle.sql").read_text(),
                                 shelf=UUID(state["id"]),reader=UUID(state["ownerId"]),
                                 revision=int(state["revision"]),title=state["title"])
            print(result)
        elif a.verb=="verify-writes":
            target.psql((ROOT/"testing/collections/write-oracle.sql").read_text(),workload=a.workload,
                         commits=a.commits,batch=a.batch)
        elif a.role=="data":
            target.compose("up","-d","--wait","db")
            target.compose("exec","-T","db","sh","/collections/migrate.sh")
            current=target.dataset()
            if current is None:
                target.seed(a.preset,a.writers)
            elif current["preset"]!=a.preset or current["writers"]!=a.writers:
                raise ValueError("Use a fresh project for a different external fixture")
            target.compose("up","-d","proxy")
            target.compose("run","--rm","--no-deps","proxy-init")
            print(json.dumps(target.dataset(),sort_keys=True))
        else:
            endpoint=target.endpoint()
            target.compose("up","-d","--build",endpoint)
            port=a.port if endpoint=="api" else a.port+1
            url=f"http://{a.service_ip}:{port}"
            for _ in range(150):
                try:
                    with urlopen(url+"/collections/owners/10000000-0000-4000-8000-000000000001/shelves?limit=1",timeout=3) as res:
                        if len(json.load(res))==1:
                            print(url)
                            return
                except (URLError, TimeoutError, ValueError):
                    pass
                time.sleep(2)
            raise ValueError("Private application route did not return a seeded shelf")


if __name__=="__main__":
    main()
