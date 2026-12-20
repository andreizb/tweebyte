import csv
import io
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from catalog import ROOT, inventory_workloads
from conditional_trial import canonical
from fixture import generate, uuid_text
from plan import configure, example_target
from read_samples import read_points, reconcile
from read_trial import admit, bundle, finish, prepare, schedule
from read_witness import FEED, PAGE_COUNT, PAGE_SIZE, PROFILE, cohort, feed_relations, snapshot
from register import file_sha
from trial_register import export


class ReadTrialTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fixture = self.root / "fixture"
        self.token = uuid4()
        self.manifest = generate("postgresql", "sample", 2, self.token, self.fixture)
        target = json.loads((ROOT / "deployment/phase-b/target.example.json").read_text())
        self.plan = self.root / "plan.json"
        self.plan.write_text(json.dumps(configure("postgresql", "spring-jpa", "platform", "A", 1, "primary", "primary", "READ COMMITTED", target)))
        self.args = SimpleNamespace(physical_id=uuid4(), plan=self.plan, fixture=self.fixture, gateway="https://gateway.invalid",
                rate_per_second=2, seconds=2, key_count=2, max_vus=2, preallocated_vus=1, timeout_seconds=1, drain_seconds=2,
                phase="functional", site="synthetic", block_id="b", pair_id="p", order=1, condition_id="A", retry_of=None)

    def inputs(self, name):
        args = self.args
        args.out = args.bundle = self.root / name
        args.workload = name
        prepare(args)
        return bundle(args.bundle)

    def test_example_targets_configure_all_three_stores_on_each_engine(self):
        for engine in ("postgresql", "oracle", "sqlserver", "mysql", "mariadb"):
            target = example_target(engine)
            plan = configure(engine, "spring-jpa", "platform", "A", 1, "primary", "primary", "READ COMMITTED", target)
            self.assertEqual(set(plan["stores"]), {"user", "tweet", "interaction"})
            locations = {(x["primary"]["database"], x["primary"]["schema"]) for x in target["stores"].values()}
            self.assertEqual(len(locations), 3)

    def reference(self, name, keys):
        def query(role, sql):
            if "tweebyte_fixture" in sql:
                self.assertIn(f"service_role='{role}'", sql)
                return "1"
            n = next((i for i in range(1, 5) if uuid_text(1, i) in sql), None)
            if "user_name" in sql:
                return f"reader{n}"
            if "FROM follows" in sql:
                return "1" if "COUNT" in sql else uuid_text(1, n % 4 + 1)
            if "FROM tweets" in sql:
                self.assertIn("ORDER BY created_at DESC,id DESC", sql)
                return "\n".join(uuid_text(3, 100*n+j) for j in range(PAGE_SIZE * PAGE_COUNT[name]))
            if "FROM tweet_hashtag" in sql or "FROM mentions" in sql:
                roots = sql.split(" IN (")[1].split("'")
                tag = "FROM tweet_hashtag" in sql
                user = "" if tag else uuid_text(1, 2).replace("-", "")
                return "\n".join(roots[slot].replace("-", "") + uuid_text(7 if tag else 9, i).replace("-", "") +
                                 user + ("topic" if tag else "reader") + str(i) + "|#"
                                 for slot, i in ((1, 2), (1, 1), (3, 3)))
            if "FROM likes" in sql:
                return sql.split(" IN (")[1].split("'")[1]
            return ""
        return snapshot("postgresql", str(self.token), name, keys, query)

    def points(self, trial, verdicts):
        for i, (status, outcome) in enumerate(verdicts):
            tags = {"physical_trial_id": trial["identity"]["physical_trial_id"], "scenario": "reads", "name": trial["identity"]["workload"]}
            for name, value in (("read_assessments", 1), ("http_reqs", 1), ("http_req_duration", 10+i)):
                more = {"outcome": outcome} if name == "read_assessments" else {"method": "GET", "status": str(status)}
                metadata = {"read_attempt": str(i), "request_id": f"{tags['physical_trial_id']}/{i}"}
                yield {"type": "Point", "metric": name, "data": {"tags": dict(tags, **more), "metadata": metadata,
                       "value": value, "time": "2000-01-01T00:00:00Z"}}

    def raw(self, path, points):
        path.write_text("".join(json.dumps(p) + "\n" for p in points))
        return path

    def test_both_real_request_builders_assert_identity_order_enrichment_and_errors(self):
        for name in (PROFILE, FEED):
            trial, keys = self.inputs(name)
            expected = self.reference(name, keys)
            file = self.root / "reference.json"
            file.write_text(json.dumps(expected))
            js = Path(__file__).with_name("check_read_payload.mjs")
            result = subprocess.run(["node", "--experimental-vm-modules", js, self.args.bundle, file],
                                    check=True, capture_output=True, text=True)
            self.assertEqual(json.loads(result.stdout)["cases"], 6 * len(keys) * trial["pages"])

    def test_primary_sql_membership_rejects_duplicate_and_unselected_edges(self):
        root, tag = uuid_text(3, 1), uuid_text(7, 1)
        edge = root.replace("-", "") + tag.replace("-", "") + "topic|#  |#   "
        for engine in ("postgresql", "oracle", "sqlserver", "mysql", "mariadb"):
            posts = {root: {}}
            def query(role, sql):
                self.assertEqual(role, "tweet")
                return edge if "FROM tweet_hashtag" in sql else ""
            feed_relations(engine, "0", posts, query)
            self.assertEqual(posts[root], {"hashtags": [{"id": tag, "text": "topic|#  "}], "mentions": []})
            for corrupted in (edge + "\n" + edge, "f" * 32 + edge[32:], edge.rstrip()[:-2]):
                with self.assertRaises(ValueError):
                    feed_relations(engine, "0", posts, lambda *_: corrupted)

    def test_five_engines_check_all_role_fences_and_wrong_follow_before_tweets(self):
        keys = cohort(self.fixture, 4, 1)
        for engine in ("postgresql", "oracle", "sqlserver", "mysql", "mariadb"):
            for bad in ("user", "tweet", "interaction", "wrong-follow"):
                origins = []
                def query(role, sql):
                    if "tweebyte_fixture" in sql:
                        origins.append(role)
                        self.assertIn(str(self.token), sql)
                        return "0" if role == bad else "1"
                    return "reader1" if role == "user" else uuid_text(1, 3)
                with self.assertRaises(ValueError):
                    snapshot(engine, str(self.token), FEED, keys, query)
                self.assertIn("user", origins)

    def test_offered_counts_failures_and_quantiles_are_per_execution(self):
        trial, keys = self.inputs(PROFILE)
        points = list(self.points(trial, [(200,"read"), (200,"wrong-body"), (401,"http-error")]))
        points.append({"type":"Point", "metric":"dropped_iterations", "data":{"value":1, "tags":{
            "physical_trial_id":str(self.args.physical_id), "scenario":"reads"}}})
        samples, drops = read_points(self.raw(self.root/"raw", reversed(points)), trial)
        counts, errors = reconcile(trial, keys, samples, drops, csv.writer(io.StringIO()))
        self.assertTrue(errors)
        self.assertEqual([counts[k] for k in ("offered","started","reads","wrong_bodies","http_errors","dropped","missing_samples")], [4,3,1,1,1,1,1])
        self.assertEqual(counts["request_latency_ms"]["other"]["p50_ms"], 11.5)
        self.assertEqual(counts["request_latency_ms"]["all"]["p50_ms"], 11)
        samples[0].pop("read_assessments")
        counts, errors = reconcile(trial, keys, samples, drops, csv.writer(io.StringIO()))
        self.assertEqual((counts["unmatched"], counts["reads"]), (1, 0))

    def test_duplicates_cross_trial_points_and_overwritten_inputs_are_rejected(self):
        trial, keys = self.inputs(FEED)
        points = list(self.points(trial, [(200, "read")]))
        for poison in ("duplicate", "foreign", "uncorrelated", "missing-id", "setup"):
            bad = json.loads(json.dumps(points))
            if poison == "duplicate":
                bad.append(bad[0])
            elif poison == "foreign":
                bad[0]["data"]["tags"]["physical_trial_id"] = str(uuid4())
            elif poison == "uncorrelated":
                bad[0]["data"]["metadata"]["request_id"] += "0"
            elif poison == "missing-id":
                del bad[0]["data"]["metadata"]["request_id"]
            else:
                bad[1]["data"]["tags"]["method"] = "POST"
            with self.assertRaises(ValueError):
                read_points(self.raw(self.root/"raw", bad), trial)
        (self.args.bundle / "keys.json").write_text("[]")
        with self.assertRaises(ValueError):
            bundle(self.args.bundle)
        with self.assertRaises(ValueError):
            schedule(FEED, {**trial["load"], "seconds": 1}, len(keys))
        self.assertEqual({name for name in (PROFILE,FEED) if any(w["id"] == name for w in inventory_workloads())}, {PROFILE, FEED})

    def test_receipt_rechecks_committed_pages_and_preserves_partial_runs_in_mixed_csv(self):
        trial, keys = self.inputs(FEED)
        expected = self.reference(FEED, keys)
        base = {"physical_trial_id": str(self.args.physical_id), "trial_sha256": file_sha(self.args.bundle/"trial.json"),
                "expectations_sha256": canonical(expected), "source_commit":"a"*40, "freeze_sha256":"b"*64,
                "roles": {}, "live_sha256": "c"*64, "fixture_manifest_sha256":trial["identity"]["fixture_manifest_sha256"]}
        folder = self.root/"execution"
        with patch("read_trial.preflight", return_value=(base,expected)):
            admit(self.args, folder)
            (folder/"generator").mkdir()
            self.raw(folder/"generator/raw.json", self.points(trial, [(200,"read")]*4))
            finish(self.args, folder, 0, folder/"pass")
        with patch("read_trial.preflight", return_value=(base, expected[::-1])), self.assertRaisesRegex(ValueError, "retained"):
            finish(self.args, folder, 0, folder/"failure")
        good, bad = [(folder/s/"receipt.json") for s in ("pass", "failure")]
        self.assertIn("independent committed pages changed", " ".join(json.loads(bad.read_text())["errors"]))
        old = json.loads(good.read_text())
        old["identity"].update(physical_trial_id=str(uuid4()), pair_id="separate-edit", workload="conditional-tweet-edit", contenders=2)
        old["observation"] = dict(offered=2, started=2, commits=1, conflicts=1, other=0, dropped=0, missing_samples=0,
                                  request_latency_ms={"commit":{"p99_ms":1}, "conflict":{"p99_ms":2}})
        oldpath = self.root/"prior-edit.json"
        oldpath.write_text(json.dumps(old))
        rows = self.root/"mixed.csv"
        export([oldpath, good], rows)
        with rows.open() as stream:
            records = {r["workload"]:r for r in csv.DictReader(stream)}
        self.assertEqual(records[FEED]["reads"], "4")
        self.assertEqual(records["conditional-tweet-edit"]["reads"], "")
        self.assertEqual(records[FEED]["commit_p99_ms"], "")
        self.assertAlmostEqual(float(records[FEED]["read_p99_ms"]), 12.97)
        self.assertEqual(records["conditional-tweet-edit"]["conflict_p99_ms"], "2")
