#!/usr/bin/env python3
"""Planner for the standard AI-streaming benchmark campaign (stdlib only).

Plans, records and resumes runs. It computes NO statistics: ingest/report/plot stay in the Java
analysis module. The bash orchestrator (campaign.sh) calls this tool; operators normally only run

    testing/performance/k6/workloads/ai-stream-summarize/run.sh campaign

Subcommands (all take --campaign-dir):
  plan        write plan.jsonl / plan.tsv / plan.summary.txt and print them (the dry-run)
  pending     TSV of runs still to execute (missing or retryable-failed), in execution order
  boot        KEY=VALUE shell assignments for one boot group
  argv        NUL-separated run_bench.sh argv for one run (exactly what gets executed and recorded)
  begin       open an attempt directory + provenance.json (status=running), print the attempt dir
  end         close an attempt: provenance.json status + append ledger.jsonl
  status      ledger summary (done / retryable / exhausted / missing / conflicts)
  preflight   static input checks; non-zero when a required input is missing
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
PINNED_K6 = "1.7.1"
ARM_ORDER = ["async-pinned", "async-handoff", "reactive"]
# plan.jsonl columns computed from a run row (never part of its configuration hash)
DERIVED_PLAN_FIELDS = ("order", "config_hash", "code_fp", "command")
GROUP_ORDER = ["primary", "probe-output", "probe-buffered", "pool-sweep", "probe-live"]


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
        self.campaign_id = e.get("AI_CAMPAIGN_ID", "tweebyte-standard-v1")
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


def round_step(x: float, step: int) -> int:
    return max(step, int(round(x / step)) * step)


def sweep_rates(sweep: dict, workload: str, pool: int) -> list[int]:
    """Explicit locked/operator rates win; otherwise bracket the estimated knee T / residency."""
    explicit = sweep.get("rates", {}).get(workload, {}).get(str(pool))
    if explicit:
        return sorted({int(r) for r in explicit})
    if sweep.get("locked"):
        raise SystemExit(f"pool-sweep is locked but has no explicit rates for {workload} pool={pool}; "
                         "set rates after the pilot or unlock the file")
    knee = pool / float(sweep["assumed_residency_s"][workload])
    step = int(sweep.get("rate_step", 5))
    return sorted({round_step(knee * f, step) for f in sweep["bracket_factors"]})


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


def build_runs(ctx: Ctx, cfg=None, arms=None, sweep=None) -> list[dict]:
    cfg = cfg or jload("campaign.json")
    arms = arms or jload("arms.json")
    sweep = sweep if sweep is not None else json.loads(ctx.pool_sweep_file.read_text())
    h = cfg["historical"]
    grid = cfg["grid_rps"]
    pv = dict(prealloc=h["prealloc_vus"], maxvus=h["max_vus"])

    def reps(wl, rps):
        return h["reps_by_cell"].get(wl, {}).get(str(rps), h["default_reps"])

    runs: list[dict] = []
    # 1. historical W0/W1/W2 on original MVC and WebFlux (RESULTS.md 4.2/4.3 repetitions)
    for arm in h["arms"]:
        for wl in h["workloads"]:
            for rps in grid:
                for n in range(1, reps(wl, rps) + 1):
                    runs.append(make_run(ctx, cfg, arms, group="primary", workload=wl, arm=arm, rps=rps, rep=n, **pv))
    # 2. new MVC handoff arm: full historical W0 grid + targeted W1/W2 against the same baselines
    ho = cfg["handoff"]
    targeted = {"W0": grid, **{k: v for k, v in ho["targeted_rates"].items()}}
    for wl in ["W0", "W1", "W2"]:
        for rps in targeted[wl]:
            for n in range(1, reps(wl, rps) + 1):
                runs.append(make_run(ctx, cfg, arms, group="primary", workload=wl, arm=ho["arm"], rps=rps, rep=n, **pv))
    # 3. output-length probe (RESULTS.md 4.4; run.sh output-token-scout leaves ITL at its 40 ms default)
    po = cfg["probe_output"]
    for arm in po["arms"]:
        for tok in po["tokens"]:
            for wl in po["workloads"]:
                for rps in po["rates"]:
                    for n in range(1, po["reps"] + 1):
                        runs.append(make_run(ctx, cfg, arms, group="probe-output", workload=wl, arm=arm, rps=rps, rep=n,
                                             tokens=tok, mock_itl_ms=40, **pv))
    # 4. buffered probe (RESULTS.md 4.5; run.sh buffered-rep)
    pb = cfg["probe_buffered"]
    for arm in pb["arms"]:
        for wl in pb["workloads"]:
            for rps in pb["rates"]:
                for n in range(1, pb["reps"] + 1):
                    runs.append(make_run(ctx, cfg, arms, group="probe-buffered", workload=wl, arm=arm, rps=rps, rep=n,
                                         transport="buffered", mock_itl_ms=40, **pv))
    # 5. pool sweep T=200/400/800 on the baseline MVC arm; rates bracket the knees, lockable after the pilot
    for arm in sweep["arms"]:
        for pool in sweep["pools"]:
            for wl in ["W0", "W1", "W2"]:
                for rps in sweep_rates(sweep, wl, pool):
                    for n in range(1, int(sweep["runs_per_cell"]) + 1):
                        runs.append(make_run(ctx, cfg, arms, group="pool-sweep", workload=wl, arm=arm, rps=rps, rep=n,
                                             pool=pool, **pv))
    # 6. live probe (run.sh realism-live defaults; RESULTS.md 4.6 does not record rates/workloads)
    pl = cfg["probe_live"]
    live_tokens = ctx.live_max_tokens or pl["default_live_max_tokens"]
    for arm in pl["arms"]:
        for wl in pl["workloads"]:
            for prompt in pl["prompts"]:
                for rps in pl["rates"]:
                    for n in range(1, pl["reps"] + 1):
                        runs.append(make_run(ctx, cfg, arms, group="probe-live", workload=wl, arm=arm, rps=rps, rep=n,
                                             tokens=live_tokens, prompt=prompt, backend="live", mock_itl_ms=40,
                                             warmup_s=pl["warmup_s"], main_s=pl["main_s"]))
    ids = [r["run_id"] for r in runs]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise SystemExit(f"duplicate run ids: {sorted(dup)[:3]}")
    return order_runs(runs)


def order_runs(runs: list[dict]) -> list[dict]:
    """Group by JVM boot so each boot serves every run that shares its configuration.
    Live boots last (they need the operator's model server); tokens 150 before 64/400; pool 400 first."""
    def key(r):
        pool_rank = {400: 0, 200: 1, 800: 2}.get(r["pool"], 3)
        tok_rank = {150: 0, 64: 1, 400: 2}.get(r["tokens_per_response"], 3)
        return (1 if r["backend"] == "live" else 0, tok_rank, pool_rank, ARM_ORDER.index(r["arm"]),
                GROUP_ORDER.index(r["group"]), r["workload"], r["transport"], r["prompt_variant"], r["rps"], r["rep"])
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
    return a


def config_hash(ctx: Ctx, r: dict) -> str:
    """Effective configuration: every field that changes what is measured, plus the pins.

    Live runs also carry the model endpoint (LIVE_LLM_MODEL, LIVE_LLM_BASE_URL): a different model or server
    makes the recorded live runs a conflict instead of reusable evidence. Mock runs never read those variables,
    so their fingerprint is unchanged by them and recorded mock runs stay valid."""
    cfg = jload("campaign.json")
    # Rows read back from plan.jsonl also carry fields DERIVED from the row; hashing them would make a
    # planned row and its recorded run differ, and every resume would report a false conflict.
    eff = {k: v for k, v in r.items() if k not in DERIVED_PLAN_FIELDS}
    eff["_pins"] = {"calibration_sha256": cfg["calibration_sha256"], "k6": PINNED_K6, "mode": ctx.k6_mode,
                    "base_url": ctx.base_url, "image": ctx.k6_image if ctx.k6_mode == "docker" else ""}
    if r.get("backend") == "live":
        eff["_live_endpoint"] = {"model": ctx.live_llm_model, "base_url": ctx.live_llm_base_url}
    return sha256_text(json.dumps(eff, sort_keys=True))[:16]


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


def preflight(ctx: Ctx, runs: list[dict], cfg: dict, probe_network=True) -> list[tuple[str, str]]:
    """[(severity, message)]. severity 'ERROR' blocks a real run; 'WARN' is informational."""
    f: list[tuple[str, str]] = []
    env = ctx.env
    cal = WORKLOAD_DIR / "calibration" / "calibration.json"
    if not cal.exists():
        f.append(("ERROR", f"calibration file missing: {cal}"))
    elif sha256_file(cal) != cfg["calibration_sha256"]:
        f.append(("ERROR", f"calibration.json sha256 {sha256_file(cal)[:12]}.. != pinned {cfg['calibration_sha256'][:12]}.."))
    if env.get("TOPOLOGY", "native-local") != "native-local" and env.get("AI_ALLOW_NON_NATIVE_LOCAL") != "1":
        f.append(("ERROR", f"TOPOLOGY={env.get('TOPOLOGY')} but the campaign reproduces native-local results"))
    if ctx.k6_mode == "local":
        k6 = env.get("K6_BIN") or shutil.which("k6") or ("/opt/homebrew/bin/k6" if os.path.exists("/opt/homebrew/bin/k6") else "")
        if not k6:
            f.append(("ERROR", f"k6 not found (need v{PINNED_K6}); set K6_BIN or `brew install k6`"))
        else:
            v = k6_version(k6)
            if v != PINNED_K6:
                f.append(("ERROR", f"k6 at {k6} is v{v}, the repo pins v{PINNED_K6}"))
    if not shutil.which("curl"):
        f.append(("ERROR", "curl not found"))
    jh = env.get("JAVA_HOME", "")
    if not (shutil.which("java") or jh):
        f.append(("ERROR", "no JDK found; the repo requires JDK 21 (see testing/performance/README.md pins)"))
    if not shutil.which("mvn") and not (WORKLOAD_DIR / "analysis" / "target" / "analysis-0.0.1-SNAPSHOT.jar").exists():
        f.append(("ERROR", "need Maven (or a built analysis jar) to ingest and report"))
    if platform.system() == "Darwin":
        try:
            n = int(subprocess.run(["sysctl", "-n", "kern.ipc.somaxconn"], capture_output=True, text=True).stdout.strip() or 0)
            if n < 4096:
                f.append(("ERROR", f"kern.ipc.somaxconn={n}; canonical is 4096 (sudo sysctl -w kern.ipc.somaxconn=4096)"))
        except Exception:
            f.append(("WARN", "could not read kern.ipc.somaxconn"))
    else:
        f.append(("WARN", f"host is {platform.system()}, not the recorded macOS native-local rig; results from it must not be pooled"))
    # arms / sweep
    for a in {r["arm"] for r in runs}:
        if a not in jload("arms.json")["arms"]:
            f.append(("ERROR", f"unknown arm {a}"))
    sw = json.loads(ctx.pool_sweep_file.read_text())
    if not sw.get("locked"):
        f.append(("WARN", f"pool-sweep rates in {ctx.pool_sweep_file.name} are UNLOCKED candidates; lock them after the pilot "
                          "(set explicit rates + locked=true) before the full campaign"))
    # live setup
    if any(r["backend"] == "live" for r in runs):
        base, model = env.get("LIVE_LLM_BASE_URL", ""), env.get("LIVE_LLM_MODEL", "")
        if not base:
            f.append(("ERROR", "live probe: LIVE_LLM_BASE_URL is not set (host-local mlx_lm.server, e.g. http://localhost:8081)"))
        elif not is_loopback_url(base) and env.get("AI_ALLOW_NON_LOCAL_LLM") != "1":
            f.append(("ERROR", f"live probe: LIVE_LLM_BASE_URL='{base}' is not a simple loopback URL (native-local requires a host-local model)"))
        if not model:
            f.append(("ERROR", "live probe: LIVE_LLM_MODEL is not set (on-disk model path passed to mlx_lm.server)"))
        elif not Path(model).exists():
            f.append(("ERROR", f"live probe: LIVE_LLM_MODEL path does not exist on this host: {model}"))
        if base and probe_network:
            try:
                urllib.request.urlopen(base.rstrip("/") + "/v1/models", timeout=3).read(1)
            except Exception as ex:
                f.append(("ERROR", f"live probe: model server not reachable at {base}/v1/models ({type(ex).__name__}); "
                                   "start it with realism-backend.sh up"))
        if any(r["backend"] == "live" and r["dispatch_mode"] == "handoff" for r in runs):
            f.append(("ERROR", "live probe must not run on the handoff arm (completion cannot be verified)"))
        if ctx.live_max_tokens == 0:
            f.append(("WARN", f"LIVE_LLM_MAX_TOKENS unset; recording default {cfg['probe_live']['default_live_max_tokens']}"))
    return f


# --------------------------------------------------------------------------- rendering

def render_plan(ctx: Ctx, runs: list[dict], est: dict, status: dict | None = None) -> str:
    out = []
    a = out.append
    a(f"campaign_id: {ctx.campaign_id}")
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
    if status is not None:
        a("")
        a("resume state: " + ", ".join(f"{k}={len(v)}" for k, v in status.items()))
    return "\n".join(out)


def write_plan(cdir: Path, ctx: Ctx, runs: list[dict], est: dict, code_fp: str, status=None) -> None:
    cdir.mkdir(parents=True, exist_ok=True)
    with (cdir / "plan.jsonl").open("w") as fh:
        for r in runs:
            row = dict(r)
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
    (cdir / "plan.summary.txt").write_text(render_plan(ctx, runs, est, status) + "\n")


# --------------------------------------------------------------------------- CLI

def load_plan(cdir: Path) -> list[dict]:
    return [json.loads(l) for l in (cdir / "plan.jsonl").read_text().splitlines() if l.strip()]


def attempt_dir(cdir: Path, run_id: str, n: int) -> Path:
    return cdir / "runs" / run_id / f"attempt-{n}"


def cmd_plan(a, ctx):
    runs = build_runs(ctx)
    cfg = jload("campaign.json")
    cdir = Path(a.campaign_dir)
    fp = code_fingerprint()
    st = classify(ctx, runs, read_ledger(cdir), fp)
    if st["conflict"]:
        cmd_conflict(st, ctx, runs)
        return 3
    est = estimate(cfg, [r for r in runs if r["run_id"] not in set(st["done"])]) if a.remaining else estimate(cfg, runs)
    write_plan(cdir, ctx, runs, estimate(cfg, runs), fp, st)
    print(render_plan(ctx, runs, est, st))
    if a.list:
        print("\nrun list (order, run_id):")
        for r in runs:
            print(f"{r['order']:4d}  {r['run_id']}")
    pf = preflight(ctx, runs, cfg, probe_network=a.probe_network)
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
    cdir = Path(a.campaign_dir)
    runs = load_plan(cdir)
    st = classify(ctx, runs, read_ledger(cdir), code_fingerprint())
    for k, v in st.items():
        print(f"{k:10s} {len(v)}")
    return 3 if st["conflict"] else 0


def cmd_preflight(a, ctx):
    runs = build_runs(ctx)
    pf = preflight(ctx, runs, jload("campaign.json"), probe_network=True)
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
    a = ap.parse_args(argv)
    return a.fn(a, Ctx())


if __name__ == "__main__":
    sys.exit(main())
