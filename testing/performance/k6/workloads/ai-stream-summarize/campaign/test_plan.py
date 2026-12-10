#!/usr/bin/env python3
"""Tests for campaign/plan.py (stdlib unittest, no network, no stack, no k6).
    python3 testing/performance/k6/workloads/ai-stream-summarize/campaign/test_plan.py
"""
import argparse
import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import plan as P  # noqa: E402

# Synthetic planner fixture for the reuse/transition unit tests.
REFERENCE_CONFIG = "test-fixtures/planner-reference.json"
load_config = P.jload
P.jload = lambda name: load_config(REFERENCE_CONFIG if name == "campaign.json" else name)
P.CAMPAIGN_CONFIGS["standard"] = ("campaign.json", "tweebyte-standard-v1")
FIXTURE_ENTRY = "import sys; import test_plan as t; sys.exit(t.P.main())"

BASE_ENV = {"AI_CODE_FINGERPRINT": "testhead+clean"}


def ctx(**extra):
    env = dict(BASE_ENV)
    env.update(extra)
    return P.Ctx(env)


def plan_cli(*args, **env):
    """plan.py as campaign.sh runs it, with the caller's AI_* / LIVE_LLM_* variables removed."""
    e = {k: v for k, v in os.environ.items() if not k.startswith(("AI_", "LIVE_LLM_"))}
    e.update(BASE_ENV)
    e.update(env)
    return subprocess.run([sys.executable, "-c", FIXTURE_ENTRY, *args], cwd=HERE,
                          capture_output=True, text=True, env=e)


def cells_of(plan_rows, group):
    """Cells a group needs, from plan rows (own runs + runs shared into its label): n and the owning groups."""
    out = {}
    for r in plan_rows:
        for label in r["labels"]:
            if label.endswith("." + group):
                k = (r["workload"], r["arm"], r["transport"], r["rps"], r["pool"], r["tokens_per_response"],
                     r["prompt_variant"], r["backend"])
                c = out.setdefault(k, dict(zip(("workload", "arm", "transport", "rps", "pool", "tokens_per_response",
                                                "prompt_variant", "backend"), k), n=0, owners=set()))
                c["n"] += 1
                c["owners"].add(r["group"])
    return list(out.values())


def plan_rows_for(c, runs=None, notes=None):
    """plan.jsonl rows (with labels) as write_plan writes them, without touching disk."""
    notes = notes if notes is not None else {}
    runs = runs if runs is not None else P.build_runs(c, notes=notes)
    extra = {}
    for rid, label in notes.get("aliases", []):
        extra.setdefault(rid, []).append(label)
    return [dict(r, labels=[r["campaign_label"], *extra.get(r["run_id"], [])]) for r in runs]


