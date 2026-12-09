#!/usr/bin/env python3
"""Planner for the standard AI-streaming benchmark campaign (stdlib only).

Plans, records and resumes runs. It computes NO statistics: ingest/report/plot stay in the Java
analysis module. The bash orchestrator (campaign.sh) calls this tool; operators normally only run

    testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign

Subcommands (all but `id` take --campaign-dir):
  plan        write plan.jsonl / plan.tsv / plan.summary.txt / plan.*.tsv and print them (the dry-run)
  pending     TSV of runs still to execute (missing or retryable-failed), in execution order
  boot        KEY=VALUE shell assignments for one boot group
  argv        NUL-separated run_bench.sh argv for one run (exactly what gets executed and recorded)
  begin       open an attempt directory + provenance.json (status=running), print the attempt dir
  end         close an attempt: provenance.json status + append ledger.jsonl
  status      ledger summary + per-cell completeness; exit 4 while any planned run is not ok
  preflight   static input checks; non-zero when a required input is missing
  env         record (first run) or verify (resume) the pinned runtime versions in environment.json
  id          print the campaign id for the selected definition (AI_CAMPAIGN_CONFIG, AI_CAMPAIGN_ID)

AI_CAMPAIGN_CONFIG=standard (campaign.json, id tweebyte-standard-v1) or pilot (pilot.json, id tweebyte-pilot-v1).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKLOAD_DIR = HERE.parent
REPO = WORKLOAD_DIR.parents[4]
# Pilot-local pin: this detached pilot worktree runs the installed Homebrew k6 v2.4.0.
# Focused SSE and W2 driver fixtures pass on it; the upstream campaign pin remains v1.7.1.
PINNED_K6 = "2.4.0"
ARM_ORDER = ["async-pinned", "async-handoff", "reactive"]
# plan.jsonl columns computed from a run row (never part of its configuration hash)
DERIVED_PLAN_FIELDS = ("order", "config_hash", "code_fp", "command", "labels")
# Earlier groups run a shared cell's repetitions first; later groups reuse them (see schedule()).
GROUP_ORDER = ["primary", "transition", "probe-output", "probe-buffered", "pool-sweep", "probe-live"]
# Campaign definitions selectable with AI_CAMPAIGN_CONFIG. Each has its own default campaign id, so the
# pilot's evidence lives in its own directory and never enters the standard campaign.
CAMPAIGN_CONFIGS = {"standard": ("campaign.json", "tweebyte-standard-v1"), "pilot": ("pilot.json", "tweebyte-pilot-v1"),
                    "handoff-completion": ("handoff-completion.json", "tweebyte-article-handoff-completion-v1"),
                    "controlled-followup": ("controlled-followup.json", "tweebyte-article-controlled-followup-v1"),
                    "live-handoff-integration": ("live-handoff-integration.json", "tweebyte-article-live-handoff-integration-v1")}
DEFINITION_MARKER = "campaign-definition.json"
# The seeded W2 tool user (prepare.py seed) and the request parameters only W0 sends (/mock-stream query).
BENCH_USER_ID = "00000000-0000-0000-0000-000000000001"
W0_ONLY_FIELDS = ("mock_tokens", "mock_itl_ms")
# Exit status of `status` when not every planned run is recorded ok.
INCOMPLETE_EXIT = 4
# The repository's model pin (testing/performance/README.md, "Model pin"). The live probe refuses any other model;
# test_plan.py keeps this copy equal to the README line.
MODEL_PIN = {"repo": "mlx-community/Qwen3.5-4B-MLX-4bit", "hf_revision": "32f3e8ecf65426fc3306969496342d504bfa13f3",
             "sha256": {"model.safetensors": "5fb9acd0246866381cf8c5c354c6db1019f6498eec4ccb4f5edcc71ffeacb2db",
                        "config.json": "f3efc81b2ea8d96a45301037d3ccccbcccdef44a961845c87f286aaddbc6eaaa"}}


def jload(name: str):
    return json.loads((HERE / name).read_text())


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    h.update(p.read_bytes())
    return h.hexdigest()


# --------------------------------------------------------------------------- configuration

class Ctx:
    """Everything that is environment-derived. Defaults mirror run.sh."""

    def __init__(self, env=None):
        e = env if env is not None else os.environ
        self.env = e
        self.config_name = e.get("AI_CAMPAIGN_CONFIG") or "standard"
        if self.config_name not in CAMPAIGN_CONFIGS:
            raise SystemExit(f"unknown AI_CAMPAIGN_CONFIG={self.config_name!r}; expected one of {sorted(CAMPAIGN_CONFIGS)}")
        self.config_file, default_id = CAMPAIGN_CONFIGS[self.config_name]
        self.campaign_id = e.get("AI_CAMPAIGN_ID") or default_id
        self.user_service_url = e.get("AI_USER_SERVICE_URL") or e.get("USER_SERVICE_URL") or "http://localhost:9091/"
        self.base_url = e.get("AI_BASE_URL", "http://localhost:9092")
        self.actuator_url = e.get("AI_ACTUATOR_URL", self.base_url + "/actuator/prometheus")
        self.k6_mode = e.get("AI_K6_MODE", "local")
        self.compose_network = e.get("AI_COMPOSE_NETWORK", "tweebyte_default")
        self.target_container = e.get("AI_TARGET_CONTAINER", "tweebyte-tweet-service-1")
        self.k6_image = e.get("AI_K6_DOCKER_IMAGE", "grafana/k6:1.7.1")
        self.readiness_grace = e.get("AI_READINESS_GRACE", "5")
        self.prom_poll_secs = e.get("AI_PROM_POLL_SECS", "1")
        self.live_max_tokens = int(e.get("LIVE_LLM_MAX_TOKENS", "0") or 0)
        # The live model endpoint. Part of the resume fingerprint of LIVE runs only (config_hash).
        self.live_llm_model = e.get("LIVE_LLM_MODEL", "")
        self.live_llm_base_url = e.get("LIVE_LLM_BASE_URL", "")
        self.max_attempts = int(e.get("AI_MAX_ATTEMPTS", "2"))
        self.pool_sweep_file = Path(e["AI_POOL_SWEEP_FILE"]) if e.get("AI_POOL_SWEEP_FILE") else HERE / "pool-sweep.json"
        self.transition_file = Path(e["AI_TRANSITION_FILE"]) if e.get("AI_TRANSITION_FILE") else HERE / "transition.json"

    def campaign_cfg(self) -> dict:
        """The selected campaign definition (campaign.json, or pilot.json for AI_CAMPAIGN_CONFIG=pilot)."""
        if not hasattr(self, "_cfg"):
            self._cfg = jload(self.config_file)
        return self._cfg

    def live_model_revision(self) -> str:
        """Revision of LIVE_LLM_MODEL (computed once); part of the live runs' fingerprint only."""
        if not hasattr(self, "_live_rev"):
            self._live_rev = model_revision(self.live_llm_model)
        return self._live_rev

    def tool_user_url(self) -> str:
        return self.user_service_url.rstrip("/") + "/users/summary/" + BENCH_USER_ID

    def live_model_url(self) -> str:
        return (self.live_llm_base_url.rstrip("/") or "<LIVE_LLM_BASE_URL unset>") + "/v1/models"


def round_step(x: float, step: int) -> int:
    return max(step, int(round(x / step)) * step)


def sweep_rates(sweep: dict, workload: str, pool: int, collisions: list | None = None) -> list[int]:
    """Explicit locked/operator rates win; otherwise bracket the estimated knee T / residency.

    Rate collisions are never dropped silently: a duplicate in an explicit list refuses to plan, and bracket
    factors that round to the same rate are appended to `collisions` (shown by the dry run and preflight)."""
    explicit = sweep.get("rates", {}).get(workload, {}).get(str(pool))
    if explicit:
        rates = [int(r) for r in explicit]
        dups = sorted({r for r in rates if rates.count(r) > 1})
        if dups:
            raise SystemExit(f"pool-sweep rates for {workload} pool={pool} list {dups} more than once: {rates}; "
                             "each rate is one bracket point, so write every rate once")
        return sorted(rates)
    if sweep.get("locked"):
        raise SystemExit(f"pool-sweep is locked but has no explicit rates for {workload} pool={pool}; "
                         "set rates after the pilot or unlock the file")
    knee = pool / float(sweep["assumed_residency_s"][workload])
    step = int(sweep.get("rate_step", 5))
    by_rate: dict[int, list[float]] = {}
    for f in sweep["bracket_factors"]:
        by_rate.setdefault(round_step(knee * f, step), []).append(f)
    for rate, factors in sorted(by_rate.items()):
        if len(factors) > 1 and collisions is not None:
            collisions.append({"group": "pool-sweep", "workload": workload, "pool": pool, "rate": rate,
                               "factors": factors, "knee": round(knee, 2), "step": step,
                               "planned_rates": sorted(by_rate), "requested_points": len(sweep["bracket_factors"])})
    return sorted(by_rate)


