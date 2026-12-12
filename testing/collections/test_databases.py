from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

from db_client import custody, main as db_client_main, validate_summary, write_condition
from db_demo import demo_id
from db_dataset import verify as verify_dataset
from db_topology import budget, prepare, selected_cases
from db_trial import case_axes, distribution, driver_evidence, measurements, read_shares, rejected_window
from db_witness import require_topology, snapshot, standby_environment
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

    def test_independent_inputs_preserve_legacy_cases_and_reject_inconsistent_manifests(self):
        args = SimpleNamespace(applications=[1], database_topology="primary-standby", read_policy="primary-only")
        self.assertEqual([("passive", 1)], selected_cases(args))
        args.database_topology, args.read_policy = "single-primary", "controlled"
        with self.assertRaises(ValueError):
            selected_cases(args)
        row = {"policy":"read","members":{"r1":"a","r2":"b"}}
        self.assertEqual({"applications":2,"databaseTopology":"primary-standby","readPolicy":"controlled"}, case_axes(row))
        with self.assertRaises(ValueError):
            case_axes({**row,"applications":1})

    def test_native_pair_requires_linked_roles_and_standalone_has_no_sender(self):
        examples = (
            ("postgresql", {"readOnly":"0","cluster":"a","senders":"1","streaming":"1"},
             {"readOnly":"1","cluster":"a","receivers":"1"}, {}, "cluster"),
            ("mysql", {"readOnly":"0","serverId":"11","serverUuid":"u","senders":"1","canSeeSenders":"1"},
             {"readOnly":"1","serverId":"12"}, {"Source_UUID":"u","Source_Server_Id":"11"}, "readOnly"),
            ("mariadb", {"readOnly":"0","serverId":"11","senders":"1","canSeeSenders":"1"},
             {"readOnly":"1","serverId":"12"}, {"Master_Server_Id":"11"}, "readOnly"),
            ("sqlserver", {"primary":"1","groupDatabase":"ag","applying":"1"},
             {"primary":"0","groupDatabase":"ag","applying":"1"}, {}, "groupDatabase"),
            ("oracle", {"role":"PRIMARY","databaseId":"42","uniqueName":"P","targets":"S"},
             {"role":"PHYSICAL STANDBY","databaseId":"42","uniqueName":"S","applyProcesses":"1"}, {}, "databaseId"))
        for engine, primary, standby, channel, field in examples:
            with self.subTest(engine=engine):
                require_topology(engine, {"identity":primary}, {"identity":standby,"replication":channel})
                with self.assertRaises(ValueError):
                    require_topology(engine, {"identity":primary}, {"identity":{**standby, field:"wrong"},"replication":channel})
                with self.assertRaises(ValueError):
                    require_topology(engine, {"identity":primary})
        with TemporaryDirectory() as tmp:
            config = Path(tmp)/"standby.json"
            config.write_text('{"PATH":"/tmp/alternate"}')
            with self.assertRaises(ValueError):
                standby_environment("postgresql",config)

    def test_receipts_require_actual_driver_and_reconcile_success_rates_and_conflicts(self):
        case = {"policy":"single","stack":"jpa","members":{"r1":"a"}}
        identity = {"stack":"jpa","engine":"postgresql","serverVersion":"16.4","serverRole":"primary",
                    "route":"primary","serverEdition":"PostgreSQL","driverName":"JDBC","driverBuild":"42"}
        routes = {"r1":{"primary":identity,"default":identity}}
        self.assertEqual("42", driver_evidence(case, routes)["r1"]["default"]["driverBuild"])
        identity["driverBuild"]="unavailable"
        with self.assertRaises(ValueError):
            driver_evidence(case, routes)
        m = {"completed_reads":{"count":5},"committed_writes":{"count":2},"iterations":{"rate":2,"count":8},
             "operation_failed":{"value":0.125},"stale_attempts":{"count":3},
             "successful_operation_ms":{"med":1,"p(95)":2,"p(99)":3,"p(99.9)":4}}
        row = measurements(m, {"httpStatuses":{"200":10,"409":3,"503":1}})
        self.assertEqual((1.75,1,1,3),(row["successfulOperationsPerSecond"],row["failedOperations"],
                         row["unexpectedHttpResponses"],row["conflicts"]))
        with self.assertRaises(ValueError):
            measurements(m, {"httpStatuses":{"409":2}})

    def test_threshold_failure_retains_errors_and_zero_success_without_a_latency_series(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            (out/"log").write_text(json.dumps({"window":"w","status":503})+"\n")
            (out/"k6").write_text(json.dumps({"metrics":{"iterations":{"count":2,"rate":2},
                       "operation_failed":{"value":1},"dropped_iterations":{"count":3}}}))
            rejected_window(out,out/"log","w",out/"k6")
            row=json.loads((out/"failed-window.json").read_text())
            self.assertEqual((0,2,3,1,None),(row["successfulOperationsPerSecond"],row["failedOperations"],
                             row["droppedArrivals"],row["unexpectedHttpResponses"],row["p99"]))

    def test_ambiguous_distribution_needs_matching_binary_digest_and_live_version(self):
        rows = {"r1":{"primary":{"serverEdition":"upstream comment","serverVersion":"11.8.9-MariaDB"}}}
        self.assertTrue(distribution("mariadb",rows,None,False)["editionUnresolved"])
        with self.assertRaises(ValueError):
            distribution("mariadb",rows,None,True)
        with TemporaryDirectory() as tmp:
            package, proof = Path(tmp)/"artifact", Path(tmp)/"proof.json"
            package.write_bytes(b"synthetic distribution evidence")
            meta = {"engine":"mariadb","edition":"MariaDB Community","version":"11.8.9","kind":"package",
                    "sha256":sha256(package.read_bytes()).hexdigest(),"artifact":package.name}
            proof.write_text(json.dumps(meta))
            self.assertEqual("MariaDB Community",distribution("mariadb",rows,proof,True)["edition"])
            proof.write_text(json.dumps({**meta,"version":"1.8.9"}))
            with self.assertRaises(ValueError):
                distribution("mariadb",rows,proof,True)
            proof.write_text(json.dumps(meta))
            package.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                distribution("mariadb",rows,proof,True)

    def test_probe_removal_fences_the_fixture_owner_value_and_bookmarks(self):
        with TemporaryDirectory() as tmp:
            receipt = Path(tmp)/"visibility.json"
            fixture_id = "00000000-0000-4000-8000-000000000001"
            owner = "10000000-0000-4000-8000-000000000123"
            row = {"id":"20000000-0000-4000-8000-000000000123","ownerId":owner,
                   "revision":1,"title":"Visibility 1"}
            args = ["db_client","--fixture",tmp,"--fixture-id",fixture_id,"remove-probe","--receipt",str(receipt)]
            with patch("sys.argv",args), patch("db_client.contents",return_value={"engine":"postgresql"}), \
                    patch("db_client.execute") as native, patch("builtins.print"):
                receipt.write_text(json.dumps({"status":"passed","stored":row}))
                db_client_main()
                statement = native.call_args_list[1].args[1]
                for field in (fixture_id,owner,"title='Visibility 1'","revision=1","NOT EXISTS","shelf_entry"):
                    self.assertIn(field, statement)
                native.reset_mock()
                receipt.write_text(json.dumps({"status":"passed","stored":{**row,"title":"Other collection"}}))
                with self.assertRaises(ValueError):
                    db_client_main()
                self.assertFalse(any("DELETE" in call.args[1] for call in native.call_args_list))

    def test_matching_row_counts_cannot_hide_modified_data(self):
        fixture = {"engine":"postgresql","dataSha256":{"tweets":"expected"},"initialRows":{"tweets":10}}
        with patch("db_dataset.read_table",return_value=(10,"changed")), self.assertRaisesRegex(ValueError,"tweets"):
            verify_dataset(fixture)

    def test_demo_ids_are_stable_across_engines_and_are_scoped_to_the_owner(self):
        a,b = UUID(int=1),UUID(int=2)
        self.assertEqual(demo_id(a,"shelf",1),UUID("21c10fe5-1dfd-ef92-c619-35e7b21dceb5"))
        self.assertNotEqual(demo_id(a,"shelf",1),demo_id(b,"shelf",1))
        self.assertNotEqual(demo_id(a,"tweet",1),demo_id(a,"shelf",1))
