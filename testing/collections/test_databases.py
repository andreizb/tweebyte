import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

from db_client import custody, validate_summary, write_condition
from db_demo import demo_id
from db_topology import budget, prepare
from db_trial import read_shares
from db_witness import snapshot
from portable import TYPES
from storage_check import observe, verify_role


class Databases(unittest.TestCase):
    def test_six_topologies_preserve_budgets_for_all_engines_and_stacks(self):
        with TemporaryDirectory() as tmp:
            for engine in TYPES:
                for stack in ("quarkus-orm","jpa","loom","spring"):
                    out=Path(tmp)/engine/stack
                    prepare(SimpleNamespace(out=out,engine=engine,stack=stack,listen="127.0.0.1:9190",
                            backend=["127.0.0.1:9191","127.0.0.1:9192"],total_cpus=4,total_memory_mib=2048,
                            total_heap_mib=1024,total_pool=16))
                    for policy in ("single","passive","read"):
                        for count in (1,2):
                            path=out/f"{policy}-{count}"
                            case=json.loads((path/"case.json").read_text())
                            per=case["perReplica"]
                            self.assertEqual(16,count*(per["writerPool"]+per["readerPool"]))
                            self.assertEqual(policy=="read",per["readerPool"]>0)
                            self.assertEqual(4,count*per["cpus"])
                            sh=(path/"r1.sh").read_text()
                            self.assertNotIn("DB_PASSWORD=",sh)
                            self.assertEqual(policy=="read","portable-reader.yml" in sh)
                            self.assertEqual(stack in ("loom","jpa"),"portable-jpa.yml" in sh)
                            self.assertEqual(stack=="spring","portable-r2dbc.yml" in sh)
        with self.assertRaises(ValueError):
            budget({"connections":6,"cpus":2,"heapMiB":1024,"memoryMiB":2048},2,True)

    def test_snapshot_rejects_missing_or_stopped_replica_threads(self):
        args=("mysql","standby")
        good="Replica_IO_Running\tReplica_SQL_Running\tSource_UUID\tPrivate_field\nYes\tYes\tu\tsecret"
        with patch("db_witness.execute",side_effect=["v",good]):
            self.assertEqual({"Replica_IO_Running":"Yes","Replica_SQL_Running":"Yes","Source_UUID":"u"},
                             snapshot(*args)["replication"])
        for bad in ("",good.replace("Yes\tYes","No\tYes"),"Private_field\nvalue"):
            with patch("db_witness.execute",side_effect=["v",bad]),self.assertRaises(ValueError):
                snapshot(*args)

    def test_engine_identity_and_primary_visibility_fail_closed(self):
        sample={"engine":"mysql","route":"standby","serverRole":"read-only","serverVersion":"11.8.9-MariaDB"}
        verify_role("mariadb","standby",sample)
        for engine,route,change in (("mysql","standby",{}),("mariadb","primary",{}),("mariadb","standby",{"serverRole":"writable"})):
            with self.assertRaises(ValueError):
                verify_role(engine,route,{**sample,**change})
        row={"revision":0}
        with patch("storage_check.exchange",side_effect=[(404,None,None),(200,row,None)]), \
                patch("storage_check.time.monotonic_ns",side_effect=[1,2]),patch("storage_check.time.sleep"):
            self.assertEqual(1,observe("a","/id","standby",True,None,row,0,50)["staleReads"])
        with patch("storage_check.exchange",return_value=(404,None,None)), patch("storage_check.time.monotonic_ns",return_value=1):
            with self.assertRaises(ValueError):
                observe("a","/id","primary",False,None,row,0,50)

    def test_window_reconciles_every_acknowledgement_and_disallows_unowned_resets(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"k6"
            for total,valid in ((3,True),(4,False)):
                path.write_text(json.dumps({"metrics":{"iterations":{"count":total},"committed_writes":{"count":1},
                                "completed_reads":{"count":2},"operation_failed":{"value":0}}}))
                if valid:
                    self.assertEqual(1,validate_summary(path))
                else:
                    with self.assertRaises(ValueError):
                        validate_summary(path)
        with self.assertRaises(ValueError):
            custody("not a uuid")
        for engine in TYPES:
            self.assertIn("e.slot<>2",write_condition(engine,"bookmark",2,3,8))
            with self.assertRaises(ValueError):
                write_condition(engine,"lookup",2,3,8)

    def test_read_route_counts_reconcile_zero_and_nonzero_shares(self):
        with TemporaryDirectory() as tmp:
            log=Path(tmp)/"requests.ndjson"
            events=[{"window":"w","method":"GET","readPreference":"primary"},
                    {"window":"w","method":"PUT","readPreference":""}]
            log.write_text("".join(json.dumps(e)+"\n" for e in events))
            metrics={"selected_read_route":{"count":1},"selected_read_route{route:primary}":{"count":1}}
            self.assertEqual({"primary":1,"standby":0},read_shares(log,"w",metrics))
            metrics["selected_read_route{route:standby}"]={"count":1}
            with self.assertRaises(ValueError):
                read_shares(log,"w",metrics)

    def test_demo_ids_are_stable_across_engines_and_are_scoped_to_the_owner(self):
        a,b = UUID(int=1),UUID(int=2)
        self.assertEqual(demo_id(a,"shelf",1),demo_id(a,"shelf",1))
        self.assertNotEqual(demo_id(a,"shelf",1),demo_id(b,"shelf",1))
        self.assertNotEqual(demo_id(a,"tweet",1),demo_id(a,"shelf",1))