def make_run(ctx: Ctx, cfg: dict, arms: dict, *, group, workload, arm, rps, rep, pool=None, tokens=None,
             transport="sse", prompt="canonical", backend="mock", warmup_s=None, main_s=None,
             mock_itl_ms=None, prealloc="", maxvus="") -> dict:
    h = cfg["historical"]
    a = arms["arms"][arm]
    pool = h["pool"] if pool is None else pool
    tokens = h["tokens_per_response"] if tokens is None else tokens
    label = f"{ctx.campaign_id}.{group}"
    mock_itl = h["mock_itl_ms"] if mock_itl_ms is None else mock_itl_ms
    variant = workload if workload != "W0" else ("W0-equal" if mock_itl <= 20 else "W0-long")
    r = OrderedDict(
        group=group, campaign_label=label, workload=workload, workload_variant=variant, arm=arm,
        stack=a["stack"], dispatch_mode=a["dispatch_mode"], transport=transport, rps=rps, pool=pool,
        queue_capacity=h["queue_capacity"], reject_policy=h["reject_policy"], tokens_per_response=tokens,
        mock_tokens=h["mock_tokens"], mock_itl_ms=mock_itl, prompt_variant=prompt, backend=backend, rep=rep,
        ramp_s=h["ramp_s"], warmup_s=h["warmup_s"] if warmup_s is None else warmup_s,
        main_s=h["main_s"] if main_s is None else main_s, graceful_stop_s=h["graceful_stop_s"],
        prealloc_vus=prealloc, max_vus=maxvus, calibration_tag=h["calibration_tag"],
        jvm_args=list(a["jvm_args"]), expected_dispatch_mode=a["dispatch_mode"] or None,
    )
    r["run_id"] = ".".join([group, workload, arm, transport, f"r{rps}", f"p{pool}", f"k{tokens}",
                            prompt, backend, f"n{rep}"])
    r["boot_key"] = "|".join([arm, f"p{pool}", f"q{r['queue_capacity']}", r["reject_policy"],
                              f"k{tokens}", backend])
    return r


def load_optional(spec, default_file: Path) -> dict:
    """A campaign definition's `pool_sweep` / `transition` entry: true = the shared file (pool-sweep.json /
    transition.json or its AI_* override), false = none, a dict = an inline definition (used by the pilot)."""
    if spec is False:
        return {"arms": []}
    if isinstance(spec, dict):
        return spec
    return json.loads(default_file.read_text())


def transition_rates(tr: dict) -> dict[str, list[int]]:
    """Proposed (unlocked) or locked rates of the matched MVC-pinned/WebFlux transition points.

    Unlocked, each workload gets every `step` rate of its historical H1 bracket [lo, hi] (both ends included)
    plus `guard_points` rates beyond each end. Locked, the explicit `rates` are used verbatim; a locked file
    without explicit rates for a workload, or a rate listed twice, refuses to plan."""
    explicit = tr.get("rates") or {}
    out: dict[str, list[int]] = {}
    for wl in tr.get("workloads", ["W0", "W1", "W2"]):
        if explicit.get(wl):
            rates = [int(x) for x in explicit[wl]]
            dups = sorted({r for r in rates if rates.count(r) > 1})
            if dups:
                raise SystemExit(f"transition rates for {wl} list {dups} more than once: {rates}")
            out[wl] = sorted(rates)
            continue
        if tr.get("locked"):
            raise SystemExit(f"transition is locked but has no explicit rates for {wl}; set them after the pilot or unlock")
        if wl not in tr.get("historical_bracket", {}):
            continue
        lo, hi = (int(x) for x in tr["historical_bracket"][wl])
        step, guards = int(tr.get("step", 5)), int(tr.get("guard_points", 1))
        inner = set(range(lo, hi, step)) | {hi}
        out[wl] = sorted({lo - k * step for k in range(1, guards + 1)} | inner | {hi + k * step for k in range(1, guards + 1)})
    return out


def build_runs(ctx: Ctx, cfg=None, arms=None, sweep=None, transition=None, notes: dict | None = None) -> list[dict]:
    """Every run to execute, in boot order.

    Each group states the cells it needs and how many repetitions (requirements). schedule() turns them into
    runs: a cell with the same configuration and protocol in several groups runs ONCE per repetition and is
    shared by every group that needs it. `notes` (optional) receives the rate collisions, the sharing decisions
    and the alias map (run -> extra campaign labels), which the dry run and the manifest files report."""
    cfg = cfg or ctx.campaign_cfg()
    arms = arms or jload("arms.json")
    if sweep is None:
        sweep = load_optional(cfg.get("pool_sweep", True), ctx.pool_sweep_file)
    if transition is None:
        transition = load_optional(cfg.get("transition", True), ctx.transition_file)
    notes = notes if notes is not None else {}
    notes["collisions"] = []
    notes["transition"] = {}
    notes["sweep_locked"] = bool(sweep.get("locked"))
    notes["sweep_source"] = ("inline in " + ctx.config_file) if isinstance(cfg.get("pool_sweep"), dict) \
        else ctx.pool_sweep_file.name
    if ctx.config_name == "controlled-followup":
        source = Path(ctx.env.get("AI_FROZEN_ORIGINAL_PLAN", ""))
        if not source.is_file() or sha256_file(source) != cfg["frozen_source_sha256"]:
            raise SystemExit("Missing or changed frozen original plan; refusing to run.")
        rows = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
        index = {r["run_id"]: r for r in rows}
        supp = Path(ctx.env.get("AI_FROZEN_SUPPLEMENT_PLAN", ""))
        if not supp.is_file() or sha256_file(supp) != cfg["supplement_source_sha256"]:
            raise SystemExit("Missing or changed frozen supplement plan; refusing to run.")
        supp_rows = [json.loads(line) for line in supp.read_text().splitlines() if line.strip()]
        recovery_ids = cfg["supplement_pick_ids"]
        index.update({r["run_id"]: r for r in supp_rows if r["run_id"] in recovery_ids})
        rows.extend(r for r in supp_rows if r["run_id"] in recovery_ids)
        ids = cfg["frozen_pick_ids"] + recovery_ids
        if len(index) != len(rows) or len(set(ids)) != len(ids) or set(ids) - index.keys():
            raise SystemExit("Non-unique or unknown frozen run IDs.")
        notes.update(reuse=[], aliases=[], sweep_locked=True)
        picked = []
        for i, rid in enumerate(ids, 1):
            run = {k: v for k, v in index[rid].items() if k not in DERIVED_PLAN_FIELDS}
            if run["backend"] != "mock":
                raise SystemExit("Controlled follow-up accepts only original mock rows.")
            run["campaign_label"] = f'{ctx.campaign_id}.{run["group"]}'
            if rid in recovery_ids:
                # A fresh service boot for each transport recovery. This changes scheduling only.
                run["boot_key"] += f"|isolated-{rid}-r{run['rps']}"
            picked.append({**run, "order": i})
        return picked
    h = cfg["historical"]
    by_wl = cfg.get("grid_rps_by_workload", {})

    def grid_for(wl):
        return by_wl.get(wl, cfg["grid_rps"])
    pv = dict(prealloc=h["prealloc_vus"], maxvus=h["max_vus"])
    empty = {"arms": []}
    reqs: list[tuple[str, int, dict]] = []

    def need(group, n, **kw):
        if n > 0:
            reqs.append((group, int(n), kw))

    def reps(wl, rps):
        return h["reps_by_cell"].get(wl, {}).get(str(rps), h["default_reps"])

    # 1. historical W0/W1/W2 on original MVC and WebFlux (RESULTS.md 4.2/4.3 repetitions): the 108-cell baseline
    for arm in h["arms"]:
        for wl in h["workloads"]:
            for rps in grid_for(wl):
                need("primary", reps(wl, rps), workload=wl, arm=arm, rps=rps, **pv)
    # 2. new MVC handoff arm: full historical W0 grid + targeted W1/W2 against the same baselines
    ho = cfg["handoff"]
    targeted = {"W0": grid_for("W0") if ho.get("w0_rates", "grid") == "grid" else ho["w0_rates"],
                **{k: v for k, v in ho["targeted_rates"].items()}}
    for wl in ["W0", "W1", "W2"]:
        for rps in targeted.get(wl, []):
            need("primary", reps(wl, rps), workload=wl, arm=ho["arm"], rps=rps, **pv)
    # 3. matched MVC-pinned/WebFlux points on both sides of each H1 transition (lock after the pilot)
    if transition.get("arms"):
        rates = transition_rates(transition)
        notes["transition"] = {"locked": bool(transition.get("locked")), "rates": rates, "reps": int(transition["reps"]),
                               "arms": list(transition["arms"]), "pool": h["pool"],
                               "historical_bracket": transition.get("historical_bracket", {})}
        for wl, wl_rates in rates.items():
            for arm in transition["arms"]:
                for rps in wl_rates:
                    need("transition", int(transition["reps"]), workload=wl, arm=arm, rps=rps, **pv)
    # 4. output-length probe (RESULTS.md 4.4; run.sh output-token-scout leaves ITL at its 40 ms default)
    po = cfg.get("probe_output", empty)
    for arm in po["arms"]:
        for tok in po["tokens"]:
            for wl in po["workloads"]:
                for rps in po["rates"]:
                    need("probe-output", po["reps"], workload=wl, arm=arm, rps=rps, tokens=tok, mock_itl_ms=40, **pv)
    # 5. buffered probe (RESULTS.md 4.5; run.sh buffered-rep)
    pb = cfg.get("probe_buffered", empty)
    for arm in pb["arms"]:
        for wl in pb["workloads"]:
            for rps in pb["rates"]:
                need("probe-buffered", pb["reps"], workload=wl, arm=arm, rps=rps, transport="buffered",
                     mock_itl_ms=40, **pv)
    # 6. pool sweep T=200/400/800 on the baseline MVC arm; rates bracket the knees, lockable after the pilot
    for arm in sweep["arms"]:
        for pool in sweep["pools"]:
            for wl in sweep.get("workloads", ["W0", "W1", "W2"]):
                for rps in sweep_rates(sweep, wl, pool, notes["collisions"]):
                    need("pool-sweep", int(sweep["runs_per_cell"]), workload=wl, arm=arm, rps=rps, pool=pool, **pv)
    # 7. low-rate live prompt-length probe: RESULTS.md 4.6 retained one or two runs per stack and prompt size
    pl = cfg.get("probe_live", empty)
    live_tokens = ctx.live_max_tokens or pl.get("default_live_max_tokens", 200)
    for arm in pl["arms"]:
        for wl in pl["workloads"]:
            for prompt in pl["prompts"]:
                for rps in pl["rates"]:
                    n = pl.get("reps_by_prompt_arm", {}).get(prompt, {}).get(arm, pl.get("reps", 1))
                    need("probe-live", n, workload=wl, arm=arm, rps=rps, tokens=live_tokens, prompt=prompt,
                         backend="live", mock_itl_ms=40, warmup_s=pl["warmup_s"], main_s=pl["main_s"])
    runs, notes["reuse"], notes["aliases"] = schedule(ctx, cfg, arms, reqs)
    return order_runs(runs)


