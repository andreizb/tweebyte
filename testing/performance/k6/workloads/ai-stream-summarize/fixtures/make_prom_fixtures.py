#!/usr/bin/env python3
"""Generate the mocked Prometheus scrapes in fixtures/prom/ (committed output; this file documents it).

Shape follows the backend contract confirmed against the revision under review (read-only):
  * tweebyte_stream_terminal_total{arm,outcome,workload}      counter, ALL 24 series registered eagerly at 0
  * tweebyte_stream_worker_residency_seconds                  SUMMARY: _count, _sum, _max and quantile= series
  * tweebyte_pool_worker_busy_seconds_total                   counter, no labels, pool-wide worker time
  * tweebyte_pool_dispatch_mode_info{mode}                    gauge, ONLY the configured mode is registered
  * /buffered is untracked (no terminal series for it); WebFlux emits none of the MVC series

Every file deliberately contains DISTRACTORS: other workloads, the other arm, other outcomes, the
summary's quantile and _max lines, and a huge tasks_completed, so a reader that mixes labels or reads
the wrong series produces a visibly wrong number.
"""
from pathlib import Path

OUT = Path(__file__).resolve().parent / "prom"
APP = 'application="tweet-service"'
WLS, ARMS, OUTS = ("w0", "w1", "w2"), ("pinned", "handoff"), ("completed", "failed", "cancelled", "rejected")


Q99 = ',quantile="0.99"'


def lbl(arm, outcome, wl, app=True, extra=""):
    # Micrometer renders tags alphabetically: arm, outcome, workload (+ quantile)
    base = f'arm="{arm}",outcome="{outcome}",workload="{wl}"{extra}'
    return "{" + (APP + "," if app else "") + base + "}"


def mvc(active_arm, mode, term, res, busy, app=True, tasks=9000, with_dispatch=True):
    """term[(wl, arm, outcome)] -> count ; res[(wl, arm)] -> (count, sum_s) for COMPLETED streams."""
    L = []
    L.append("# TYPE tweebyte_pool_size gauge")
    L += [f'tweebyte_pool_size{{{APP}}} 400.0', f'tweebyte_pool_core_size{{{APP}}} 400.0',
          f'tweebyte_pool_max_size{{{APP}}} 400.0', f'tweebyte_pool_queue_capacity{{{APP}}} 4000.0',
          f'tweebyte_pool_active{{{APP}}} 37.0', f'tweebyte_pool_queue_depth{{{APP}}} 0.0',
          f'tweebyte_pool_reject_policy_info{{{APP},policy="abort"}} 1.0',
          f'tweebyte_pool_tasks_completed{{{APP}}} {tasks}.0',
          f'tweebyte_pool_rejections_total{{{APP}}} 12.0']
    if with_dispatch:
        L += ["# TYPE tweebyte_pool_dispatch_mode_info gauge", f'tweebyte_pool_dispatch_mode_info{{{APP},mode="{mode}"}} 1.0']
    L += ["# TYPE tweebyte_pool_worker_busy_seconds_total counter"]
    L += [f'tweebyte_pool_worker_busy_seconds_total{{{APP}}} {busy}' if app else f"tweebyte_pool_worker_busy_seconds_total {busy}"]
    L += ["# TYPE tweebyte_stream_terminal_total counter"]
    for wl in WLS:
        for arm in ARMS:
            for o in OUTS:
                L.append(f"tweebyte_stream_terminal_total{lbl(arm, o, wl, app)} {term.get((wl, arm, o), 0)}.0")
    L += ["# TYPE tweebyte_stream_worker_residency_seconds summary"]
    for wl in WLS:
        for arm in ARMS:
            for o in OUTS:
                c, s = res.get((wl, arm), (0, 0.0)) if o == "completed" else (term.get((wl, arm, o), 0), 0.5 * term.get((wl, arm, o), 0))
                L.append(f"tweebyte_stream_worker_residency_seconds{lbl(arm, o, wl, app, Q99)} 99.9")
                L.append(f"tweebyte_stream_worker_residency_seconds_count{lbl(arm, o, wl, app)} {c}")
                L.append(f"tweebyte_stream_worker_residency_seconds_sum{lbl(arm, o, wl, app)} {s}")
    L += ["# TYPE tweebyte_stream_worker_residency_seconds_max gauge"]
    for wl in WLS:
        for arm in ARMS:
            L.append(f"tweebyte_stream_worker_residency_seconds_max{lbl(arm, 'completed', wl, app)} 888.0")
    L += ["# TYPE tweebyte_ai_mock_tokens_per_response gauge", f"tweebyte_ai_mock_tokens_per_response{{{APP}}} 150.0",
          "# TYPE tweebyte_ai_backend_info gauge", f'tweebyte_ai_backend_info{{{APP},backend="mock"}} 1.0',
          "# TYPE tweebyte_ai_e2e_seconds summary",
          f'tweebyte_ai_e2e_seconds_count{{{APP},outcome="success"}} 1500.0',
          f'tweebyte_ai_e2e_seconds_sum{{{APP},outcome="success"}} 3100.5',
          f'tweebyte_ai_e2e_seconds_count{{{APP},outcome="error"}} 12.0',
          f'tweebyte_ai_e2e_seconds_count{{{APP},outcome="cancel"}} 0.0']
    return "\n".join(L) + "\n"


