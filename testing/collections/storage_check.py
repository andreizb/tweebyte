#!/usr/bin/env python3
"""Verify the database used by each API and measure visibility of committed synthetic writes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import time
from uuid import UUID, uuid4

from replica_probe import exchange
from target import positive


def verify_role(engine, route, evidence):
    family = {"sqlserver":"mssql","mariadb":"mysql"}.get(engine,engine)
    if evidence["engine"] != family or evidence["route"] != route:
        raise ValueError(f"unexpected database family or route: {evidence}")
    version = evidence["serverVersion"]
    if not version or (family == "mysql" and ("mariadb" in version.lower()) != (engine == "mariadb")):
        raise ValueError(f"unexpected server version for {engine}: {version}")
    roles = {
        "postgresql": ({"primary"},{"standby"}),
        "mysql": ({"writable"},{"read-only"}),
        "mssql": ({"primary","standalone"},{"standby"}),
        "oracle": ({"primary"},{"physical standby","logical standby"}),
    }
    if evidence["serverRole"].strip().lower() not in roles[family][int(route=="standby")]:
        raise ValueError(f"unexpected server role on {route}: {evidence}")


def roles(case):
    default = "standby" if case["policy"] == "read" else "primary"
    result = {}
    for member, addr in case["members"].items():
        result[member] = {}
        for preference in (None,"primary","standby"):
            status, row, _ = exchange(addr,"GET","/diagnostics/storage",preference=preference)
            if preference == "standby" and default == "primary":
                if status != 503:
                    raise ValueError(f"{member} unexpectedly accepted a standby route: HTTP {status}")
                continue
            if status != 200:
                raise ValueError(f"{member} database role probe failed: HTTP {status}")
            verify_role(case["engine"],preference or default,row)
            if case["stack"] in ("jpa","loom") and row.get("virtualThread") is not (case["stack"]=="loom"):
                raise ValueError(f"{member} ran on the wrong kind of JDBC worker thread")
            result[member][preference or "default"] = row
    return result


def observe(addr, path, preference, bounded, before, after, ack_ns, limit_ms):
    stale = 0
    while True:
        status, row, _ = exchange(addr,"GET",path,preference=preference)
        elapsed = (time.monotonic_ns()-ack_ns)/1e6
        if status == 200 and row == after and (not bounded or elapsed <= limit_ms):
            return {"firstVisibleMs":round(elapsed,3),"staleReads":stale}
        previous = (status == 404 if before is None else status == 200 and row == before)
        if not bounded or not previous or elapsed >= limit_ms:
            raise ValueError(f"{addr} {preference or 'default'} returned HTTP {status} revision "
                             f"{row.get('revision') if isinstance(row,dict) else None} at {elapsed:.3f} ms")
        stale += 1
        time.sleep(min(0.002,(limit_ms-elapsed)/1000))


def qualify(case, limit_ms, result):
    result["databaseEndpoints"] = roles(case)
    member_items = list(case["members"].items())
    read_offload = case["policy"] == "read"
    preferences = (None,"primary","standby") if read_offload else (None,"primary")
    owner = str(uuid4())
    base = "/owners/"+owner+"/shelves"
    before = None
    samples = result["writes"] = []
    # Write on each member; every other member then reads the same acknowledged state.
    for index in range(len(member_items)+1):
        name, addr = member_items[index % len(member_items)]
        title = "Visibility "+str(index)
        method = "POST" if before is None else "PUT"
        path = base if before is None else base+"/"+before["id"]
        payload = {"title":title} if before is None else {"title":title,"revision":before["revision"]}
        status, actual, _ = exchange(addr,method,path,payload)
        ack = time.monotonic_ns()
        if status != (201 if before is None else 200) or not isinstance(actual,dict):
            raise ValueError(f"{name} {method} returned HTTP {status}")
        key = str(UUID(actual["id"])) if before is None else before["id"]
        wanted = {"id":key,"ownerId":owner,"parentId":None,"revision":index,"title":title}
        if actual != wanted:
            raise ValueError("incorrect acknowledged write")
        result["stored"] = wanted
        sample = {"writer":name, "revision":index, "readers":{}}
        samples.append(sample)
        with ThreadPoolExecutor(max_workers=len(member_items)*len(preferences)) as pool:
            jobs = {(label,pref):pool.submit(observe, host, "/shelves/"+key, pref,
                       read_offload and pref!="primary", before,wanted,ack,limit_ms)
                    for label,host in member_items for pref in preferences}
            for (label,pref), task in jobs.items():
                sample["readers"][label+"/"+(pref or "default")] = task.result()
        before = wanted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",type=Path,required=True)
    parser.add_argument("--max-staleness-ms",type=positive,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    case = json.loads((args.case/"case.json").read_text())
    os.umask(0o077)
    result = {"status":"failed","engine":case["engine"],"policy":case["policy"],"source":case["source"],
              "maxStalenessMs":args.max_staleness_ms,"evidence":"application routes and committed visibility"}
    with args.output.open("x") as out:
        try:
            qualify(case,args.max_staleness_ms,result)
            result["status"] = "passed"
        except Exception as error:
            result["reason"] = str(error)
            raise
        finally:
            json.dump(result,out,sort_keys=True,indent=2)
            out.write("\n")


if __name__ == "__main__":
    main()