def protocol_key(r: dict) -> str:
    """What a run measures, without its group, label and repetition number. W1/W2 never send the W0-only
    /mock-stream parameters (mock_tokens, mock_itl_ms), so those do not distinguish W1/W2 protocols."""
    skip = {"group", "campaign_label", "run_id", "rep", "order", "boot_key", *DERIVED_PLAN_FIELDS}
    if r["workload"] != "W0":
        skip.update(W0_ONLY_FIELDS)
    return json.dumps({k: v for k, v in r.items() if k not in skip}, sort_keys=True)


def cell_label(r: dict) -> str:
    return (f"{r['workload']} {r['arm']} {r['transport']} r{r['rps']} p{r['pool']} k{r['tokens_per_response']} "
            f"{r['prompt_variant']} {r['backend']}")


def schedule(ctx: Ctx, cfg: dict, arms: dict, reqs: list[tuple[str, int, dict]]):
    """One run per (configuration+protocol, repetition), shared by every group that needs that cell.

    Groups are served in GROUP_ORDER. The first group that needs a cell runs repetitions 1..n under its own
    label; a later group with a higher requirement adds only the missing repetitions; every group's cell is
    repetitions 1..n_group, and repetitions run under another label are aliased into it (plan.reuse-map.tsv,
    read by the analysis ingest). The same cell requested twice by ONE group is a definition error (a rate
    listed twice) and refuses to plan. Returns (runs, decisions, aliases)."""
    by_key: dict[str, list[tuple[str, int, dict, dict]]] = OrderedDict()
    for group, n, kw in reqs:
        tmpl = make_run(ctx, cfg, arms, group=group, rep=1, **kw)
        by_key.setdefault(protocol_key(tmpl), []).append((group, n, kw, tmpl))
    runs, decisions, aliases = [], [], []
    for items in by_key.values():
        items.sort(key=lambda it: GROUP_ORDER.index(it[0]))   # stable: definition order within a group
        groups = [it[0] for it in items]
        dup = sorted({g for g in groups if groups.count(g) > 1})
        if dup:
            raise SystemExit(f"cell {cell_label(items[0][3])} is requested twice by {dup}: a rate listed twice?")
        owner: dict[int, dict] = {}
        made = 0
        for group, n, kw, tmpl in items:
            for rep in range(made + 1, n + 1):
                r = make_run(ctx, cfg, arms, group=group, rep=rep, **kw)
                runs.append(r)
                owner[rep] = r
            added = n - made if n > made else 0
            shared = [owner[k] for k in range(1, n + 1) if owner[k]["group"] != group]
            for s in shared:
                aliases.append((s["run_id"], tmpl["campaign_label"]))
            if group != items[0][0]:
                ignored = (sorted(f for f in W0_ONLY_FIELDS if tmpl[f] != items[0][3][f])
                           if tmpl["workload"] != "W0" else [])
                src = OrderedDict()
                for s in shared:
                    src.setdefault(s["group"], []).append(s["rep"])
                decisions.append({
                    "group": group, "cell": cell_label(tmpl), "required_n": n, "shared_n": len(shared), "added_n": added,
                    "decision": "reused" if added == 0 else "topped-up",
                    "source": ", ".join(f"{g} reps {min(v)}-{max(v)}" if len(v) > 1 else f"{g} rep {v[0]}"
                                        for g, v in src.items()),
                    "source_run_ids": [s["run_id"] for s in shared], "alias_label": tmpl["campaign_label"],
                    "ignored_differences": ignored,
                    "reason": ("same configuration and protocol already planned; not run twice"
                               + (f"; {added} extra repetition(s) run under {group}" if added else "")),
                })
            made = max(made, n)
    return runs, decisions, aliases


PROMPT_ORDER = {"canonical": 0, "short": 1, "medium": 2, "long": 3}


def order_runs(runs: list[dict]) -> list[dict]:
    """Group by JVM boot so each boot serves every run that shares its configuration.
    Live boots last (they need the operator's model server); tokens 150 before 64/400; pool 400 first.
    Live prompts run short -> medium -> long, so the long prompt (which saturates the model server and
    times out) cannot leave a backlog in front of the shorter prompts."""
    def key(r):
        pool_rank = {400: 0, 200: 1, 800: 2}.get(r["pool"], 3)
        tok_rank = {150: 0, 64: 1, 400: 2}.get(r["tokens_per_response"], 3)
        return (1 if r["backend"] == "live" else 0, tok_rank, pool_rank, ARM_ORDER.index(r["arm"]),
                GROUP_ORDER.index(r["group"]), r["workload"], r["transport"],
                PROMPT_ORDER.get(r["prompt_variant"], len(PROMPT_ORDER)), r["prompt_variant"], r["rps"], r["rep"])
    out = sorted(runs, key=key)
    for i, r in enumerate(out, start=1):
        r["order"] = i
    return out


# --------------------------------------------------------------------------- commands + fingerprints

def run_argv(ctx: Ctx, r: dict, results_root: str, run_bench: str | None = None) -> list[str]:
    rb = run_bench or str(REPO / "testing/performance/k6/run_bench.sh")
    a = [rb, "--workload", "ai-stream-summarize", "--base-url", ctx.base_url, "--actuator-url", ctx.actuator_url,
         "--concurrencies", str(r["rps"]), "--runs", "1", "--first-run", str(r["rep"]),
         "--warmup", f"{r['warmup_s']}s", "--duration", f"{r['main_s']}s", "--collect-resources", "1",
         "--auto-prepare", "1", "--mode", ctx.k6_mode, "--compose-network", ctx.compose_network,
         "--target-container", ctx.target_container, "--docker-image", ctx.k6_image,
         "--ai-workload", r["workload"], "--ai-workload-variant", r["workload_variant"],
         "--ai-mock-tokens", str(r["mock_tokens"]), "--ai-mock-itl-ms", str(r["mock_itl_ms"]),
         "--ai-tokens-per-response", str(r["tokens_per_response"]), "--ai-prompt-variant", r["prompt_variant"],
         "--ai-backend", r["backend"], "--ai-transport", r["transport"], "--ai-target-rps", str(r["rps"]),
         "--ai-pool-size-tag", str(r["pool"]), "--ai-stack-tag", r["stack"],
         "--ai-reject-policy-tag", r["reject_policy"], "--ai-calibration-tag", r["calibration_tag"],
         "--ai-campaign", r["campaign_label"], "--readiness-grace", ctx.readiness_grace,
         "--prom-poll-secs", ctx.prom_poll_secs, "--ai-dispatch-mode", r["dispatch_mode"] or "",
         "--ai-run-id", r["run_id"], "--ai-ramp", str(r["ramp_s"]), "--ai-graceful-stop", str(r["graceful_stop_s"]),
         "--results-root", results_root]
    if r["prompt_variant"] != "canonical":
        prompts = jload("prompts.json")
        a += ["--ai-prompt", prompts[r["prompt_variant"]]]
    if r["prealloc_vus"]:
        a += ["--ai-prealloc-vus", str(r["prealloc_vus"])]
    if r["max_vus"]:
        a += ["--ai-max-vus", str(r["max_vus"])]
    # scoped dependency checks: only W2 needs the tool user (user-service), only live runs need the model
    if r["workload"] == "W2":
        a += ["--ai-tool-user-url", ctx.tool_user_url()]
    if r["backend"] == "live":
        a += ["--ai-live-model-url", ctx.live_model_url()]
    return a