class Reconstruction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notes = {}
        cls.runs = P.build_runs(ctx(), notes=cls.notes)
        cls.plan_rows = plan_rows_for(ctx(), cls.runs, cls.notes)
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
        # RESULTS.md 4.4: W1 x tokens 64/150/400 x rps 100/200/400, n=1, both stacks. The 150-token cells are the same
        # configuration and protocol as primary cells (W1 never sends the W0-only mock_itl_ms), so they are served by
        # primary rep 1 under the probe-output label instead of being run twice.
        out = cells_of(self.plan_rows, "probe-output")
        self.assertEqual({(c["tokens_per_response"], c["rps"]) for c in out}, {(t, x) for t in (64, 150, 400) for x in (100, 200, 400)})
        self.assertTrue(all(c["workload"] == "W1" and c["n"] == 1 for c in out))
        shared = [c for c in out if c["tokens_per_response"] == 150]
        self.assertTrue(shared and all(c["owners"] == {"primary"} for c in shared))
        self.assertTrue(all(c["owners"] == {"probe-output"} for c in out if c["tokens_per_response"] != 150))
        self.assertEqual(len(self.by(group="probe-output")), 12)
        buf = self.by(group="probe-buffered")
        self.assertTrue(all(r["transport"] == "buffered" and r["workload"] == "W1" for r in buf))
        self.assertEqual(Counter(r["rps"] for r in buf), {100: 6, 200: 6, 400: 6})  # 2 stacks x 3 reps

    def test_live_probe_reproduces_the_11_retained_runs(self):
        live = self.by(group="probe-live")
        self.assertEqual(len(live), 11)
        n = Counter((r["prompt_variant"], r["arm"]) for r in live)
        self.assertEqual(n, {("short", "async-pinned"): 2, ("short", "reactive"): 2, ("medium", "async-pinned"): 2,
                             ("medium", "reactive"): 2, ("long", "async-pinned"): 1, ("long", "reactive"): 2})
        # same explicit, provisional settings on both stacks
        self.assertEqual({(r["workload"], r["transport"], r["rps"], r["warmup_s"], r["main_s"], r["backend"]) for r in live},
                         {("W1", "sse", 2, 30, 60, "live")})
        self.assertTrue(all(r["dispatch_mode"] != "handoff" for r in live))
        order = [r["prompt_variant"] for r in live if r["arm"] == "reactive"]
        self.assertEqual(order, sorted(order, key=["short", "medium", "long"].index), "short -> medium -> long")
        pl = P.jload("campaign.json")["probe_live"]
        self.assertIn("provisional", pl)
        self.assertTrue(all(v == "unknown" for v in pl["not_recorded_in_results_md"].values()))

    def test_pool_sweep_brackets_knees_for_three_pools(self):
        sweep = cells_of(self.plan_rows, "pool-sweep")
        self.assertEqual({c["pool"] for c in sweep}, {200, 400, 800})
        self.assertTrue(all(c["arm"] == "async-pinned" and c["n"] == 3 for c in sweep))
        for wl, res in {"W0": 1.84, "W1": 2.0, "W2": 2.9}.items():
            for pool in (200, 400, 800):
                rates = sorted(c["rps"] for c in sweep if c["workload"] == wl and c["pool"] == pool)
                knee = pool / res
                self.assertLess(min(rates), knee)
                self.assertGreater(max(rates), knee)
        # T=400 sweep cells coincide with primary or transition cells (same configuration): served, not re-run
        t400 = [c for c in sweep if c["pool"] == 400]
        self.assertEqual(sum(1 for c in t400 if c["owners"] != {"pool-sweep"}), 11)
        self.assertEqual(len(self.by(group="pool-sweep", pool=400)), 12)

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
        return subprocess.run([sys.executable, "-c", FIXTURE_ENTRY, *a], capture_output=True, text=True, env=env, cwd=HERE)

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
        r = subprocess.run([sys.executable, "-c", FIXTURE_ENTRY, "pending", "--campaign-dir", str(self.cdir)], capture_output=True, text=True, env=env, cwd=HERE)
        self.assertEqual(r.returncode, 3)
        self.assertIn("new AI_CAMPAIGN_ID", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_config_mismatch_blocks_resume(self):
        self.cli("begin", "--campaign-dir", str(self.cdir), "--run-id", self.rid)
        self.end("ok", 1)
        env = dict(os.environ, **BASE_ENV, AI_BASE_URL="http://localhost:9999")
        r = subprocess.run([sys.executable, "-c", FIXTURE_ENTRY, "pending", "--campaign-dir", str(self.cdir)], capture_output=True, text=True, env=env, cwd=HERE)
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
        r = subprocess.run([sys.executable, "-c", FIXTURE_ENTRY, *a], capture_output=True, text=True, env=env, cwd=HERE)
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


def transition_def(**kw):
    t = json.loads((HERE / "transition.json").read_text())
    t.update(kw)
    return t


class TransitionPoints(unittest.TestCase):
    """Matched MVC-pinned/WebFlux points on both sides of each H1 transition: proposed until the pilot locks them."""
    EXPECT = {"W0": [205, 210, 215, 220, 225, 230], "W1": [195, 200, 205, 210, 215],
              "W2": [120, 125, 130, 135, 140, 145, 150, 155]}
    BRACKET = {"W0": (210, 225), "W1": (200, 210), "W2": (125, 150)}

    @classmethod
    def setUpClass(cls):
        cls.notes = {}
        cls.runs = P.build_runs(ctx(), notes=cls.notes)
        cls.rows = plan_rows_for(ctx(), cls.runs, cls.notes)

    def test_proposal_covers_each_bracket_with_a_guard_point_on_both_sides(self):
        tr = self.notes["transition"]
        self.assertFalse(tr["locked"])
        self.assertEqual(tr["rates"], self.EXPECT)
        self.assertEqual((tr["reps"], tr["arms"], tr["pool"]), (5, ["async-pinned", "reactive"], 400))
        for wl, (lo, hi) in self.BRACKET.items():
            rates = tr["rates"][wl]
            self.assertTrue({lo, hi} <= set(rates))
            self.assertEqual((min(rates), max(rates)), (lo - 5, hi + 5))

    def test_every_point_has_the_same_explicit_repetitions_on_both_stacks(self):
        cells = cells_of(self.rows, "transition")
        self.assertEqual(len(cells), 2 * sum(len(v) for v in self.EXPECT.values()))
        for c in cells:
            self.assertEqual((c["n"], c["pool"], c["transport"], c["backend"], c["tokens_per_response"]),
                             (5, 400, "sse", "mock", 150))
        arms = {}
        for c in cells:
            arms.setdefault((c["workload"], c["rps"]), set()).add(c["arm"])
        self.assertTrue(all(a == {"async-pinned", "reactive"} for a in arms.values()), arms)

    def test_bracket_ends_are_the_historical_knee_cells_and_are_not_run_twice(self):
        for c in cells_of(self.rows, "transition"):
            lo, hi = self.BRACKET[c["workload"]]
            self.assertEqual(c["owners"], {"primary"} if c["rps"] in (lo, hi) else {"transition"}, c)
        own = [r for r in self.runs if r["group"] == "transition"]
        self.assertEqual(len(own), 130)
        self.assertEqual(Counter(r["arm"] for r in own), {"async-pinned": 65, "reactive": 65})
        shared = [d for d in self.notes["reuse"] if d["group"] == "transition"]
        self.assertEqual(len(shared), 12)  # 2 ends x 3 workloads x 2 arms
        self.assertTrue(all(d["decision"] == "reused" and d["source"] == "primary reps 1-5" and d["added_n"] == 0
                            for d in shared), shared)

    def test_dry_run_shows_the_proposed_rates_and_repeat_counts(self):
        est = P.estimate(P.jload("campaign.json"), self.runs, env={})
        text = P.render_plan(ctx(), self.runs, est, notes=self.notes)
        self.assertIn("transition points (PROPOSED, unlocked: lock after the pilot): T=400, arms async-pinned + reactive, "
                      "n=5 repetitions per arm and rate", text)
        self.assertIn("W0: historical H1 bracket 210-225; rates 205, 210 (shared), 215, 220, 225 (shared), 230", text)
        self.assertIn("W1: historical H1 bracket 200-210; rates 195, 200 (shared), 205, 210 (shared), 215", text)
        self.assertIn("W2: historical H1 bracket 125-150; rates 120, 125 (shared), 130, 135, 140, 145, 150 (shared), 155", text)
        with tempfile.TemporaryDirectory() as d:
            P.write_notes(Path(d), self.notes)
            rows = (Path(d) / "plan.transition.tsv").read_text().splitlines()
        self.assertEqual(rows[0], "workload\trate\tarms\treps\tlocked\thistorical_bracket")
        self.assertEqual(len(rows) - 1, 19)
        self.assertIn("W1\t205\tasync-pinned+reactive\t5\tfalse\t200-210", rows)

    def test_preflight_flags_the_unlocked_proposal(self):
        pf = P.preflight(ctx(), self.runs, P.jload("campaign.json"), probe_network=False, notes=self.notes)
        self.assertTrue(any(s == "WARN" and "transition points (transition.json) are PROPOSED, not locked" in m for s, m in pf))


class ReuseAcrossGroups(unittest.TestCase):
    """A cell with the same configuration and protocol runs once per repetition, whatever labels need it."""

    def test_locked_grid_rate_with_one_historical_rep_is_topped_up_not_rerun(self):
        notes = {}
        tr = transition_def(locked=True, rates={"W0": [200, 205], "W1": [195], "W2": [130]})
        runs = P.build_runs(ctx(), transition=tr, notes=notes)
        rows = plan_rows_for(ctx(), runs, notes)
        for arm in ("async-pinned", "reactive"):
            mine = [r for r in runs if (r["workload"], r["arm"], r["rps"], r["pool"]) == ("W0", arm, 200, 400)]
            self.assertEqual(sorted((r["group"], r["rep"]) for r in mine),
                             [("primary", 1)] + [("transition", k) for k in range(2, 6)])
        prim = [c for c in cells_of(rows, "primary") if (c["workload"], c["rps"], c["arm"]) in
                {("W0", 200, "async-pinned"), ("W0", 200, "reactive")}]
        self.assertEqual([c["n"] for c in prim], [1, 1])  # the historical repetition count is unchanged
        tran = [c for c in cells_of(rows, "transition") if (c["workload"], c["rps"]) == ("W0", 200)]
        self.assertEqual(len(tran), 2)
        self.assertTrue(all(c["n"] == 5 and c["owners"] == {"primary", "transition"} for c in tran), tran)
        ds = [d for d in notes["reuse"] if d["group"] == "transition" and d["cell"].startswith("W0 ") and " r200 " in d["cell"]]
        self.assertEqual(len(ds), 2)
        for d in ds:
            self.assertEqual((d["decision"], d["required_n"], d["shared_n"], d["added_n"], d["source"]),
                             ("topped-up", 5, 1, 4, "primary rep 1"))
        self.assertIn(("primary.W0.async-pinned.sse.r200.p400.k150.canonical.mock.n1", "tweebyte-standard-v1.transition"),
                      notes["aliases"])
        self.assertTrue(notes["transition"]["locked"])
        self.assertEqual(len([r for r in runs if r["group"] == "transition"]), 2 * (4 + 5 + 5 + 5))

    def test_a_later_group_needing_fewer_repetitions_reuses_without_adding(self):
        notes = {}
        P.build_runs(ctx(), notes=notes)
        d = next(x for x in notes["reuse"] if x["group"] == "pool-sweep" and x["cell"].startswith("W1 async-pinned sse r190 p400 "))
        self.assertEqual((d["decision"], d["required_n"], d["shared_n"], d["added_n"], d["source"]),
                         ("reused", 3, 3, 0, "primary reps 1-3"))
        self.assertEqual(len(d["source_run_ids"]), 3)

    def test_ignored_w0_only_parameters_are_reported(self):
        notes = {}
        P.build_runs(ctx(), notes=notes)
        ign = [d for d in notes["reuse"] if d["ignored_differences"]]
        self.assertEqual(len(ign), 6)  # probe-output 150-token cells: 3 rates x 2 stacks
        self.assertTrue(all(d["group"] == "probe-output" and d["cell"].startswith("W1 ")
                            and d["ignored_differences"] == ["mock_itl_ms"] for d in ign), ign)
        cfg, arms = P.jload("campaign.json"), P.jload("arms.json")

        def key(**kw):
            return P.protocol_key(P.make_run(ctx(), cfg, arms, arm="reactive", rps=100, **kw))
        # W0 sends mock_itl_ms and mock_tokens on every request: another value is another protocol (same W0 variant)
        self.assertNotEqual(key(group="primary", workload="W0", rep=1), key(group="probe-output", workload="W0", rep=1, mock_itl_ms=15))
        cfg2 = copy.deepcopy(cfg)
        cfg2["historical"]["mock_tokens"] = 64
        self.assertNotEqual(key(group="primary", workload="W0", rep=1),
                            P.protocol_key(P.make_run(ctx(), cfg2, arms, group="primary", workload="W0", arm="reactive", rps=100, rep=1)))
        self.assertEqual(key(group="primary", workload="W1", rep=1),
                         P.protocol_key(P.make_run(ctx(), cfg2, arms, group="primary", workload="W1", arm="reactive", rps=100, rep=1)))
        # W1 never sends it: same protocol, whatever the label or repetition
        self.assertEqual(key(group="primary", workload="W1", rep=1), key(group="probe-output", workload="W1", rep=3, mock_itl_ms=40))
        self.assertNotEqual(key(group="primary", workload="W1", rep=1), key(group="primary", workload="W1", rep=1, tokens=64))

    def test_aliases_point_at_planned_runs_and_other_labels(self):
        notes = {}
        runs = P.build_runs(ctx(), notes=notes)
        by = {r["run_id"]: r for r in runs}
        self.assertTrue(notes["aliases"])
        for rid, label in notes["aliases"]:
            self.assertIn(rid, by)
            self.assertNotEqual(by[rid]["campaign_label"], label)
        self.assertEqual(len(notes["aliases"]), len(set(notes["aliases"])))
        with tempfile.TemporaryDirectory() as d:
            P.write_notes(Path(d), notes)
            lines = [l for l in (Path(d) / "plan.reuse-map.tsv").read_text().splitlines() if not l.startswith("#")]
        self.assertEqual(lines, [f"{rid}\t{label}" for rid, label in notes["aliases"]])


class DefinitionErrorsRefuse(unittest.TestCase):
    def test_transition_rate_listed_twice_refuses(self):
        for locked in (True, False):
            with self.subTest(locked=locked):
                with self.assertRaises(SystemExit) as e:
                    P.build_runs(ctx(), transition=transition_def(locked=locked, rates={"W0": [205, 205], "W1": [195], "W2": [130]}))
                self.assertIn("transition rates for W0 list [205] more than once", str(e.exception))

    def test_locked_transition_without_rates_for_a_workload_refuses(self):
        with self.assertRaises(SystemExit) as e:
            P.build_runs(ctx(), transition=transition_def(locked=True, rates={"W0": [205], "W1": [195]}))
        self.assertIn("no explicit rates for W2", str(e.exception))

    def test_locked_sweep_rate_listed_twice_refuses(self):
        sweep = json.loads((HERE / "pool-sweep.json").read_text())
        sweep["locked"] = True
        sweep["rates"] = {wl: {str(p): [60, 70, 80] for p in (200, 400, 800)} for wl in ("W0", "W1", "W2")}
        sweep["rates"]["W2"]["200"] = [60, 70, 70, 80]
        with self.assertRaises(SystemExit) as e:
            P.build_runs(ctx(), sweep=sweep)
        self.assertIn("pool-sweep rates for W2 pool=200 list [70] more than once", str(e.exception))

    def test_same_cell_requested_twice_by_one_group_refuses(self):
        for block, key, value in (("probe_output", "rates", [100, 100, 200]),
                                  ("handoff", "targeted_rates", {"W1": [190, 200], "W2": [125, 125]})):
            with self.subTest(block=block):
                cfg = copy.deepcopy(P.jload("campaign.json"))
                cfg[block][key] = value
                with self.assertRaises(SystemExit) as e:
                    P.build_runs(ctx(), cfg=cfg)
                self.assertIn("requested twice", str(e.exception))


class RateCollisions(unittest.TestCase):
    def test_bracket_factors_rounding_to_one_rate_are_recorded_not_dropped(self):
        notes = {}
        runs = P.build_runs(ctx(), notes=notes)
        self.assertEqual(len(notes["collisions"]), 1, notes["collisions"])
        c = notes["collisions"][0]
        self.assertEqual((c["group"], c["workload"], c["pool"], c["rate"], c["factors"], c["planned_rates"], c["requested_points"]),
                         ("pool-sweep", "W2", 200, 70, [1.0, 1.05], [60, 65, 70, 75], 5))
        self.assertEqual(sorted({r["rps"] for r in runs if r["group"] == "pool-sweep" and r["workload"] == "W2" and r["pool"] == 200}),
                         [60, 65, 70, 75])
        text = P.render_plan(ctx(), runs, P.estimate(P.jload("campaign.json"), runs, env={}), notes=notes)
        self.assertIn("rate collisions (kept visible; nothing is dropped silently):", text)
        self.assertIn("bracket factors 1.0 and 1.05 of knee 68.97 both round to 70 rps (step 5)", text)
        pf = P.preflight(ctx(), runs, P.jload("campaign.json"), probe_network=False, notes=notes)
        self.assertTrue(any(s == "WARN" and "rate collision in pool-sweep W2 T=200" in m for s, m in pf))
        with tempfile.TemporaryDirectory() as d:
            P.write_notes(Path(d), notes)
            lines = (Path(d) / "plan.collisions.tsv").read_text().splitlines()
        self.assertEqual(lines[1:], ["pool-sweep\tW2\t200\t70\t1.0,1.05\t68.97\t5\t60,65,70,75\t5"])

    def test_explicit_rates_have_no_collision(self):
        sweep = json.loads((HERE / "pool-sweep.json").read_text())
        sweep["locked"] = True
        sweep["rates"] = {wl: {str(p): [60, 65, 70, 75, 80] for p in (200, 400, 800)} for wl in ("W0", "W1", "W2")}
        notes = {}
        P.build_runs(ctx(), sweep=sweep, notes=notes)
        self.assertEqual(notes["collisions"], [])
        self.assertTrue(notes["sweep_locked"])


class Completeness(unittest.TestCase):
    """Exhausted (or any not-ok) required runs keep the campaign INCOMPLETE: status exits 4, never 0."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cdir = Path(self.tmp.name)
        self.ctx = ctx(AI_CAMPAIGN_CONFIG="pilot")
        self.runs = P.build_runs(self.ctx)
        P.write_plan(self.cdir, self.ctx, self.runs, P.estimate(self.ctx.campaign_cfg(), self.runs, env={}), "testhead+clean")
        self.victim = self.runs[3]["run_id"]

    def tearDown(self):
        self.tmp.cleanup()

    def record(self, rid, attempt, status):
        r = next(x for x in self.runs if x["run_id"] == rid)
        with (self.cdir / "ledger.jsonl").open("a") as fh:
            fh.write(json.dumps({"run_id": rid, "attempt": attempt, "status": status, "exit_code": 0,
                                 "code_fp": "testhead+clean", "config_hash": P.config_hash(self.ctx, r)}) + "\n")

    def cli(self, cmd, **env):
        return plan_cli(cmd, "--campaign-dir", str(self.cdir), AI_CAMPAIGN_CONFIG="pilot", **env)

    def cells(self):
        lines = (self.cdir / "status.cells.tsv").read_text().splitlines()
        hdr = lines[0].split("\t")
        return [dict(zip(hdr, l.split("\t"))) for l in lines[1:]]

    def test_exhausted_run_keeps_the_campaign_incomplete_until_it_is_ok(self):
        for r in self.runs:
            if r["run_id"] != self.victim:
                self.record(r["run_id"], 1, "ok")
        self.record(self.victim, 1, "failed")
        self.record(self.victim, 2, "quarantined")
        s = self.cli("status")
        self.assertEqual(s.returncode, 4, s.stdout + s.stderr)
        n = len(self.runs)
        self.assertIn(f"INCOMPLETE: {n - 1}/{n} planned runs recorded ok (exhausted=1)", s.stdout)
        self.assertIn("exhausted runs are NOT retried automatically", s.stdout)
        self.assertIn(f"cells: {n - 1}/{n} complete", s.stdout)
        bad = [c for c in self.cells() if c["complete"] != "yes"]
        self.assertEqual([(c["required_n"], c["ok_n"], c["exhausted_n"], c["complete"]) for c in bad], [("1", "0", "1", "NO")])
        self.assertEqual(self.cli("pending").stdout, "")                    # exhausted: not retried by default
        more = self.cli("pending", AI_MAX_ATTEMPTS="3").stdout.splitlines()  # one more attempt allowed
        self.assertEqual([l.split("\t")[1] for l in more], [self.victim])
        s3 = self.cli("status", AI_MAX_ATTEMPTS="3")
        self.assertEqual(s3.returncode, 4)
        self.assertIn(f"INCOMPLETE: {n - 1}/{n} planned runs recorded ok (retry=1)", s3.stdout)
        self.record(self.victim, 3, "ok")
        s4 = self.cli("status")
        self.assertEqual(s4.returncode, 0, s4.stdout)
        self.assertIn(f"complete: all {n} planned runs recorded ok", s4.stdout)
        self.assertTrue(all(c["complete"] == "yes" for c in self.cells()))

    def test_nothing_recorded_is_incomplete_and_a_conflict_exits_3(self):
        s = self.cli("status")
        self.assertEqual(s.returncode, 4)
        n = len(self.runs)
        self.assertIn(f"INCOMPLETE: 0/{n} planned runs recorded ok (missing={n})", s.stdout)
        self.record(self.victim, 1, "ok")
        self.assertEqual(self.cli("status", AI_CODE_FINGERPRINT="otherhead+dirty").returncode, 3)

    def test_a_shared_run_that_is_not_ok_leaves_every_label_using_it_incomplete(self):
        notes = {}
        runs = P.build_runs(ctx(), notes=notes)
        rows = plan_rows_for(ctx(), runs, notes)
        shared = next(r for r in rows if len(r["labels"]) > 1)
        st = {"done": [r["run_id"] for r in rows if r is not shared], "retry": [], "exhausted": [shared["run_id"]],
              "missing": [], "conflict": []}
        bad = [c for c in P.cell_completeness(rows, st) if not c["complete"]]
        self.assertEqual(sorted(c["label"] for c in bad), sorted(shared["labels"]))
        self.assertTrue(all(c["exhausted_n"] == 1 for c in bad))
        ok, line = P.completeness(st, len(rows))
        self.assertFalse(ok)
        self.assertIn("exhausted=1", line)


class PilotDefinition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = ctx(AI_CAMPAIGN_CONFIG="pilot")
        cls.runs = P.build_runs(cls.c)

    def test_pilot_is_small_covers_all_three_arms_and_has_its_own_id(self):
        self.assertEqual(self.c.campaign_id, "tweebyte-pilot-v1")
        self.assertEqual(len(self.runs), 28)
        self.assertEqual(Counter(r["group"] for r in self.runs),
                         {"primary": 18, "pool-sweep": 2, "probe-buffered": 2, "probe-live": 6})
        self.assertTrue(all(r["campaign_label"].startswith("tweebyte-pilot-v1.") for r in self.runs))
        for wl, ends in {"W0": {210, 225}, "W1": {200, 210}, "W2": {125, 150}}.items():
            for arm in ("async-pinned", "async-handoff", "reactive"):
                self.assertEqual({r["rps"] for r in self.runs if r["group"] == "primary" and r["workload"] == wl
                                  and r["arm"] == arm}, ends, (wl, arm))
        self.assertEqual({r["prompt_variant"] for r in self.runs if r["backend"] == "live"}, {"short", "medium", "long"})
        self.assertLess(P.estimate(self.c.campaign_cfg(), self.runs, env={})["worst_s"], 4 * 3600)

    def test_one_buffered_run_per_stack_inside_the_existing_boots(self):
        buf = [r for r in self.runs if r["group"] == "probe-buffered"]
        self.assertEqual(sorted((r["stack"], r["arm"]) for r in buf), [("async", "async-pinned"), ("reactive", "reactive")])
        for r in buf:
            self.assertEqual((r["workload"], r["transport"], r["rps"], r["rep"], r["pool"], r["tokens_per_response"], r["backend"]),
                             ("W1", "buffered", 100, 1, 400, 150, "mock"))
            self.assertEqual(r["run_id"], f"probe-buffered.W1.{r['arm']}.buffered.r100.p400.k150.canonical.mock.n1")
            # it joins the stack's T=400 primary boot (after the primary runs); the pilot still has 7 JVM boots
            boot = [x for x in self.runs if x["boot_key"] == r["boot_key"]]
            self.assertEqual([x["group"] for x in boot][-1], "probe-buffered")
            self.assertTrue(any(x["group"] == "primary" for x in boot))
        self.assertEqual(P.estimate(self.c.campaign_cfg(), self.runs, env={})["boots"], 7)

    def test_pilot_runs_are_standard_runs_under_another_label(self):
        std = {r["run_id"]: r for r in P.build_runs(ctx())}
        for r in self.runs:
            twin = std.get(r["run_id"])
            self.assertIsNotNone(twin, r["run_id"])
            self.assertEqual({k: v for k, v in r.items() if k not in ("campaign_label", "order")},
                             {k: v for k, v in twin.items() if k not in ("campaign_label", "order")})
            self.assertNotEqual(P.config_hash(self.c, r), P.config_hash(ctx(), twin))  # never resumable across definitions

    def test_definition_marker_keeps_pilot_and_standard_apart(self):
        with tempfile.TemporaryDirectory() as d:
            r = plan_cli("plan", "--campaign-dir", d, "--no-probe-network")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads((Path(d) / P.DEFINITION_MARKER).read_text()),
                             {"config": "standard", "file": "campaign.json", "campaign_id": "tweebyte-standard-v1"})
            for args in (("plan", "--campaign-dir", d, "--no-probe-network"), ("pending", "--campaign-dir", d)):
                for env in ({"AI_CAMPAIGN_CONFIG": "pilot"}, {"AI_CAMPAIGN_CONFIG": "pilot", "AI_CAMPAIGN_ID": "tweebyte-standard-v1"}):
                    with self.subTest(cmd=args[0], env=env):
                        r = plan_cli(*args, **env)
                        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                        self.assertIn("Definitions never share a campaign directory", r.stderr)
            self.assertEqual(plan_cli("pending", "--campaign-dir", d).returncode, 0)

    def test_id_subcommand(self):
        self.assertEqual(plan_cli("id").stdout.strip(), "tweebyte-standard-v1")
        self.assertEqual(plan_cli("id", AI_CAMPAIGN_CONFIG="pilot").stdout.strip(), "tweebyte-pilot-v1")
        self.assertEqual(plan_cli("id", AI_CAMPAIGN_CONFIG="pilot", AI_CAMPAIGN_ID="mine").stdout.strip(), "mine")
        bad = plan_cli("id", AI_CAMPAIGN_CONFIG="bogus")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("unknown AI_CAMPAIGN_CONFIG", bad.stderr)


class EnvironmentPins(unittest.TestCase):
    REC = {"os": "Darwin", "os_version": "15.5", "os_build": "24F74", "kernel": "24.5.0", "cpu": "Apple M3 Pro",
           "memory_bytes": "38654705664", "somaxconn": "4096", "java": 'openjdk version "21.0.7" 2025-04-15',
           "java_home": "/jdk", "maven": "Apache Maven 3.9.9", "k6": "k6 v1.7.1 (go1.24.1, darwin/arm64)",
           "python": "3.12.4", "postgres": "postgres (PostgreSQL) 16.4", "redis": "Redis server v=7.4.1",
           "vault": "Vault v1.18.0", "curl": "curl 8.7.1", "code_fp": "testhead+clean", "mlx_lm": "0.31.3",
           "mlx": "0.31.2", "transformers": "5.0.0", "model_path": "/m", "model_revision": "hf-commit:" + "a" * 40}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cdir = Path(self.tmp.name)
        self.runs = P.build_runs(ctx())
        P.write_plan(self.cdir, ctx(), self.runs, P.estimate(P.jload("campaign.json"), self.runs, env={}), "testhead+clean")

    def tearDown(self):
        self.tmp.cleanup()

    def env_cmd(self, now, show=False):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(P, "collect_environment", return_value=dict(now)), mock.patch.dict(os.environ, BASE_ENV), \
                redirect_stdout(out), redirect_stderr(err):
            rc = P.cmd_env(argparse.Namespace(campaign_dir=str(self.cdir), show=show), ctx())
        return rc, out.getvalue(), err.getvalue()

    def test_first_run_records_and_a_resume_verifies(self):
        self.assertEqual(self.env_cmd(self.REC, show=True)[0], 0)
        self.assertFalse((self.cdir / "environment.json").exists())            # --show (the dry run) records nothing
        self.assertEqual(self.env_cmd(self.REC)[0], 0)
        self.assertEqual(json.loads((self.cdir / "environment.json").read_text()), self.REC)
        rc, out, _ = self.env_cmd(self.REC)
        self.assertEqual(rc, 0)
        self.assertIn("runtime environment matches", out)
        self.assertEqual(len((self.cdir / "environment.history.jsonl").read_text().splitlines()), 2)

    def test_a_changed_pinned_version_refuses_to_continue(self):
        self.env_cmd(self.REC)
        for key in ("java", "k6", "maven", "os_build", "postgres", "mlx_lm", "mlx", "transformers", "model_revision"):
            with self.subTest(key=key):
                rc, _, err = self.env_cmd(dict(self.REC, **{key: "changed"}))
                self.assertEqual(rc, 3)
                self.assertIn(f"{key}: recorded", err)
                self.assertIn("new AI_CAMPAIGN_ID", err)
        self.assertEqual(self.env_cmd(dict(self.REC, somaxconn="8192", python="3.13.0", kernel="x"))[0], 0)  # not pinned

    def test_live_only_versions_stop_mattering_once_every_live_run_is_ok(self):
        self.env_cmd(self.REC)
        c = ctx()
        with (self.cdir / "ledger.jsonl").open("a") as fh:
            for r in self.runs:
                if r["backend"] == "live":
                    fh.write(json.dumps({"run_id": r["run_id"], "attempt": 1, "status": "ok", "code_fp": "testhead+clean",
                                         "config_hash": P.config_hash(c, r)}) + "\n")
        self.assertEqual(self.env_cmd(dict(self.REC, mlx_lm="0.32.0", mlx="0.32.0", transformers="5.1.0",
                                           model_revision="other"))[0], 0)
        self.assertEqual(self.env_cmd(dict(self.REC, java="changed"))[0], 3)


class ModelRevision(unittest.TestCase):
    def test_revision_sources(self):
        self.assertEqual(P.model_revision(""), "unavailable")
        self.assertEqual(P.model_revision("/nonexistent/model"), "unavailable")
        with tempfile.TemporaryDirectory() as d:
            commit = "0123456789abcdef0123456789abcdef01234567"
            snap = Path(d, "models--mlx-community--Qwen3.5-4B-MLX-4bit", "snapshots", commit)
            snap.mkdir(parents=True)
            self.assertEqual(P.model_revision(str(snap)), "hf-commit:" + commit)
            m = Path(d, "Qwen3.5-4B-MLX-4bit")
            m.mkdir()
            (m / "config.json").write_text('{"a": 1}')
            (m / "model.safetensors").write_bytes(b"\0" * 64)
            r1 = P.model_revision(str(m))
            self.assertTrue(r1.startswith("content-digest:"), r1)
            self.assertEqual(P.model_revision(str(m)), r1)
            (m / "config.json").write_text('{"a": 2}')
            r2 = P.model_revision(str(m))
            self.assertNotEqual(r2, r1)                                       # metadata content
            (m / "model.safetensors").write_bytes(b"\0" * 65)
            self.assertNotEqual(P.model_revision(str(m)), r2)                 # weight file size

    def test_a_different_model_revision_moves_live_fingerprints_only(self):
        with tempfile.TemporaryDirectory() as d:
            m = Path(d, "Qwen3.5-4B-MLX-4bit")
            m.mkdir()
            (m / "config.json").write_text('{"a": 1}')
            live = {"LIVE_LLM_MODEL": str(m), "LIVE_LLM_BASE_URL": "http://127.0.0.1:8081"}
            c1 = ctx(**live)
            runs = P.build_runs(c1)
            before = {r["run_id"]: P.config_hash(c1, r) for r in runs}
            (m / "config.json").write_text('{"a": 2}')                        # same path, other model files
            c2 = ctx(**live)
            after = {r["run_id"]: P.config_hash(c2, r) for r in runs}
        self.assertNotEqual(c1.live_model_revision(), c2.live_model_revision())
        for r in runs:
            if r["backend"] == "live":
                self.assertNotEqual(before[r["run_id"]], after[r["run_id"]], r["run_id"])
            else:
                self.assertEqual(before[r["run_id"]], after[r["run_id"]], r["run_id"])


def fake_model(d: Path) -> dict:
    """A tiny model directory and a pin that matches it."""
    d.mkdir(parents=True, exist_ok=True)
    (d / "config.json").write_text('{"model_type": "qwen3_5"}')
    (d / "model.safetensors").write_bytes(b"\0" * 4096)
    return {"repo": "test/fake", "hf_revision": "f" * 40,
            "sha256": {n: hashlib.sha256((d / n).read_bytes()).hexdigest() for n in ("model.safetensors", "config.json")}}


class ModelPin(unittest.TestCase):
    """The live probe refuses any model but the repository's pin (testing/performance/README.md)."""

    def test_pin_matches_the_documented_pin(self):
        line = next(l for l in (P.REPO / "testing/performance/README.md").read_text().splitlines() if "**Model pin:**" in l)
        self.assertIn(P.MODEL_PIN["repo"], line)
        self.assertIn(f"Hugging Face revision `{P.MODEL_PIN['hf_revision']}`", line)
        for name, digest in P.MODEL_PIN["sha256"].items():
            self.assertIn(f"`{name}` sha256 `{digest}`", line)

    def test_check_model_pin(self):
        with tempfile.TemporaryDirectory() as d:
            m = Path(d, "copy")
            pin = fake_model(m)
            self.assertEqual(P.check_model_pin(str(m), pin), [])
            (m / "config.json").write_text('{"model_type": "other"}')
            self.assertEqual([p.split()[0] for p in P.check_model_pin(str(m), pin)], ["config.json"])
            (m / "model.safetensors").unlink()
            self.assertIn("model.safetensors is missing", P.check_model_pin(str(m), pin))
            snap = Path(d, "models--x", "snapshots", "1" * 40)
            spin = fake_model(snap)
            spin["hf_revision"] = "1" * 40
            self.assertEqual(P.check_model_pin(str(snap), spin), [])
            spin["hf_revision"] = "2" * 40
            self.assertTrue(any("not the pinned revision" in p for p in P.check_model_pin(str(snap), spin)))
            # the repository pin itself: a fake model never matches it
            self.assertEqual(len(P.check_model_pin(str(snap))), 3)

    def test_preflight_refuses_an_unpinned_model(self):
        with tempfile.TemporaryDirectory() as d:
            pin = fake_model(Path(d))
            c = ctx(LIVE_LLM_BASE_URL="http://127.0.0.1:8081", LIVE_LLM_MODEL=d)
            runs = P.build_runs(c)
            errs = [m for s, m in P.preflight(c, runs, c.campaign_cfg(), probe_network=False) if s == "ERROR"]
            self.assertTrue(any("is not the pinned mlx-community/Qwen3.5-4B-MLX-4bit revision 32f3e8ecf654" in m
                                and "model.safetensors sha256" in m for m in errs), errs)
            with mock.patch.object(P, "MODEL_PIN", pin):
                errs = [m for s, m in P.preflight(c, runs, c.campaign_cfg(), probe_network=False) if s == "ERROR"]
            self.assertFalse(any("pinned" in m for m in errs), errs)


class NativeOnlyPreflight(unittest.TestCase):
    """Docker k6, a non-native topology and remote inference are refused; the old override switches do nothing."""
    LEGACY = {"AI_ALLOW_NON_NATIVE_LOCAL": "1", "AI_ALLOW_NON_LOCAL_LLM": "1"}

    def errors(self, **env):
        c = ctx(**self.LEGACY, **env)
        return [m for s, m in P.preflight(c, P.build_runs(c), c.campaign_cfg(), probe_network=False) if s == "ERROR"]

    def test_docker_k6_is_refused(self):
        errs = self.errors(AI_K6_MODE="docker")
        self.assertTrue(any("AI_K6_MODE=docker" in m and "host k6 only" in m for m in errs), errs)

    def test_non_native_topology_is_refused(self):
        for topo in ("all-docker", "local-app"):
            with self.subTest(topology=topo):
                errs = self.errors(TOPOLOGY=topo)
                self.assertTrue(any(f"TOPOLOGY={topo}: the campaign runs only TOPOLOGY=native-local" in m for m in errs), errs)

    def test_remote_model_url_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            for url in ("http://192.168.1.20:8081", "https://api.example.com", "http://host.docker.internal:8081"):
                with self.subTest(url=url):
                    errs = self.errors(LIVE_LLM_BASE_URL=url, LIVE_LLM_MODEL=d)
                    self.assertTrue(any("not a simple loopback URL" in m and "never uses remote inference" in m
                                        for m in errs), errs)

    def test_native_settings_raise_none_of_these(self):
        with tempfile.TemporaryDirectory() as d:
            pin = fake_model(Path(d))
            with mock.patch.object(P, "MODEL_PIN", pin):
                joined = " ".join(self.errors(LIVE_LLM_BASE_URL="http://127.0.0.1:8081", LIVE_LLM_MODEL=d))
        for needle in ("AI_K6_MODE", "TOPOLOGY", "loopback", "LIVE_LLM_MODEL", "LIVE_LLM_BASE_URL"):
            self.assertNotIn(needle, joined)

    def test_pilot_preflight_needs_the_live_inputs_too(self):
        c = ctx(AI_CAMPAIGN_CONFIG="pilot")
        errs = " ".join(m for s, m in P.preflight(c, P.build_runs(c), c.campaign_cfg(), probe_network=False) if s == "ERROR")
        self.assertIn("LIVE_LLM_BASE_URL is not set", errs)


class ScopedDependencyArgs(unittest.TestCase):
    def test_tool_user_url_only_on_w2_and_model_url_only_on_live_runs(self):
        c = ctx(LIVE_LLM_BASE_URL="http://127.0.0.1:8081/", AI_USER_SERVICE_URL="http://127.0.0.1:19091/")
        seen = Counter()
        for r in P.build_runs(c):
            argv = P.run_argv(c, r, "/tmp/x")
            tool = argv[argv.index("--ai-tool-user-url") + 1] if "--ai-tool-user-url" in argv else None
            model = argv[argv.index("--ai-live-model-url") + 1] if "--ai-live-model-url" in argv else None
            self.assertEqual(tool, "http://127.0.0.1:19091/users/summary/" + P.BENCH_USER_ID if r["workload"] == "W2" else None,
                             r["run_id"])
            self.assertEqual(model, "http://127.0.0.1:8081/v1/models" if r["backend"] == "live" else None, r["run_id"])
            seen[(tool is not None, model is not None)] += 1
        self.assertTrue(seen[(True, False)] and seen[(False, True)] and seen[(False, False)])
        self.assertEqual(seen[(True, True)], 0)

    def test_default_user_service_url(self):
        self.assertEqual(ctx().tool_user_url(), "http://localhost:9091/users/summary/" + P.BENCH_USER_ID)
        self.assertEqual(ctx(USER_SERVICE_URL="http://localhost:9191").tool_user_url(),
                         "http://localhost:9191/users/summary/" + P.BENCH_USER_ID)


class PublicGrid(unittest.TestCase):
    def test_complete_primary_grid_matches_all_arms(self):
        cfg = load_config("campaign.json")
        runs = P.build_runs(ctx(), cfg=cfg)
        expected = {(workload, arm, rps, rep)
                    for workload, rates in cfg["grid_rps_by_workload"].items()
                    for arm in ("async-pinned", "async-handoff", "reactive")
                    for rps in rates
                    for rep in range(1, cfg["primary"]["reps_by_cell"][workload].get(str(rps), 1) + 1)}
        actual = {(r["workload"], r["arm"], r["rps"], r["rep"])
                  for r in runs if r["group"] == "primary"}
        self.assertEqual(actual, expected)
        self.assertEqual({r["group"] for r in runs},
                         {"primary", "probe-buffered", "probe-output", "pool-sweep", "probe-live"})
        self.assertEqual(len(runs), len({r["run_id"] for r in runs}))
        self.assertEqual(len(expected), sum(1 for r in runs if r["group"] == "primary"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
