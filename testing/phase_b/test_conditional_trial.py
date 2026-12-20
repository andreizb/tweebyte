import csv
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from conditional_trial import baseline, finish, offer, prepare, read_bundle, read_samples, reconcile
from edit_graph import verify_graphs
from fixture import generate
from plan import configure
from catalog import ROOT
from register import file_sha
from trial_register import export, physical_rows


class ConditionalTrialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fixture = self.root / "fixture"
        generate("postgresql", "sample", 2, uuid4(), self.fixture)
        target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
        plan = self.root / "plan.json"
        plan.write_text(json.dumps(configure("postgresql", "entity-manager", "platform", "A", 1,
                                             "primary", "primary", "READ COMMITTED", target)))
        self.folder = self.root / "bundle"
        self.physical = uuid4()
        args = SimpleNamespace(plan=plan, fixture=self.fixture, gateway="https://gateway.invalid", out=self.folder,
                               rate_per_second=4, seconds=2, contenders=2, preallocated_vus=2, max_vus=4,
                               timeout_seconds=5, drain_seconds=5, key_count=2, order=1, retry_of=None,
                               physical_id=self.physical, phase="functional", site="synthetic", block_id="b", pair_id="p", condition_id="A")
        prepare(args)
        self.trial, self.keys = read_bundle(self.folder)

    def points(self, statuses):
        for i, status in enumerate(statuses):
            tags = {"physical_trial_id": str(self.physical), "scenario": "edits", "name": "conditional-tweet-edit",
                    "method": "PUT", "status": str(status)}
            for name, value in (("http_req_duration", 10 + i), ("http_reqs", 1)):
                yield {"type": "Point", "metric": name, "data": {"tags": tags, "metadata": {"edit_attempt": str(i)},
                       "time": "2000-01-01T00:00:00Z", "value": value}}

    def raw(self, points):
        path = self.root / "synthetic-points.jsonl"
        path.write_text("".join(json.dumps(p) + "\n" for p in points))
        return path

    def test_out_of_order_distinct_winners_and_per_outcome_latency(self):
        samples, drops, requests = read_samples(self.raw(reversed(list(self.points((409, 200, 200, 409, 200, 409, 409, 200))))), self.trial)
        states, counts, errors = reconcile(self.trial, self.keys, samples, drops, requests, csv.writer(io.StringIO()))
        self.assertFalse(errors)
        self.assertEqual((counts["commits"], counts["conflicts"], counts["other"]), (4, 4, 0))
        self.assertEqual(states[0], (self.keys[0]["owner"], self.keys[0]["tweet"], 2, offer(self.keys, 2, 4)[2]))
        self.assertEqual(states[1][3], offer(self.keys, 2, 7)[2])
        self.assertEqual(counts["request_latency_ms"]["commit"]["p50_ms"], 13)
        self.assertIsNone(counts["request_latency_ms"]["other"]["p99_ms"])

    def test_javascript_builds_one_owned_revision_checked_request_for_every_offer(self):
        ordinals = list(reversed(range(self.trial["offered"])))
        script = Path(__file__).with_name("check_edit_payload.mjs")
        observed = subprocess.run(["node", "--experimental-vm-modules", str(script), str(self.folder), *map(str, ordinals)],
                                  check=True, capture_output=True, text=True)
        requests = json.loads(observed.stdout)
        self.assertEqual(len(requests), self.trial["offered"])
        for i, request in zip(ordinals, requests, strict=True):
            position, revision, content = offer(self.keys, 2, i)
            key = self.keys[position]
            self.assertEqual(request, {"attempt": str(i), "url": f"https://gateway.invalid/tweet-service/tweets/{key['owner']}/{key['tweet']}",
                                       "revision": revision, "content": content})

    def test_two_successes_drops_status_errors_and_missing_revision_are_visible(self):
        samples, _, requests = read_samples(self.raw(self.points((200, 200, 200, 503))), self.trial)
        _, counts, errors = reconcile(self.trial, self.keys, samples, 4, requests, csv.writer(io.StringIO()))
        self.assertEqual((counts["missing_samples"], counts["dropped"], counts["other"]), (4, 4, 1))
        self.assertEqual(len(errors), 3)

    def test_files_from_another_execution_duplicate_ordinals_and_setup_traffic_are_rejected(self):
        points = list(self.points((200,)))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            read_samples(self.raw(points + points), self.trial)
        points[0]["data"]["tags"]["physical_trial_id"] = str(uuid4())
        with self.assertRaisesRegex(ValueError, "another physical"):
            read_samples(self.raw(points), self.trial)
        points[0]["data"]["tags"].update(physical_trial_id=str(self.physical), method="GET")
        with self.assertRaisesRegex(ValueError, "unrelated HTTP"):
            read_samples(self.raw(points), self.trial)

    def test_primary_fixture_and_missing_extra_or_duplicate_graph_replies(self):
        states = baseline(self.keys)
        good = "\n".join("ok:" + row[1] for row in states)
        for replies in (["0"], ["1", good.splitlines()[0]], ["1", good + "\n" + good.splitlines()[0]]):
            it = iter(replies)
            with self.assertRaises(ValueError):
                verify_graphs("postgresql", self.trial["identity"]["fixture_id"], states, lambda _: next(it))

    def test_changed_schedule_and_key_files_fail_before_execution(self):
        file = self.folder / "trial.json"
        original = file.read_text()
        altered = json.loads(original)
        altered["offered"] += 1
        file.write_text(json.dumps(altered))
        with self.assertRaises(ValueError):
            read_bundle(self.folder)
        file.write_text(original)
        with (self.folder / "keys.json").open("a") as out:
            out.write(" ")
        with self.assertRaises(ValueError):
            read_bundle(self.folder)

    def test_export_is_one_observation_per_process_and_retains_failed_retries(self):
        start = self.root / "start.json"
        start.write_text(json.dumps({"physical_trial_id": str(self.physical), "phase": "functional",
                         "initial_graphs": len(self.keys), "source_commit": "a" * 40, "roles": {},
                         "freeze_sha256": "b" * 64, "trial_sha256": file_sha(self.folder / "trial.json")}))
        args = SimpleNamespace(bundle=self.folder, admission=start, raw=self.raw(self.points((200,409,409,200,200,200,409,409))),
                               out=self.root / "receipt", generator_exit=0)
        with patch("conditional_trial.verify_graphs", return_value=2):
            finish(args)
        first = args.out / "receipt.json"
        with self.assertRaisesRegex(ValueError, "duplicate"):
            physical_rows([first, first])
        args.raw.write_text("{ incomplete raw")
        args.out = self.root / "invalid"
        with patch("conditional_trial.verify_graphs", return_value=0), self.assertRaisesRegex(ValueError, "retained"):
            finish(args)
        second = args.out / "receipt.json"
        result = json.loads(second.read_text())
        self.assertEqual(result["verification"], "failed")
        result["identity"].update(physical_trial_id=str(uuid4()), order_in_pair=2, retry_of=str(self.physical))
        second.write_text(json.dumps(result))
        dest = self.root / "physical.csv"
        export([second, first], dest)
        with dest.open() as stream:
            records = list(csv.DictReader(stream))
        self.assertEqual([r["verification"] for r in records], ["passed", "failed"])
        self.assertEqual(UUID(records[1]["retry_of"]), self.physical)
        result["identity"]["postgresql_replication_ack"] = "remote_apply"
        second.write_text(json.dumps(result))
        with self.assertRaisesRegex(ValueError, "retry has no matching earlier"):
            physical_rows([first, second])
        del result["identity"]["postgresql_replication_ack"]
        result["identity"]["offered_schedule_sha256"] = "0" * 64
        second.write_text(json.dumps(result))
        with self.assertRaisesRegex(ValueError, "paired workloads"):
            physical_rows([first, second])