def config_hash(ctx: Ctx, r: dict) -> str:
    """Effective configuration: every field that changes what is measured, plus the pins.

    Live runs also carry the model endpoint (LIVE_LLM_MODEL, LIVE_LLM_BASE_URL): a different model or server
    makes the recorded live runs a conflict instead of reusable evidence. Mock runs never read those variables,
    so their fingerprint is unchanged by them and recorded mock runs stay valid."""
    cfg = ctx.campaign_cfg()
    # Rows read back from plan.jsonl also carry fields DERIVED from the row; hashing them would make a
    # planned row and its recorded run differ, and every resume would report a false conflict.
    eff = {k: v for k, v in r.items() if k not in DERIVED_PLAN_FIELDS}
    eff["_pins"] = {"calibration_sha256": cfg["calibration_sha256"], "k6": PINNED_K6, "mode": ctx.k6_mode,
                    "base_url": ctx.base_url, "image": ctx.k6_image if ctx.k6_mode == "docker" else ""}
    if r.get("backend") == "live":
        eff["_live_endpoint"] = {"model": ctx.live_llm_model, "base_url": ctx.live_llm_base_url,
                                 "model_revision": ctx.live_model_revision()}
    return sha256_text(json.dumps(eff, sort_keys=True))[:16]


def sha256_stream(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_model_pin(path: str, pin: dict | None = None) -> list[str]:
    """Differences between the model directory and the repository's model pin; [] when it matches.

    The pinned files' sha256 are always compared (model.safetensors is about 2.5 GB: a few seconds). When the
    path is a Hugging Face cache snapshot, its commit must also be the pinned revision."""
    pin = pin or MODEL_PIN
    p = Path(path)
    problems = []
    m = re.search(r"/snapshots/([0-9a-f]{40})/?$", str(p.resolve()))
    if m and m.group(1) != pin["hf_revision"]:
        problems.append(f"Hugging Face snapshot {m.group(1)[:12]} is not the pinned revision {pin['hf_revision'][:12]}")
    for name, want in pin["sha256"].items():
        f = p / name
        if not f.is_file():
            problems.append(f"{name} is missing")
            continue
        got = sha256_stream(f)
        if got != want:
            problems.append(f"{name} sha256 {got[:12]}.. != pinned {want[:12]}..")
    return problems


def model_revision(path: str) -> str:
    """A revision id for an on-disk MLX model directory, cheap to compute.

    A Hugging Face cache snapshot path (.../snapshots/<40-hex commit>) yields that commit. Otherwise (an LM Studio
    or copied directory, which keeps no revision metadata) a digest over the metadata files' contents and every
    file's name and size is returned. 'unavailable' when the directory does not exist."""
    p = Path(path) if path else None
    if not p or not p.is_dir():
        return "unavailable"
    m = re.search(r"/snapshots/([0-9a-f]{40})/?$", str(p.resolve()))
    if m:
        return "hf-commit:" + m.group(1)
    h = hashlib.sha256()
    for f in sorted(x for x in p.rglob("*") if x.is_file() and not x.name.startswith(".")):
        rel = f.relative_to(p).as_posix()
        h.update(f"{rel}\0{f.stat().st_size}\0".encode())
        if f.suffix in (".json", ".jinja", ".txt", ".model") and f.stat().st_size < 4_000_000:
            h.update(f.read_bytes())
    return "content-digest:" + h.hexdigest()[:16]


def code_fingerprint() -> str:
    """git HEAD + a digest of every tracked change and untracked file outside generated outputs."""
    override = os.environ.get("AI_CODE_FINGERPRINT")
    if override:
        return override
    def git(*a):
        return subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True).stdout
    head = git("rev-parse", "HEAD").strip() or "no-git"
    diff = git("diff", "HEAD", "--", ".")
    untracked = git("ls-files", "--others", "--exclude-standard")
    ub = b""
    for f in sorted(untracked.splitlines()):
        p = REPO / f
        if p.is_file():
            ub += f.encode() + b"\0" + p.read_bytes()
    dirty = sha256_text(diff + hashlib.sha256(ub).hexdigest()) if (diff or untracked) else "clean"
    return f"{head[:12]}+{dirty[:12]}"


# --------------------------------------------------------------------------- ledger

def read_ledger(cdir: Path) -> list[dict]:
    p = cdir / "ledger.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


def classify(ctx: Ctx, runs: list[dict], ledger: list[dict], code_fp: str) -> dict:
    """done | retry | exhausted | missing | conflict per run id."""
    by: dict[str, list[dict]] = {}
    for e in ledger:
        by.setdefault(e["run_id"], []).append(e)
    out = {"done": [], "retry": [], "exhausted": [], "missing": [], "conflict": []}
    for r in runs:
        ch = config_hash(ctx, r)
        entries = by.get(r["run_id"], [])
        same = [e for e in entries if e.get("config_hash") == ch and e.get("code_fp") == code_fp]
        if entries and len(same) != len(entries):
            stale = [e for e in entries if e not in same][0]
            out["conflict"].append((r["run_id"], stale.get("code_fp"), stale.get("config_hash"), code_fp, ch))
        elif any(e["status"] == "ok" for e in same):
            out["done"].append(r["run_id"])
        elif len(same) >= ctx.max_attempts:
            out["exhausted"].append(r["run_id"])
        elif same:
            out["retry"].append(r["run_id"])
        else:
            out["missing"].append(r["run_id"])
    return out


def completeness(st: dict, total: int) -> tuple[bool, str]:
    """A campaign is complete only when EVERY planned run is recorded ok. Exhausted runs never count as done."""
    if len(st["done"]) == total and not st["conflict"]:
        return True, f"complete: all {total} planned runs recorded ok"
    parts = [f"{k}={len(st[k])}" for k in ("exhausted", "retry", "missing", "conflict") if st[k]]
    return False, f"INCOMPLETE: {len(st['done'])}/{total} planned runs recorded ok ({', '.join(parts)})"


# --------------------------------------------------------------------------- estimate

def estimate(cfg: dict, runs: list[dict], env=None) -> dict:
    e = dict(cfg["estimate_assumptions"])
    env = env if env is not None else os.environ
    for k in list(e):
        if k.startswith("_"):
            continue
        v = env.get("AI_EST_" + k.upper())
        if v:
            e[k] = float(v)
    boots = OrderedDict()
    for r in runs:
        boots.setdefault(r["boot_key"], 0)
        boots[r["boot_key"]] += 1

    def run_secs(r, drain):
        return r["ramp_s"] + r["warmup_s"] + r["graceful_stop_s"] + r["main_s"] + drain + e["per_run_overhead_s"]
    fixed = e["infra_up_s"] + e["analysis_build_and_ingest_s"] + len(boots) * (e["boot_s"] + e["teardown_s"])
    worst = fixed + sum(run_secs(r, e["drain_worst_case_s"]) for r in runs)
    typical = fixed + sum(run_secs(r, e["drain_typical_s"]) for r in runs)
    return {"assumptions": e, "boots": len(boots), "runs": len(runs), "fixed_s": fixed,
            "worst_s": worst, "typical_s": typical}


def fmt_hms(secs: float) -> str:
    secs = int(round(secs))
    return f"{secs // 3600}h{(secs % 3600) // 60:02d}m ({secs / 3600:.1f} h)"


# --------------------------------------------------------------------------- static preflight

LOOPBACK_RE = None


def is_loopback_url(raw: str) -> bool:
    octet = r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
    host = (r"(?:localhost|127\." + octet + r"\." + octet + r"\." + octet + r"|\[::1\]"
            r"|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.localhost)")
    return bool(re.fullmatch(r"https?://" + host + r"(?::[0-9]+)?(?:/[A-Za-z0-9._~/-]*)?", raw or "",
                             re.IGNORECASE | re.ASCII))


def k6_version(k6: str) -> str | None:
    try:
        out = subprocess.run([k6, "version"], capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"k6 v(\d+\.\d+\.\d+)", out)
        return m.group(1) if m else None
    except Exception:
        return None


def collision_text(c: dict) -> str:
    return (f"rate collision in {c['group']} {c['workload']} T={c['pool']}: bracket factors "
            f"{' and '.join(str(x) for x in c['factors'])} of knee {c['knee']} both round to {c['rate']} rps (step {c['step']}); "
            f"the cell has {len(c['planned_rates'])} distinct rates {c['planned_rates']}, not {c['requested_points']}. "
            "Set explicit rates when locking the sweep")


def java_version(env) -> str | None:
    """`java -version` first line of JAVA_HOME's java (or PATH java); None when absent."""
    jh = env.get("JAVA_HOME", "")
    java = str(Path(jh) / "bin" / "java") if jh else shutil.which("java")
    if not java or not os.path.exists(java):
        return None
    try:
        out = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=20)
        return ((out.stderr or out.stdout).strip().splitlines() or [""])[0]
    except Exception:
        return None


