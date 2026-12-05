#!/usr/bin/env python3
"""Tests for campaign/plan.py (stdlib unittest, no network, no stack, no k6).
    python3 testing/performance/k6/workloads/ai-stream-summarize/campaign/test_plan.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import plan as P  # noqa: E402

BASE_ENV = {"AI_CODE_FINGERPRINT": "testhead+clean"}


def ctx(**extra):
    env = dict(BASE_ENV)
    env.update(extra)
    return P.Ctx(env)


class Reconstruction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = P.build_runs(ctx())
        cls.by = lambda s, **kw: [r for r in s.runs if all(r[k] == v for k, v in kw.items())]

    def test_run_ids_unique_and_stable(self):
        ids = [r["run_id"] for r in self.runs]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids, [r["run_id"] for r in P.build_runs(ctx())])

    def test_historical_repetitions_match_results_md(self):
        # RESULTS.md 4.3: n=5 only on the knee cells, n=1 elsewhere, both stacks.
        expect = {"W0": {210, 225}, "W1": {190, 200, 210}, "W2": {125, 150}}
        for arm in ("async-pinned", "reactive"):
            for wl, knees in expect.items():
                cells = Counter(r["rps"] for r in self.by(group="primary", arm=arm, workload=wl))
                self.assertEqual(sorted(cells), P.jload("campaign.json")["grid_rps"])
                for rps, n in cells.items():
                    self.assertEqual(n, 5 if rps in knees else 1, (arm, wl, rps))

    def test_primary_historical_run_count(self):
        self.assertEqual(len(self.by(group="primary", arm="async-pinned")), 82)
        self.assertEqual(len(self.by(group="primary", arm="reactive")), 82)

    def test_historical_pins(self):
        for r in self.by(group="primary"):
            self.assertEqual((r["pool"], r["queue_capacity"], r["reject_policy"], r["tokens_per_response"]), (400, 4000, "abort", 150))
            self.assertEqual((r["ramp_s"], r["warmup_s"], r["main_s"], r["graceful_stop_s"]), (20, 60, 180, 60))
            self.assertEqual((r["prealloc_vus"], r["max_vus"]), (15000, 30000))
            self.assertEqual(r["calibration_tag"], "qwen-3.5-4b-mlxlm-v2")
            if r["workload"] == "W0":
                self.assertEqual((r["mock_itl_ms"], r["workload_variant"]), (11, "W0-equal"))

    def test_not_full_current_540(self):
        self.assertNotEqual(len(self.by(group="primary")), 540)
        self.assertTrue(all(r["rep"] <= 5 for r in self.runs))

    def test_handoff_arm_w0_is_complete_historical_grid_with_same_reps(self):
        w0 = self.by(group="primary", arm="async-handoff", workload="W0")
        base = self.by(group="primary", arm="async-pinned", workload="W0")
        self.assertEqual(sorted((r["rps"], r["rep"]) for r in w0), sorted((r["rps"], r["rep"]) for r in base))
        self.assertEqual(len(w0), 26)

    def test_handoff_targeted_w1_w2_match_baseline_reps(self):
        for wl, rates in {"W1": [190, 200, 210, 225], "W2": [125, 150, 175]}.items():
            ho = self.by(group="primary", arm="async-handoff", workload=wl)
            self.assertEqual(sorted({r["rps"] for r in ho}), rates)
            for rps in rates:
                base_n = len(self.by(group="primary", arm="async-pinned", workload=wl, rps=rps))
                self.assertEqual(len([r for r in ho if r["rps"] == rps]), base_n)

    def test_dispatch_flag_only_on_handoff_arm_and_pinned_stays_default(self):
        for r in self.runs:
            if r["arm"] == "async-handoff":
                self.assertEqual(r["jvm_args"], ["-Dapp.concurrency.stream.dispatch-mode=handoff"])
                self.assertEqual(r["expected_dispatch_mode"], "handoff")
            else:
                self.assertEqual(r["jvm_args"], [])
            if r["arm"] == "async-pinned":
                self.assertEqual(r["expected_dispatch_mode"], "pinned")
            if r["arm"] == "reactive":
                self.assertIsNone(r["expected_dispatch_mode"])

    def test_probes_match_results_md(self):
        out = self.by(group="probe-output")
        self.assertEqual({(r["tokens_per_response"], r["rps"]) for r in out}, {(t, x) for t in (64, 150, 400) for x in (100, 200, 400)})
        self.assertTrue(all(r["workload"] == "W1" and r["rep"] == 1 for r in out))
        buf = self.by(group="probe-buffered")
        self.assertTrue(all(r["transport"] == "buffered" and r["workload"] == "W1" for r in buf))
        self.assertEqual(Counter(r["rps"] for r in buf), {100: 6, 200: 6, 400: 6})  # 2 stacks x 3 reps

    def test_live_probe_uses_script_defaults(self):
        live = self.by(group="probe-live")
        self.assertEqual(len(live), 108)
        self.assertEqual({r["rps"] for r in live}, {2, 5, 10})
        self.assertEqual({r["prompt_variant"] for r in live}, {"short", "medium", "long"})
        self.assertTrue(all(r["backend"] == "live" and r["warmup_s"] == 30 and r["main_s"] == 60 for r in live))
        self.assertTrue(all(r["dispatch_mode"] != "handoff" for r in live))

    def test_pool_sweep_brackets_knees_for_three_pools(self):
        sweep = self.by(group="pool-sweep")
        self.assertEqual({r["pool"] for r in sweep}, {200, 400, 800})
        self.assertTrue(all(r["arm"] == "async-pinned" and r["rep"] <= 3 for r in sweep))
        for wl, res in {"W0": 1.84, "W1": 2.0, "W2": 2.9}.items():
            for pool in (200, 400, 800):
                rates = sorted({r["rps"] for r in sweep if r["workload"] == wl and r["pool"] == pool})
                knee = pool / res
                self.assertLess(min(rates), knee)
                self.assertGreater(max(rates), knee)

    def test_no_lognormal_load_ab(self):
        text = json.dumps(self.runs).lower() + (HERE / "campaign.json").read_text().lower()
        self.assertNotIn("lognormal", text.replace("-", "").replace("_", ""))

    def test_boot_groups_share_one_configuration(self):
        for key in {r["boot_key"] for r in self.runs}:
            grp = [r for r in self.runs if r["boot_key"] == key]
            for f in ("arm", "pool", "queue_capacity", "reject_policy", "tokens_per_response", "backend", "jvm_args"):
                self.assertEqual(len({json.dumps(r[f]) for r in grp}), 1, (key, f))

    def test_orders_are_contiguous_and_boots_are_not_interleaved(self):
        seen, last = [], None
        for r in self.runs:
            if r["boot_key"] != last:
                self.assertNotIn(r["boot_key"], seen, "boot group split across the run order")
                seen.append(r["boot_key"])
                last = r["boot_key"]
        self.assertEqual([r["order"] for r in self.runs], list(range(1, len(self.runs) + 1)))


class SweepLocking(unittest.TestCase):
    def test_locked_without_rates_refuses(self):
        sweep = json.loads((HERE / "pool-sweep.json").read_text())
        sweep["locked"] = True
        with self.assertRaises(SystemExit):
            P.build_runs(ctx(), sweep=sweep)

    def test_locked_explicit_rates_are_used_verbatim(self):
        sweep = json.loads((HERE / "pool-sweep.json").read_text())
        sweep["locked"] = True
        sweep["rates"] = {wl: {str(p): [11, 22] for p in (200, 400, 800)} for wl in ("W0", "W1", "W2")}
        runs = P.build_runs(ctx(), sweep=sweep)
        self.assertEqual({r["rps"] for r in runs if r["group"] == "pool-sweep"}, {11, 22})


class Commands(unittest.TestCase):
    def test_run_command_is_one_repetition_with_identity(self):
        r = next(x for x in P.build_runs(ctx()) if x["run_id"].endswith("r200.p400.k150.canonical.mock.n3") and x["workload"] == "W1" and x["arm"] == "reactive" and x["group"] == "primary")
        argv = P.run_argv(ctx(), r, "/tmp/x")
        j = " ".join(argv)
        for needle in ("--runs 1", "--first-run 3", "--ai-run-id " + r["run_id"], "--ai-graceful-stop 60", "--ai-ramp 20",
                       "--ai-prealloc-vus 15000", "--ai-max-vus 30000", "--results-root /tmp/x", "--duration 180s", "--warmup 60s"):
            self.assertIn(needle, j)
        self.assertNotIn("dispatch-mode", j.replace("--ai-dispatch-mode", ""))

    def test_live_prompt_text_is_forwarded(self):
        r = next(x for x in P.build_runs(ctx()) if x["group"] == "probe-live" and x["prompt_variant"] == "medium")
        argv = P.run_argv(ctx(), r, "/tmp/x")
        self.assertEqual(len(argv[argv.index("--ai-prompt") + 1]), 310)


class Estimate(unittest.TestCase):
    def test_estimate_includes_setup_and_drain(self):
        cfg = P.jload("campaign.json")
        runs = P.build_runs(ctx())
        est = P.estimate(cfg, runs, env={})
        self.assertGreater(est["worst_s"], est["typical_s"])
        self.assertGreater(est["fixed_s"], 0)
        run_s = sum(r["ramp_s"] + r["warmup_s"] + r["graceful_stop_s"] + r["main_s"] for r in runs)
        self.assertGreater(est["typical_s"], run_s)
        drain_delta = (est["assumptions"]["drain_worst_case_s"] - est["assumptions"]["drain_typical_s"]) * len(runs)
        self.assertAlmostEqual(est["worst_s"] - est["typical_s"], drain_delta, places=3)

    def test_env_override(self):
        cfg = P.jload("campaign.json")
        runs = P.build_runs(ctx())[:3]
        a = P.estimate(cfg, runs, env={})["worst_s"]
        b = P.estimate(cfg, runs, env={"AI_EST_BOOT_S": "1000"})["worst_s"]
        self.assertGreater(b, a)


class Preflight(unittest.TestCase):
    def test_live_inputs_missing_fail_clearly(self):
        runs = P.build_runs(ctx())
        errs = [m for s, m in P.preflight(ctx(), runs, P.jload("campaign.json"), probe_network=False) if s == "ERROR"]
        self.assertTrue(any("LIVE_LLM_BASE_URL" in m for m in errs), errs)
        self.assertTrue(any("LIVE_LLM_MODEL" in m for m in errs), errs)

    def test_live_remote_url_rejected(self):
        runs = P.build_runs(ctx())
        c = ctx(LIVE_LLM_BASE_URL="http://evil.example:8081", LIVE_LLM_MODEL="/nope")
        errs = " ".join(m for s, m in P.preflight(c, runs, P.jload("campaign.json"), probe_network=False) if s == "ERROR")
        self.assertIn("not a simple loopback URL", errs)
        self.assertIn("does not exist", errs)

    def test_loopback_grammar(self):
        for ok in ("http://localhost:8081", "http://127.0.0.1:8081", "http://[::1]:8081", "http://x.localhost:1/v1"):
            self.assertTrue(P.is_loopback_url(ok), ok)
        for bad in ("http://127.0.0.1@evil.com", "http://evil.com", "http://localhost.evil.com", "http://127.999.0.1", "http://localhost\\@evil.com"):
            self.assertFalse(P.is_loopback_url(bad), bad)

    def test_calibration_pin_checked(self):
        runs = P.build_runs(ctx())
        pf = P.preflight(ctx(), runs, P.jload("campaign.json"), probe_network=False)
        self.assertFalse(any("calibration" in m for s, m in pf if s == "ERROR"))


class ResumeAndLedger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cdir = Path(self.tmp.name)
        self.ctx = ctx()
        self.runs = P.build_runs(self.ctx)
        P.write_plan(self.cdir, self.ctx, self.runs, P.estimate(P.jload("campaign.json"), self.runs, env={}), "testhead+clean")
        self.rid = self.runs[0]["run_id"]

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *a):
        env = dict(os.environ, **BASE_ENV)
        return subprocess.run([sys.executable, str(HERE / "plan.py"), *a], capture_output=True, text=True, env=env)

    def end(self, status, attempt):
        return self.cli("end", "--campaign-dir", str(self.cdir), "--run-id", self.rid, "--attempt", str(attempt), "--status", status, "--exit-code", "0")

    def pending(self):
        r = self.cli("pending", "--campaign-dir", str(self.cdir))
        self.assertEqual(r.returncode, 0, r.stderr)
        return [l.split("\t")[1] for l in r.stdout.splitlines()]

    def test_everything_pending_initially(self):
        self.assertEqual(len(self.pending()), len(self.runs))

    def test_ok_run_is_skipped_failed_is_retried_then_exhausted(self):
        d1 = self.cli("begin", "--campaign-dir", str(self.cdir), "--run-id", self.rid).stdout.strip()
        self.assertTrue(d1.endswith("attempt-1"))
        self.end("failed", 1)
        self.assertIn(self.rid, self.pending())                      # failed -> retry
        d2 = self.cli("begin", "--campaign-dir", str(self.cdir), "--run-id", self.rid).stdout.strip()
        self.assertTrue(d2.endswith("attempt-2"))                     # NEW attempt dir
        self.assertTrue(Path(d1, "provenance.json").exists())         # prior evidence kept
        self.end("quarantined", 2)
        self.assertNotIn(self.rid, self.pending())                   # exhausted after AI_MAX_ATTEMPTS=2
        self.assertIn("exhausted  1", self.cli("status", "--campaign-dir", str(self.cdir)).stdout)

    def test_ok_run_not_rerun(self):
        self.cli("begin", "--campaign-dir", str(self.cdir), "--run-id", self.rid)
        self.end("ok", 1)
        self.assertNotIn(self.rid, self.pending())
        self.assertEqual(len(self.pending()), len(self.runs) - 1)

    def test_code_mismatch_blocks_resume_instead_of_mixing(self):
        self.cli("begin", "--campaign-dir", str(self.cdir), "--run-id", self.rid)
        self.end("ok", 1)
        env = dict(os.environ, AI_CODE_FINGERPRINT="otherhead+dirty")
        r = subprocess.run([sys.executable, str(HERE / "plan.py"), "pending", "--campaign-dir", str(self.cdir)], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 3)
        self.assertIn("new AI_CAMPAIGN_ID", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_config_mismatch_blocks_resume(self):
        self.cli("begin", "--campaign-dir", str(self.cdir), "--run-id", self.rid)
        self.end("ok", 1)
        env = dict(os.environ, **BASE_ENV, AI_BASE_URL="http://localhost:9999")
        r = subprocess.run([sys.executable, str(HERE / "plan.py"), "pending", "--campaign-dir", str(self.cdir)], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 3)

    def test_provenance_records_required_fields(self):
        d = self.cli("begin", "--campaign-dir", str(self.cdir), "--run-id", self.rid).stdout.strip()
        prov = json.loads(Path(d, "provenance.json").read_text())
        for k in ("run_id", "workload", "arm", "rps", "pool", "rep", "phase_secs", "command", "code_fp", "config_hash", "host", "started_utc", "status"):
            self.assertIn(k, prov)
        self.assertEqual(set(prov["phase_secs"]), {"ramp", "warmup", "quiet_gap_graceful_stop", "main", "drain_max"})
        self.assertIn("--ai-run-id " + self.rid, prov["command"])

    def test_replanning_after_a_recorded_run_resumes_instead_of_conflicting(self):
        # campaign_main re-plans from build_runs() on every invocation, while begin/end hash the plan.jsonl rows
        # (which also carry config_hash/code_fp/command). Both must hash the same or no resume is possible.
        self.cli("begin", "--campaign-dir", str(self.cdir), "--run-id", self.rid)
        self.end("ok", 1)
        r = self.cli("plan", "--campaign-dir", str(self.cdir), "--no-probe-network")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("resume state: done=1, retry=0, exhausted=0, missing=%d, conflict=0" % (len(self.runs) - 1), r.stdout)
        planned = {x["run_id"]: x for x in P.load_plan(self.cdir)}
        for x in self.runs[:20]:
            self.assertEqual(P.config_hash(self.ctx, x), P.config_hash(self.ctx, planned[x["run_id"]]))

    def test_boot_output_carries_handoff_flag_only_for_handoff(self):
        key = next(r["boot_key"] for r in self.runs if r["arm"] == "async-handoff")
        out = self.cli("boot", "--campaign-dir", str(self.cdir), "--boot-key", key).stdout
        self.assertIn("BOOT_JVM_ARGS=-Dapp.concurrency.stream.dispatch-mode=handoff", out)
        self.assertIn("BOOT_EXPECTED_DISPATCH=handoff", out)
        self.assertIn("BOOT_HANDOFF_MAILBOX_DEFAULT=32", out)
        key2 = next(r["boot_key"] for r in self.runs if r["arm"] == "async-pinned")
        out2 = self.cli("boot", "--campaign-dir", str(self.cdir), "--boot-key", key2).stdout
        self.assertIn("BOOT_JVM_ARGS=''", out2)
        self.assertIn("BOOT_EXPECTED_DISPATCH=pinned", out2)


class LiveEndpointFingerprint(unittest.TestCase):
    """LIVE_LLM_MODEL and LIVE_LLM_BASE_URL are part of the resume fingerprint of live runs only."""
    A = {"LIVE_LLM_MODEL": "/models/qwen3.5-4b-mlx-4bit", "LIVE_LLM_BASE_URL": "http://localhost:8081"}
    CHANGES = (("LIVE_LLM_MODEL", "/models/other-model"), ("LIVE_LLM_BASE_URL", "http://127.0.0.1:8082"))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cdir = Path(self.tmp.name)
        c = ctx(**self.A)
        self.runs = P.build_runs(c)
        P.write_plan(self.cdir, c, self.runs, P.estimate(P.jload("campaign.json"), self.runs, env={}), "testhead+clean")
        self.mock = next(r for r in self.runs if r["backend"] == "mock")
        self.live = next(r for r in self.runs if r["backend"] == "live")
        for r in (self.mock, self.live):                  # both recorded ok under endpoint A
            self.plan_cli(self.A, "begin", "--campaign-dir", str(self.cdir), "--run-id", r["run_id"])
            self.plan_cli(self.A, "end", "--campaign-dir", str(self.cdir), "--run-id", r["run_id"], "--attempt", "1",
                          "--status", "ok")

    def tearDown(self):
        self.tmp.cleanup()

    def plan_cli(self, live, *a, expect=0):
        env = {k: v for k, v in os.environ.items() if not k.startswith("LIVE_LLM_")}
        env.update(BASE_ENV)
        env.update(live)
        r = subprocess.run([sys.executable, str(HERE / "plan.py"), *a], capture_output=True, text=True, env=env)
        if expect is not None:
            self.assertEqual(r.returncode, expect, r.stderr)
        return r

    def state(self, live):
        return P.classify(ctx(**live), self.runs, P.read_ledger(self.cdir), "testhead+clean")

    def test_unchanged_endpoint_reuses_mock_and_live_runs(self):
        st = self.state(self.A)
        self.assertIn(self.mock["run_id"], st["done"])
        self.assertIn(self.live["run_id"], st["done"])
        self.assertEqual(st["conflict"], [])
        pending = self.plan_cli(self.A, "pending", "--campaign-dir", str(self.cdir)).stdout
        self.assertNotIn(self.live["run_id"], pending)
        self.assertNotIn(self.mock["run_id"], pending)

    def test_changed_model_or_url_rejects_prior_live_runs_and_keeps_mock_runs(self):
        for key, value in self.CHANGES:
            with self.subTest(changed=key):
                changed = dict(self.A, **{key: value})
                st = self.state(changed)
                self.assertIn(self.mock["run_id"], st["done"])           # mock evidence stays valid
                self.assertNotIn(self.live["run_id"], st["done"])        # live evidence is not reused
                self.assertEqual([c[0] for c in st["conflict"]], [self.live["run_id"]])
                # the runner refuses: it neither counts the old live run as done nor re-runs it into the same cells
                r = self.plan_cli(changed, "pending", "--campaign-dir", str(self.cdir), expect=3)
                self.assertEqual(r.stdout, "")
                self.assertIn(self.live["run_id"], r.stderr)
                self.assertNotIn(self.mock["run_id"], r.stderr)
                self.assertIn("Recorded mock runs are unaffected", r.stderr)
                self.assertEqual(self.plan_cli(changed, "plan", "--campaign-dir", str(self.cdir), "--no-probe-network",
                                               expect=None).returncode, 3)
                # restoring the recorded endpoint resumes with both runs reused
                self.assertEqual(self.state(self.A)["conflict"], [])

    def test_fingerprint_moves_for_live_runs_only(self):
        base = {r["run_id"]: P.config_hash(ctx(**self.A), r) for r in self.runs}
        for live in [dict(self.A, **{k: v}) for k, v in self.CHANGES] + [{}]:
            other = {r["run_id"]: P.config_hash(ctx(**live), r) for r in self.runs}
            for r in self.runs:
                if r["backend"] == "live":
                    self.assertNotEqual(base[r["run_id"]], other[r["run_id"]], (live, r["run_id"]))
                else:
                    self.assertEqual(base[r["run_id"]], other[r["run_id"]], (live, r["run_id"]))

    def test_provenance_records_the_live_endpoint(self):
        prov = json.loads((self.cdir / "runs" / self.live["run_id"] / "attempt-1" / "provenance.json").read_text())
        self.assertEqual(prov["live"]["model"], self.A["LIVE_LLM_MODEL"])
        self.assertEqual(prov["live"]["base_url"], self.A["LIVE_LLM_BASE_URL"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
