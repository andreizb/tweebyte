import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from replica_probe import observe
from replicas import audit, measured_resources, prepare


class Replicas(unittest.TestCase):
    def config(self, path):
        return SimpleNamespace(out=path,project="demo",stack="spring",listen="127.0.0.1:9190",
                               primary="127.0.0.1:25432",backend=["127.0.0.1:9191","127.0.0.1:9192"],
                               total_cpus=4,total_memory_mib=2048,total_heap_mib=1024,total_pool=16)

    def test_matched_budgets_and_routing(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)/"fixtures"
            prepare(self.config(out))
            for label,n in (("one",1),("two",2)):
                c = json.loads((out/label/"case.json").read_text())
                self.assertEqual(len(c["members"]),n)
                self.assertEqual(c["total"],{k:v*n for k,v in c["perReplica"].items()})
                config = (out/label/"nginx.conf").read_text()
                self.assertIn("proxy_next_upstream off;",config)
                self.assertIn("proxy_set_header Host $host;",config)
                self.assertIn('--pool '+str(16//n),(out/label/"r1.sh").read_text())
            with self.assertRaises(FileExistsError):
                prepare(self.config(out))
            a=self.config(Path(tmp)/"other")
            a.total_pool=7
            with self.assertRaises(ValueError):
                prepare(a)
            self.assertFalse(a.out.exists())

    def test_audit_reconciles_every_request_and_rejects_lost_replica(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            case={"source":"c","members":{"r1":"127.0.0.1:1","r2":"127.0.0.1:2"},"total":{}}
            metrics={"http_reqs":{"count":3},"iterations":{"count":1},"operation_failed":{"value":0},
                     "replica_http_requests{instance:r1}":{"count":2},
                     "replica_http_requests{instance:r2}":{"count":1}}
            (folder/"k6").write_text(json.dumps({"metrics":metrics}))
            events=[{"window":"w","replica":r,"status":s} for r,s in (("r1",200),("r2",409),("r1",200))]
            (folder/"requests.ndjson").write_text("".join(json.dumps(x)+"\n" for x in events))
            row=audit(case,folder,folder/"k6","w",None)
            self.assertEqual({"r1":2,"r2":1},row["requestsPerReplica"])
            with self.assertRaises(ValueError):
                audit(case,folder,folder/"k6","w",0.0)
            metrics["replica_http_requests{instance:r2}"]["count"]=0
            (folder/"k6").write_text(json.dumps({"metrics":metrics}))
            with self.assertRaises(ValueError):
                audit(case,folder,folder/"k6","w",None)

    def test_receipts_reject_drift_and_restarts(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            case={"source":"c","stack":"spring","primary":"p","members":{"r1":"a"},
                  "perReplica":{"cpus":2,"memoryMiB":1024,"connections":8,"heapMiB":512}}
            row={"source":"c","stack":"spring","proxy":"p","role":"service","endpoint":"a","pool":8,
                 "java":"-Xms512m -Xmx512m -XX:ActiveProcessorCount=2","image":"image","container":"cid",
                 "timeNs":10,"cpuMicros":6,"startedAt":"start","nanoCpus":2*10**9,"memoryBytes":1024**3}
            start,end=folder/"start",folder/"end"
            start.write_text(json.dumps(row))
            last={**row,"timeNs":20,"cpuMicros":12}
            end.write_text(json.dumps(last))
            self.assertEqual(6,measured_resources(case,[start],[end])["cpuMicros"])
            for change in ({"startedAt":"restart"},{"nanoCpus":10**9},{"pool":16},{"proxy":"another"}):
                end.write_text(json.dumps({**last,**change}))
                with self.assertRaises(ValueError):
                    measured_resources(case,[start],[end])

    def test_stale_and_late_reads_are_distinct(self):
        old,new={"revision":0},{"revision":1}
        with patch("replica_probe.expect",return_value=old), patch("replica_probe.time.monotonic_ns",return_value=1):
            with self.assertRaises(ValueError):
                observe("a","/shelves/id",old,new,0,"immediate",100)
        with patch("replica_probe.expect",return_value=new),patch("replica_probe.time.monotonic_ns",return_value=101_000_000):
            with self.assertRaises(ValueError):
                observe("a","/shelves/id",old,new,0,"bounded",100)