def java_major(version_line: str | None) -> int | None:
    m = re.search(r'version "(\d+)', version_line or "")
    return int(m.group(1)) if m else None


def preflight(ctx: Ctx, runs: list[dict], cfg: dict, probe_network=True, notes: dict | None = None) -> list[tuple[str, str]]:
    """[(severity, message)]. severity 'ERROR' blocks a real run; 'WARN' is informational.

    The campaign measures ONE native-local Mac: host JVMs, host k6, host Postgres/Redis/Vault and, for the live
    probe only, Qwen3.5-4B-MLX-4bit served on the same host by mlx_lm.server. Docker k6, a non-native topology and
    a non-loopback model URL are refused outright (the legacy run.sh profiles keep their override switches)."""
    f: list[tuple[str, str]] = []
    env = ctx.env
    notes = notes or {}
    cal = WORKLOAD_DIR / "calibration" / "calibration.json"
    if not cal.exists():
        f.append(("ERROR", f"calibration file missing: {cal}"))
    elif sha256_file(cal) != cfg["calibration_sha256"]:
        f.append(("ERROR", f"calibration.json sha256 {sha256_file(cal)[:12]}.. != pinned {cfg['calibration_sha256'][:12]}.."))
    if env.get("TOPOLOGY", "native-local") != "native-local":
        f.append(("ERROR", f"TOPOLOGY={env.get('TOPOLOGY')}: the campaign runs only TOPOLOGY=native-local "
                           "(host JVMs, host Postgres/Redis/Vault, no Docker)"))
    if ctx.k6_mode != "local":
        f.append(("ERROR", f"AI_K6_MODE={ctx.k6_mode}: the campaign runs host k6 only (no Docker on the measured path)"))
    else:
        k6 = env.get("K6_BIN") or shutil.which("k6") or ("/opt/homebrew/bin/k6" if os.path.exists("/opt/homebrew/bin/k6") else "")
        if not k6:
            f.append(("ERROR", f"k6 not found (need v{PINNED_K6}); set K6_BIN or `brew install k6`"))
        else:
            v = k6_version(k6)
            if v != PINNED_K6:
                f.append(("ERROR", f"k6 at {k6} is v{v}, the repo pins v{PINNED_K6}"))
    if env.get("AI_MANAGE_STACK", "1") != "1":
        f.append(("WARN", "AI_MANAGE_STACK!=1: the runner will not start the stack; each boot still verifies the "
                          "listeners are host processes"))
    if not shutil.which("curl"):
        f.append(("ERROR", "curl not found"))
    jv = java_version(env)
    if jv is None:
        f.append(("ERROR", "no JDK found; the campaign pins JDK 21 (set JAVA_HOME; see testing/performance/README.md pins)"))
    elif java_major(jv) != 21:
        f.append(("ERROR", f"JDK is '{jv}'; the services build and run on JDK 21 only (set JAVA_HOME to a JDK 21)"))
    if not shutil.which("mvn") and not (WORKLOAD_DIR / "analysis" / "target" / "analysis-0.0.1-SNAPSHOT.jar").exists():
        f.append(("ERROR", "need Maven (or a built analysis jar) to ingest and report"))
    if platform.system() == "Darwin":
        try:
            n = int(subprocess.run(["sysctl", "-n", "kern.ipc.somaxconn"], capture_output=True, text=True).stdout.strip() or 0)
            if n < 4096:
                f.append(("ERROR", f"kern.ipc.somaxconn={n}; canonical is 4096 (sudo sysctl -w kern.ipc.somaxconn=4096)"))
        except Exception:
            f.append(("WARN", "could not read kern.ipc.somaxconn"))
        if not shutil.which("lsof"):
            f.append(("ERROR", "lsof not found: each boot verifies that the measured ports are host processes, not Docker"))
    else:
        f.append(("WARN", f"host is {platform.system()}, not the recorded macOS native-local rig; results from it must not be pooled"))
    # arms / sweep / transition
    for a in {r["arm"] for r in runs}:
        if a not in jload("arms.json")["arms"]:
            f.append(("ERROR", f"unknown arm {a}"))
    if any(r["group"] == "pool-sweep" for r in runs) and not notes.get("sweep_locked"):
        f.append(("WARN", f"pool-sweep rates ({notes.get('sweep_source', ctx.pool_sweep_file.name)}) are UNLOCKED candidates; "
                          "lock them after the pilot (explicit rates + locked=true) before the full campaign"))
    tr = notes.get("transition") or {}
    if tr.get("rates") and not tr.get("locked"):
        f.append(("WARN", f"transition points ({ctx.transition_file.name}) are PROPOSED, not locked: "
                          + "; ".join(f"{wl} {', '.join(map(str, r))}" for wl, r in tr["rates"].items())
                          + f" x {' + '.join(tr['arms'])} x n={tr['reps']}. Lock them after the pilot"))
    for c in notes.get("collisions", []):
        f.append(("WARN", collision_text(c)))
    # live setup: native-local only
    if any(r["backend"] == "live" for r in runs):
        base, model = env.get("LIVE_LLM_BASE_URL", ""), env.get("LIVE_LLM_MODEL", "")
        if not base:
            f.append(("ERROR", "live probe: LIVE_LLM_BASE_URL is not set (host-local mlx_lm.server, e.g. http://127.0.0.1:8081)"))
        elif not is_loopback_url(base):
            f.append(("ERROR", f"live probe: LIVE_LLM_BASE_URL='{base}' is not a simple loopback URL; the campaign never "
                               "uses remote inference"))
        if not model:
            f.append(("ERROR", "live probe: LIVE_LLM_MODEL is not set (on-disk Qwen3.5-4B-MLX-4bit directory served by mlx_lm.server)"))
        elif not Path(model).exists():
            f.append(("ERROR", f"live probe: LIVE_LLM_MODEL path does not exist on this host: {model}"))
        else:
            bad = check_model_pin(model)
            if bad:
                f.append(("ERROR", f"live probe: LIVE_LLM_MODEL {model} is not the pinned {MODEL_PIN['repo']} revision "
                                   f"{MODEL_PIN['hf_revision'][:12]} (testing/performance/README.md): " + "; ".join(bad)))
        if base and probe_network:
            try:
                urllib.request.urlopen(base.rstrip("/") + "/v1/models", timeout=3).read(1)
            except Exception as ex:
                f.append(("ERROR", f"live probe: model server not reachable at {base}/v1/models ({type(ex).__name__}); "
                                   "start it with realism-backend.sh up, then run campaign/live_smoke.py"))
        if any(r["backend"] == "live" and r["dispatch_mode"] == "handoff" for r in runs):
            expected = {(p, n) for p in ("short", "medium", "long") for n in (1, 2)}
            integration = (
                ctx.config_name == "live-handoff-integration"
                and ctx.campaign_id == "tweebyte-article-live-handoff-integration-v1"
                and len(runs) == 6 and {(r["prompt_variant"], r["rep"]) for r in runs} == expected
                and all((r["backend"], r["workload"], r["arm"], r["transport"], r["rps"], r["pool"],
                         r["tokens_per_response"], r["ramp_s"], r["warmup_s"], r["main_s"], r["graceful_stop_s"])
                        == ("live", "W1", "async-handoff", "sse", 2, 400, 200, 20, 30, 60, 60) for r in runs))
            if not integration:
                f.append(("ERROR", "live probe must not run on the handoff arm (completion cannot be verified)"))
            else:
                f.append(("WARN", "INTEGRATION ONLY: clean-appearing EOF remains indeterminate; no verified success or latency report."))
        if ctx.live_max_tokens == 0:
            f.append(("WARN", f"LIVE_LLM_MAX_TOKENS unset; recording default {cfg['probe_live']['default_live_max_tokens']}"))
        pl = cfg.get("probe_live", {})
        if pl.get("provisional"):
            f.append(("WARN", "live probe settings are PROVISIONAL until the pilot verifies them: "
                              f"{pl.get('endpoint', 'W1')}; offered rps {', '.join(map(str, pl.get('rates', [])))}; "
                              f"warmup {pl.get('warmup_s')} s, main {pl.get('main_s')} s"))
        if pl.get("not_recorded_in_results_md"):
            f.append(("WARN", "live probe: RESULTS.md 4.6 does not record " + ", ".join(pl["not_recorded_in_results_md"])
                              + " (unknown historical settings)"))
    return f


# --------------------------------------------------------------------------- rendering