# W1 / pinned is the active series; every other label set holds a DIFFERENT number
TERM_PINNED = {("w1", "pinned", "completed"): 1500, ("w1", "pinned", "failed"): 12, ("w1", "pinned", "rejected"): 30,
               ("w0", "pinned", "completed"): 777, ("w2", "pinned", "completed"): 555,
               ("w1", "handoff", "completed"): 41}
RES_PINNED = {("w1", "pinned"): (1500, 3000.0), ("w0", "pinned"): (777, 1554.0), ("w2", "pinned"): (555, 1665.0),
              ("w1", "handoff"): (41, 8.2)}
TERM_HANDOFF = {("w1", "handoff", "completed"): 1500, ("w1", "handoff", "rejected"): 9,
                ("w1", "pinned", "completed"): 100}
RES_HANDOFF = {("w1", "handoff"): (1500, 150.0), ("w1", "pinned"): (100, 200.0)}

files = {
    "async-pinned.prom": mvc("pinned", "pinned", TERM_PINNED, RES_PINNED, 3600.25),
    # handoff: 480000 executor TASKS for 1500 streams (the trap), tiny worker residency per stream
    "async-handoff.prom": mvc("handoff", "handoff", TERM_HANDOFF, RES_HANDOFF, 150.5, tasks=480000),
    # no `application` common tag and the pool-wide counter without labels
    "async-pinned-no-app-tag.prom": mvc("pinned", "pinned", TERM_PINNED, RES_PINNED, 3600.25, app=False),
    # pre-patch backend: none of the contract series
    "async-legacy-no-dispatch-metric.prom": "\n".join(
        [f'tweebyte_pool_size{{{APP}}} 400.0', f'tweebyte_pool_max_size{{{APP}}} 400.0',
         f'tweebyte_pool_tasks_completed{{{APP}}} 9000.0', f'tweebyte_pool_rejections_total{{{APP}}} 12.0',
         f'tweebyte_ai_mock_tokens_per_response{{{APP}}} 150.0', f'tweebyte_ai_backend_info{{{APP},backend="mock"}} 1.0',
         f'tweebyte_ai_e2e_seconds_count{{{APP},outcome="success"}} 1500.0', ""]),
    # dispatch gate present but the stream/busy series are not (partial backend)
    "async-dispatch-only.prom": "\n".join(
        [f'tweebyte_pool_max_size{{{APP}}} 400.0', f'tweebyte_pool_dispatch_mode_info{{{APP},mode="handoff"}} 1.0', ""]),
    "async-dispatch-ambiguous.prom": "\n".join(
        [f'tweebyte_pool_dispatch_mode_info{{{APP},mode="pinned"}} 1.0',
         f'tweebyte_pool_dispatch_mode_info{{{APP},mode="handoff"}} 1.0', ""]),
    # WebFlux: its own in-flight gauge, NO MVC-specific series at all
    "reactive.prom": "\n".join(
        [f'tweebyte_ai_mock_tokens_per_response{{{APP}}} 150.0', f'tweebyte_ai_backend_info{{{APP},backend="mock"}} 1.0',
         f'tweebyte_reactive_inflight_streams{{{APP}}} 64.0',
         f'tweebyte_reactive_streams_completed_total{{{APP}}} 7000.0',
         f'tweebyte_reactive_streams_cancelled_total{{{APP}}} 3.0', f'tweebyte_reactive_streams_errored_total{{{APP}}} 0.0',
         f'tweebyte_ai_e2e_seconds_count{{{APP},outcome="success"}} 7000.0',
         f'tweebyte_ai_e2e_seconds_sum{{{APP},outcome="success"}} 14000.0',
         f'tweebyte_ai_e2e_seconds_count{{{APP},outcome="error"}} 0.0', f'tweebyte_ai_e2e_seconds_count{{{APP},outcome="cancel"}} 3.0', ""]),
    # reactive scrape that lacks even the in-flight gauge (stale build): must fail its OWN preflight
    "reactive-no-inflight.prom": "\n".join(
        [f'tweebyte_ai_backend_info{{{APP},backend="mock"}} 1.0', f'tweebyte_reactive_streams_completed_total{{{APP}}} 1.0', ""]),
}
for name, text in files.items():
    (OUT / name).write_text(text)
    print(f"wrote {name} ({len(text.splitlines())} lines)")
