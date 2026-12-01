"""Check shared versioned writes and the visibility of real servicing processes."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from oracle import shelf


def exchange(address, method, path, body=None, preference=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept":"application/json","Content-Type":"application/json"}
    if preference is not None:
        headers["X-Tweebyte-Read-Preference"] = preference
    request = Request("http://"+address+"/collections"+path,data=data,method=method,headers=headers)
    try:
        response = urlopen(request,timeout=10)
    except HTTPError as error:
        response = error
    with response:
        payload = response.read()
        return (response.status, json.loads(payload) if payload and response.status < 400 else None,
                response.headers.get("X-Tweebyte-Replica"))


def expect(address, method, path, status, body=None):
    actual, value, _ = exchange(address,method,path,body)
    if actual != status:
        raise ValueError(f"{method} returned {actual}, expected {status}")
    return value


def observe(address, path, before, after, ack_ns, mode, bound_ms):
    stale = 0
    while True:
        row = expect(address,"GET",path,200)
        elapsed = (time.monotonic_ns()-ack_ns)/1_000_000
        if row == after and (mode == "immediate" or elapsed <= bound_ms):
            return {"firstVisibleMs":round(elapsed,3),"staleReads":stale}
        if row != before or mode == "immediate" or elapsed >= bound_ms:
            raise ValueError(f"visibility on {address}, expected revision {after['revision']}, "
                             f"observed {row.get('revision')} at {elapsed:.3f} ms after acknowledgement")
        stale += 1
        time.sleep(min(0.002,(bound_ms-elapsed)/1000))


def check_peers(case, mode, bound_ms):
    members = case["members"]
    names = list(members)
    # First establish that the normal ingress actually serves these members.
    seeded = shelf(1,1)
    routing = {name:0 for name in names}
    for _ in range(4*len(names)):
        status, value, name = exchange(case["listen"],"GET","/shelves/"+seeded["id"])
        if status != 200 or value != seeded or name not in routing:
            raise ValueError("the router returned an unidentified replica or incorrect seeded row")
        routing[name] += 1
    if not all(routing.values()):
        raise ValueError("the preflight did not reach every replica")
    owner = str(uuid4())
    base = "/owners/"+owner+"/shelves"
    state = expect(members[names[0]],"POST",base,201,{"title":"Initial"})
    expected = {"id":state["id"],"ownerId":owner,"parentId":None,"revision":0,"title":"Initial"}
    if state != expected:
        raise ValueError("unexpected initial shelf")
    key = "/shelves/"+state["id"]
    write = base+"/"+state["id"]
    samples = []

    def warm():
        for addr in members.values():
            if expect(addr,"GET",key,200) != state:
                raise ValueError("replicas did not agree before the write")

    def after_write(writer, result, title, ack_ns):
        wanted = {**state,"revision":state["revision"]+1,"title":title}
        if result != wanted:
            raise ValueError("incorrect acknowledged write")
        with ThreadPoolExecutor(max_workers=len(names)) as workers:
            futures = {name:workers.submit(observe,addr,key,state,wanted,ack_ns,mode,bound_ms)
                       for name,addr in members.items()}
            seen = {name:f.result() for name,f in futures.items()}
        samples.append({"writer":writer,"revision":wanted["revision"],"readers":seen})
        return wanted

    for name in names:
        warm()
        title = "Saved by "+name
        result = expect(members[name],"PUT",write,200,{"revision":state["revision"],"title":title})
        state = after_write(name,result,title,time.monotonic_ns())

    warm()
    gate = Barrier(2,timeout=10)
    def race(index):
        name = names[index % len(names)]
        title = "Concurrent "+str(index)
        gate.wait()
        status, row, _ = exchange(members[name],"PUT",write,{"revision":state["revision"],"title":title})
        return status,row,name,title,time.monotonic_ns()
    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = list(workers.map(race,range(2)))
    if sorted(x[0] for x in outcomes) != [200,409]:
        raise ValueError(f"expected exactly one committed edit, received {[x[0] for x in outcomes]}")
    _, result, name, title, ack = next(x for x in outcomes if x[0]==200)
    state = after_write(name,result,title,ack)
    return {"kind":"replica-check-v1","status":"passed","source":case["source"],"mode":mode,
            "freshnessMs":bound_ms if mode=="bounded" else None,"routedReads":routing,
            "observations":samples,"conflictStatuses":[x[0] for x in outcomes],"stored":state}