def render_plan(ctx: Ctx, runs: list[dict], est: dict, status: dict | None = None, notes: dict | None = None) -> str:
    out = []
    a = out.append
    a(f"campaign_id: {ctx.campaign_id}  (definition: {ctx.config_name}, {ctx.config_file})")
    a(f"total runs: {len(runs)} in {est['boots']} JVM boots")
    by_group = OrderedDict()
    for r in runs:
        by_group.setdefault(r["group"], 0)
        by_group[r["group"]] += 1
    for g in GROUP_ORDER:
        if g in by_group:
            a(f"  {g:15s} {by_group[g]:4d} runs")
    arms = OrderedDict()
    for r in runs:
        arms.setdefault((r["group"], r["arm"]), 0)
        arms[(r["group"], r["arm"])] += 1
    for (g, arm), n in arms.items():
        a(f"    {g:15s} {arm:14s} {n:4d}")
    e = est["assumptions"]
    a("")
    a("estimated wall clock")
    a(f"  conservative (drain = {e['drain_worst_case_s']:.0f}s per run): {fmt_hms(est['worst_s'])}")
    a(f"  typical      (drain = {e['drain_typical_s']:.0f}s per run): {fmt_hms(est['typical_s'])}")
    a("  assumptions (NOT measurements; override with AI_EST_<NAME>):")
    a(f"    one-time: infra up {e['infra_up_s']:.0f}s, analysis build + final ingest/report {e['analysis_build_and_ingest_s']:.0f}s")
    a(f"    per JVM boot: boot {e['boot_s']:.0f}s + teardown {e['teardown_s']:.0f}s  x {est['boots']} boots")
    a(f"    per run: ramp + warmup + quiet gap (gracefulStop) + main + drain + {e['per_run_overhead_s']:.0f}s overhead "
      "(readiness gate, seeding, scan, gzip)")
    a(f"    drain: k6 gracefulStop lets in-flight streams finish for up to {e['drain_worst_case_s']:.0f}s after main; overloaded "
      "async cells use all of it, healthy cells need about the stream residency")
    notes = notes or {}
    tr = notes.get("transition") or {}
    if tr.get("rates"):
        own = {(r["workload"], r["arm"], r["rps"]): 0 for r in runs if r["group"] == "transition"}
        for r in runs:
            if r["group"] == "transition":
                own[(r["workload"], r["arm"], r["rps"])] += 1
        a("")
        a(f"transition points ({'LOCKED' if tr['locked'] else 'PROPOSED, unlocked: lock after the pilot'}): "
          f"T={tr['pool']}, arms {' + '.join(tr['arms'])}, n={tr['reps']} repetitions per arm and rate")
        for wl, rates in tr["rates"].items():
            lo_hi = tr["historical_bracket"].get(wl)
            cells = []
            for rps in rates:
                new = sum(own.get((wl, arm, rps), 0) for arm in tr["arms"])
                cells.append(f"{rps}" + ("" if new == tr["reps"] * len(tr["arms"]) else
                                         " (shared)" if new == 0 else f" (+{new} runs)"))
            bracket = f"historical H1 bracket {lo_hi[0]}-{lo_hi[1]}; " if lo_hi else ""
            a(f"  {wl}: {bracket}rates {', '.join(cells)}")
        a("  (shared) = the same cell already runs in an earlier group with at least n repetitions; it is not run twice")
    if notes.get("reuse"):
        a("")
        a("cells needed by more than one group (same configuration and protocol: each repetition runs once):")
        for d in notes["reuse"]:
            extra = f"; ignored W0-only {','.join(d['ignored_differences'])} (W1/W2 requests never send it)" \
                if d["ignored_differences"] else ""
            adds = f", adds {d['added_n']}" if d["added_n"] else ""
            a(f"  {d['decision']:9s} {d['group']:14s} {d['cell']}: needs n={d['required_n']}, shares {d['source']}"
              f"{adds}{extra}")
    if notes.get("collisions"):
        a("")
        a("rate collisions (kept visible; nothing is dropped silently):")
        for c in notes["collisions"]:
            a("  " + collision_text(c))
    if status is not None:
        a("")
        a("resume state: " + ", ".join(f"{k}={len(v)}" for k, v in status.items()))
        a(completeness(status, len(runs))[1])
    return "\n".join(out)


def write_notes(cdir: Path, notes: dict) -> None:
    """plan.reuse.tsv (every cell needed by more than one group and the decision), plan.reuse-map.tsv (run ->
    extra campaign label, read by the analysis ingest), plan.collisions.tsv (rate collisions) and
    plan.transition.tsv (the proposed or locked transition points)."""
    reuse = notes.get("reuse", [])
    with (cdir / "plan.reuse.tsv").open("w") as fh:
        fh.write("decision\tgroup\tcell\trequired_n\tshared_n\tadded_n\tsource\tsource_run_ids\tignored_w0_only_fields\treason\n")
        for d in reuse:
            fh.write("\t".join([d["decision"], d["group"], d["cell"], str(d["required_n"]), str(d["shared_n"]),
                                str(d["added_n"]), d["source"], ",".join(d["source_run_ids"]),
                                ",".join(d["ignored_differences"]), d["reason"]]) + "\n")
    with (cdir / "plan.reuse-map.tsv").open("w") as fh:
        fh.write("# run_id<TAB>alias_campaign_label: the run also counts in this label's cell (one execution, two labels)\n")
        for rid, label in notes.get("aliases", []):
            fh.write(f"{rid}\t{label}\n")
    tr = notes.get("transition") or {}
    with (cdir / "plan.transition.tsv").open("w") as fh:
        fh.write("workload\trate\tarms\treps\tlocked\thistorical_bracket\n")
        for wl, rates in (tr.get("rates") or {}).items():
            br = tr["historical_bracket"].get(wl)
            for rps in rates:
                fh.write(f"{wl}\t{rps}\t{'+'.join(tr['arms'])}\t{tr['reps']}\t{str(tr['locked']).lower()}\t"
                         f"{'-'.join(map(str, br)) if br else ''}\n")
    with (cdir / "plan.collisions.tsv").open("w") as fh:
        fh.write("group\tworkload\tpool\trate\tfactors\tknee\tstep\tplanned_rates\trequested_points\n")
        for c in notes.get("collisions", []):
            fh.write("\t".join(str(x) for x in (c["group"], c["workload"], c["pool"], c["rate"],
                                                ",".join(map(str, c["factors"])), c["knee"], c["step"],
                                                ",".join(map(str, c["planned_rates"])), c["requested_points"])) + "\n")


def check_definition(cdir: Path, ctx: Ctx, write: bool = False) -> str | None:
    """Refuse to mix campaign definitions in one directory (e.g. the pilot under the standard id).
    Returns an error message, or None. With write=True the marker is created on first use."""
    marker = cdir / DEFINITION_MARKER
    want = {"config": ctx.config_name, "file": ctx.config_file, "campaign_id": ctx.campaign_id}
    if marker.exists():
        got = json.loads(marker.read_text())
        if got.get("config") != want["config"] or got.get("campaign_id") != want["campaign_id"]:
            return (f"{cdir} was planned with the '{got.get('config')}' definition ({got.get('file')}, id "
                    f"{got.get('campaign_id')}); now '{want['config']}' (id {want['campaign_id']}). Definitions never share "
                    "a campaign directory: use the matching AI_CAMPAIGN_CONFIG or another AI_CAMPAIGN_ID.")
        return None
    if write:
        cdir.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps(want, indent=2) + "\n")
    return None


def write_plan(cdir: Path, ctx: Ctx, runs: list[dict], est: dict, code_fp: str, status=None, notes=None) -> None:
    cdir.mkdir(parents=True, exist_ok=True)
    extra_labels: dict[str, list[str]] = {}
    for rid, label in (notes or {}).get("aliases", []):
        extra_labels.setdefault(rid, []).append(label)
    with (cdir / "plan.jsonl").open("w") as fh:
        for r in runs:
            row = dict(r)
            row["labels"] = [r["campaign_label"], *extra_labels.get(r["run_id"], [])]
            row["config_hash"] = config_hash(ctx, r)
            row["code_fp"] = code_fp
            row["command"] = shlex.join(run_argv(ctx, r, f"<campaign-dir>/runs/{r['run_id']}/attempt-<n>"))
            fh.write(json.dumps(row) + "\n")
    cols = ["order", "run_id", "group", "workload", "arm", "dispatch_mode", "transport", "rps", "pool", "tokens_per_response",
            "prompt_variant", "backend", "rep", "ramp_s", "warmup_s", "graceful_stop_s", "main_s", "boot_key", "campaign_label"]
    with (cdir / "plan.tsv").open("w") as fh:
        fh.write("\t".join(cols + ["config_hash"]) + "\n")
        for r in runs:
            fh.write("\t".join(str(r.get(c, "")) for c in cols) + "\t" + config_hash(ctx, r) + "\n")
    write_notes(cdir, notes or {})
    (cdir / "plan.summary.txt").write_text(render_plan(ctx, runs, est, status, notes) + "\n")


# --------------------------------------------------------------------------- CLI

def load_plan(cdir: Path) -> list[dict]:
    return [json.loads(l) for l in (cdir / "plan.jsonl").read_text().splitlines() if l.strip()]


def attempt_dir(cdir: Path, run_id: str, n: int) -> Path:
    return cdir / "runs" / run_id / f"attempt-{n}"


def cmd_plan(a, ctx):
    notes: dict = {}
    runs = build_runs(ctx, notes=notes)
    cfg = ctx.campaign_cfg()
    cdir = Path(a.campaign_dir)
    err = check_definition(cdir, ctx, write=True)
    if err:
        print("ERROR: " + err, file=sys.stderr)
        return 3
    fp = code_fingerprint()
    st = classify(ctx, runs, read_ledger(cdir), fp)
    if st["conflict"]:
        cmd_conflict(st, ctx, runs)
        return 3
    est = estimate(cfg, [r for r in runs if r["run_id"] not in set(st["done"])]) if a.remaining else estimate(cfg, runs)
    write_plan(cdir, ctx, runs, estimate(cfg, runs), fp, st, notes)
    print(render_plan(ctx, runs, est, st, notes))
    if a.list:
        print("\nrun list (order, run_id):")
        for r in runs:
            print(f"{r['order']:4d}  {r['run_id']}")
    pf = preflight(ctx, runs, cfg, probe_network=a.probe_network, notes=notes)
    print("\npreflight (static inputs):")
    for sev, msg in pf:
        print(f"  {sev}: {msg}")
    if not pf:
        print("  all static inputs present")
    errs = [m for s, m in pf if s == "ERROR"]
    if errs and a.strict:
        return 2
    return 0


def cmd_conflict(st, ctx, runs=None):
    print("ERROR: campaign state conflicts with the current code/configuration.", file=sys.stderr)
    for rid, ofp, och, nfp, nch in st["conflict"][:5]:
        print(f"  {rid}: recorded code={ofp} config={och}; now code={nfp} config={nch}", file=sys.stderr)
    print(f"  {len(st['conflict'])} run(s) recorded under different code/config. Prior evidence is never overwritten and "
          "never mixed: start a fresh campaign with a new AI_CAMPAIGN_ID.", file=sys.stderr)
    live = {r["run_id"] for r in runs or [] if r.get("backend") == "live"}
    if live and all(c[0] in live and c[1] == c[3] for c in st["conflict"]):
        print("  Only live runs conflict and the code is unchanged: the live endpoint (LIVE_LLM_MODEL / LIVE_LLM_BASE_URL) "
              "or another live setting differs from the recorded live runs (see provenance.json \"live\"). Recorded mock "
              "runs are unaffected. Restore the recorded live settings to resume this campaign.", file=sys.stderr)


def cmd_pending(a, ctx):
    cdir = Path(a.campaign_dir)
    err = check_definition(cdir, ctx)
    if err:
        print("ERROR: " + err, file=sys.stderr)
        return 3
    runs = load_plan(cdir)
    fp = code_fingerprint()
    st = classify(ctx, runs, read_ledger(cdir), fp)
    if st["conflict"]:
        cmd_conflict(st, ctx, runs)
        return 3
    todo = set(st["missing"]) | set(st["retry"])
    for r in runs:
        if r["run_id"] in todo:
            print(f"{r['boot_key']}\t{r['run_id']}")
    return 0


def cmd_boot(a, ctx):
    runs = [r for r in load_plan(Path(a.campaign_dir)) if r["boot_key"] == a.boot_key]
    if not runs:
        raise SystemExit(f"no runs for boot key {a.boot_key}")
    r = runs[0]
    arms = jload("arms.json")["arms"][r["arm"]]
    kv = {"BOOT_ARM": r["arm"], "BOOT_STACK": r["stack"], "BOOT_POOL": r["pool"], "BOOT_QUEUE": r["queue_capacity"],
          "BOOT_REJECT": r["reject_policy"], "BOOT_TOKENS": r["tokens_per_response"], "BOOT_BACKEND": r["backend"],
          "BOOT_JVM_ARGS": " ".join(r["jvm_args"]), "BOOT_EXPECTED_DISPATCH": r["expected_dispatch_mode"] or "",
          "BOOT_HANDOFF_MAILBOX_DEFAULT": arms.get("handoff_mailbox_default", ""),
          "BOOT_MOCK_ITL_MS": r["mock_itl_ms"], "BOOT_MOCK_TOKENS": r["mock_tokens"]}
    for k, v in kv.items():
        print(f"{k}={shlex.quote(str(v))}")
    return 0


def next_attempt(cdir: Path, run_id: str) -> int:
    base = cdir / "runs" / run_id
    n = 1
    while (base / f"attempt-{n}").exists():
        n += 1
    return n


def cmd_argv(a, ctx):
    r = next(x for x in load_plan(Path(a.campaign_dir)) if x["run_id"] == a.run_id)
    sys.stdout.buffer.write(b"\0".join(s.encode() for s in run_argv(ctx, r, a.results_root)) + b"\0")
    return 0


def cmd_begin(a, ctx):
    cdir = Path(a.campaign_dir)
    r = next(x for x in load_plan(cdir) if x["run_id"] == a.run_id)
    n = next_attempt(cdir, a.run_id)
    d = attempt_dir(cdir, a.run_id, n)
    d.mkdir(parents=True, exist_ok=False)  # never overwrite prior evidence
    argv = run_argv(ctx, r, str(d))
    prov = {
        "run_id": a.run_id, "attempt": n, "status": "running", "started_utc": utc_now(),
        "code_fp": code_fingerprint(), "config_hash": config_hash(ctx, r), "campaign_id": ctx.campaign_id,
        "workload": r["workload"], "arm": r["arm"], "stack": r["stack"], "dispatch_mode": r["dispatch_mode"],
        "rps": r["rps"], "pool": r["pool"], "rep": r["rep"], "group": r["group"],
        "phase_secs": {"ramp": r["ramp_s"], "warmup": r["warmup_s"], "quiet_gap_graceful_stop": r["graceful_stop_s"],
                       "main": r["main_s"], "drain_max": r["graceful_stop_s"]},
        "command": shlex.join(argv), "plan_row": r,
        "handoff_mailbox_default": jload("arms.json")["arms"][r["arm"]].get("handoff_mailbox_default"),
        "host": {"platform": platform.platform(), "python": platform.python_version(),
                 "java_home": os.environ.get("JAVA_HOME", ""), "topology": os.environ.get("TOPOLOGY", "native-local"),
                 "k6_version": (k6_version(os.environ.get("K6_BIN") or shutil.which("k6") or "k6") or "unknown")},
        "jvm_opts": os.environ.get("TWEET_JAVA_TOOL_OPTIONS", ""),
    }
    if r["backend"] == "live":
        prov["live"] = {"base_url": os.environ.get("LIVE_LLM_BASE_URL", ""), "model": os.environ.get("LIVE_LLM_MODEL", ""),
                        "max_tokens": r["tokens_per_response"], "prompt_variant": r["prompt_variant"]}
    (d / "provenance.json").write_text(json.dumps(prov, indent=2) + "\n")
    print(d)
    return 0


def cmd_end(a, ctx):
    cdir = Path(a.campaign_dir)
    d = attempt_dir(cdir, a.run_id, a.attempt)
    pf = d / "provenance.json"
    prov = json.loads(pf.read_text())
    prov.update({"status": a.status, "exit_code": a.exit_code, "ended_utc": utc_now(), "note": a.note or ""})
    pf.write_text(json.dumps(prov, indent=2) + "\n")
    with (cdir / "ledger.jsonl").open("a") as fh:
        fh.write(json.dumps({"run_id": a.run_id, "attempt": a.attempt, "status": a.status, "exit_code": a.exit_code,
                             "code_fp": prov["code_fp"], "config_hash": prov["config_hash"],
                             "started_utc": prov["started_utc"], "ended_utc": prov["ended_utc"], "dir": str(d),
                             "note": a.note or ""}) + "\n")
    return 0


def cmd_status(a, ctx):
    """Counts, then one `complete:` / `INCOMPLETE:` line and the runs that keep the campaign incomplete.
    Exit 0 only when every planned run is recorded ok; 4 when incomplete; 3 on a conflict."""
    cdir = Path(a.campaign_dir)
    runs = load_plan(cdir)
    ledger = read_ledger(cdir)
    st = classify(ctx, runs, ledger, code_fingerprint())
    for k, v in st.items():
        print(f"{k:10s} {len(v)}")
    ok, line = completeness(st, len(runs))
    print(line)
    cells = cell_completeness(runs, st)
    with (cdir / "status.cells.tsv").open("w") as fh:
        fh.write("label\tcell\trequired_n\tok_n\texhausted_n\tpending_n\tconflict_n\tcomplete\n")
        for c in cells:
            fh.write(f"{c['label']}\t{c['cell']}\t{c['required_n']}\t{c['ok_n']}\t{c['exhausted_n']}\t{c['pending_n']}\t"
                     f"{c['conflict_n']}\t{'yes' if c['complete'] else 'NO'}\n")
    bad = [c for c in cells if not c["complete"]]
    print(f"cells: {len(cells) - len(bad)}/{len(cells)} complete (per label; status.cells.tsv)")
    for c in bad[:20]:
        print(f"  INCOMPLETE cell {c['label']} {c['cell']}: {c['ok_n']}/{c['required_n']} ok"
              + (f", {c['exhausted_n']} exhausted" if c["exhausted_n"] else "")
              + (f", {c['pending_n']} pending" if c["pending_n"] else ""))
    if len(bad) > 20:
        print(f"  ... {len(bad) - 20} more incomplete cells")
    last = {}
    for e in ledger:
        last[e["run_id"]] = e
    for k in ("exhausted", "retry", "missing"):
        for rid in st[k][:20]:
            e = last.get(rid)
            detail = f"last attempt {e['attempt']} {e['status']}" + (f": {e['note']}" if e.get("note") else "") if e else "never run"
            print(f"  {k:9s} {rid}  ({detail})")
        if len(st[k]) > 20:
            print(f"  {k:9s} ... {len(st[k]) - 20} more")
    if st["exhausted"]:
        print(f"  exhausted runs are NOT retried automatically (AI_MAX_ATTEMPTS={ctx.max_attempts}); fix the cause, then re-run "
              f"with AI_MAX_ATTEMPTS={ctx.max_attempts + 1} to give them another attempt")
    return 3 if st["conflict"] else (0 if ok else INCOMPLETE_EXIT)


def cell_completeness(runs: list[dict], st: dict) -> list[dict]:
    """Per (campaign label, cell): the repetitions it requires (its own runs plus runs shared from another group)
    and how many are recorded ok. A cell is complete only when every required run is ok."""
    state = {rid: k for k, ids in st.items() for rid in (x if isinstance(x, str) else x[0] for x in ids)}
    cells: dict[tuple[str, str], list[str]] = OrderedDict()
    for r in runs:
        for label in r.get("labels") or [r["campaign_label"]]:
            cells.setdefault((label, cell_label(r)), []).append(r["run_id"])
    out = []
    for (label, cell), ids in cells.items():
        states = [state.get(i, "missing") for i in ids]
        out.append({"label": label, "cell": cell, "required_n": len(ids), "ok_n": states.count("done"),
                    "exhausted_n": states.count("exhausted"), "pending_n": states.count("retry") + states.count("missing"),
                    "conflict_n": states.count("conflict"), "complete": all(s == "done" for s in states)})
    return out


ENV_PINNED_KEYS = ("os", "os_version", "os_build", "cpu", "memory_bytes", "java", "maven", "k6", "postgres", "redis",
                   "vault")
ENV_LIVE_KEYS = ("mlx_lm", "mlx", "transformers", "model_revision")


def first_line(argv: list[str], timeout: int = 20) -> str | None:
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None
    text = (out.stdout or "").strip() or (out.stderr or "").strip()
    return text.splitlines()[0].strip() if text and out.returncode == 0 else None


def collect_environment(ctx: Ctx, include_live: bool) -> dict:
    """Runtime versions of the native-local rig. Values that cannot be read are recorded as null."""
    e, darwin = ctx.env, platform.system() == "Darwin"
    k6 = e.get("K6_BIN") or shutil.which("k6") or ("/opt/homebrew/bin/k6" if os.path.exists("/opt/homebrew/bin/k6") else "")
    env = OrderedDict(
        os=platform.system(),
        os_version=first_line(["sw_vers", "-productVersion"]) if darwin else platform.release(),
        os_build=first_line(["sw_vers", "-buildVersion"]) if darwin else None,
        kernel=platform.release(),
        cpu=first_line(["sysctl", "-n", "machdep.cpu.brand_string"]) if darwin else (platform.processor() or platform.machine()),
        memory_bytes=first_line(["sysctl", "-n", "hw.memsize"]) if darwin else None,
        somaxconn=first_line(["sysctl", "-n", "kern.ipc.somaxconn"]) if darwin else None,
        java=java_version(e), java_home=e.get("JAVA_HOME", ""),
        maven=first_line(["mvn", "-v"]) if shutil.which("mvn") else None,
        k6=(first_line([k6, "version"]) if k6 else None),
        python=platform.python_version(),
        postgres=first_line(["postgres", "--version"]), redis=first_line(["redis-server", "--version"]),
        vault=first_line(["vault", "version"]), curl=first_line(["curl", "--version"]),
        code_fp=code_fingerprint(),
    )
    if include_live:
        venv = Path(e.get("REALISM_BACKEND_VENV") or REPO / "deployment" / ".venv-realism")
        py = venv / "bin" / "python"
        ver = (lambda dist: first_line([str(py), "-c", f"import importlib.metadata as m; print(m.version('{dist}'))"])
               if py.exists() else None)
        receipt = Path(e.get("REALISM_BACKEND_PID_FILE", "/tmp/realism-backend.pid")).with_suffix(".json")
        launch = json.loads(receipt.read_text()) if receipt.is_file() else None
        served = None
        if ctx.live_llm_base_url:
            try:
                body = json.loads(urllib.request.urlopen(ctx.live_llm_base_url.rstrip("/") + "/v1/models", timeout=3).read())
                served = sorted(str(m.get("id")) for m in body.get("data", []))
            except Exception:
                served = None
        env.update(mlx_lm=(launch or {}).get("mlx_lm") or ver("mlx-lm"), mlx=(launch or {}).get("mlx") or ver("mlx"),
                   transformers=(launch or {}).get("transformers") or ver("transformers"),
                   model_path=ctx.live_llm_model, model_revision=ctx.live_model_revision(),
                   model_server_url=ctx.live_llm_base_url, served_models=served, server_launch=launch)
    return env


def cmd_env(a, ctx):
    """Record the rig's runtime versions in <campaign-dir>/environment.json on first use; afterwards refuse to
    continue when a pinned version changed (live-only keys are checked only while live runs are still pending)."""
    cdir = Path(a.campaign_dir)
    runs = load_plan(cdir) if (cdir / "plan.jsonl").exists() else build_runs(ctx)
    live = any(r["backend"] == "live" for r in runs)
    now = collect_environment(ctx, include_live=live)
    if a.show:
        print(json.dumps(now, indent=2))
        return 0
    rec_file = cdir / "environment.json"
    with (cdir / "environment.history.jsonl").open("a") as fh:
        fh.write(json.dumps(now) + "\n")
    if not rec_file.exists():
        rec_file.write_text(json.dumps(now, indent=2) + "\n")
        print(f"recorded the runtime environment in {rec_file}")
        return 0
    rec = json.loads(rec_file.read_text())
    st = classify(ctx, runs, read_ledger(cdir), code_fingerprint())
    pending = set(st["missing"]) | set(st["retry"])
    keys = list(ENV_PINNED_KEYS) + (list(ENV_LIVE_KEYS) if any(r["backend"] == "live" and r["run_id"] in pending
                                                               for r in runs) else [])
    changed = [(k, rec.get(k), now.get(k)) for k in keys if rec.get(k) != now.get(k)]
    if changed:
        print("ERROR: the runtime environment changed since this campaign started; mixed evidence is refused:", file=sys.stderr)
        for k, was, isnow in changed:
            print(f"  {k}: recorded {was!r}, now {isnow!r}", file=sys.stderr)
        print("  Restore the recorded versions, or start a new AI_CAMPAIGN_ID.", file=sys.stderr)
        return 3
    print(f"runtime environment matches {rec_file} ({len(keys)} pinned keys)")
    return 0


def cmd_id(a, ctx):
    print(ctx.campaign_id)
    return 0


def cmd_preflight(a, ctx):
    notes: dict = {}
    runs = build_runs(ctx, notes=notes)
    pf = preflight(ctx, runs, ctx.campaign_cfg(), probe_network=True, notes=notes)
    for sev, msg in pf:
        print(f"PREFLIGHT {sev}: {msg}", file=sys.stderr if sev == "ERROR" else sys.stdout)
    return 2 if any(s == "ERROR" for s, _ in pf) else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        p = sub.add_parser(name)
        p.add_argument("--campaign-dir", required=True)
        p.set_defaults(fn=fn)
        return p
    p = add("plan", cmd_plan)
    p.add_argument("--list", action="store_true", help="also print every run id in execution order")
    p.add_argument("--remaining", action="store_true", help="estimate only runs not yet done")
    p.add_argument("--strict", action="store_true", help="exit 2 when a required input is missing")
    p.add_argument("--no-probe-network", dest="probe_network", action="store_false")
    add("pending", cmd_pending)
    p = add("boot", cmd_boot); p.add_argument("--boot-key", required=True)
    p = add("argv", cmd_argv); p.add_argument("--run-id", required=True); p.add_argument("--results-root", required=True)
    p = add("begin", cmd_begin); p.add_argument("--run-id", required=True)
    p = add("end", cmd_end)
    p.add_argument("--run-id", required=True); p.add_argument("--attempt", type=int, required=True)
    p.add_argument("--status", required=True, choices=["ok", "failed", "quarantined", "interrupted"])
    p.add_argument("--exit-code", type=int, default=0); p.add_argument("--note", default="")
    add("status", cmd_status)
    add("preflight", cmd_preflight)
    p = add("env", cmd_env); p.add_argument("--show", action="store_true", help="print the environment, record nothing")
    sp = sub.add_parser("id")
    sp.set_defaults(fn=cmd_id)
    a = ap.parse_args(argv)
    return a.fn(a, Ctx())


if __name__ == "__main__":
    sys.exit(main())
