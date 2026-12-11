"""Summarize selected streaming benchmark measurements (no load generation)."""
import csv
import json
import math
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path
from grid import load_grid

ROOT = Path(__file__).resolve().parent
EV = ROOT / 'data'
OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
rows, oo, fig = load_grid(EV)
R = {}

def f(x):
    return float(x) if x not in ('', None) else None

def sel(**kw):
    out = []
    for r in rows:
        if all(str(r[k]) == str(v) for k, v in kw.items()):
            out.append(r)
    return out

def prim(wl, arm, rps, inclusion='measured'):
    """Primary configuration runs: T=400, 150 tokens, SSE, mock, canonical prompt. The pool-sweep runs at
    T=400 (W0 195 and 240, W1 180 and 220) are a separate block and are not pooled with the primary cells."""
    return [r for r in rows if r['workload'] == wl and r['arm'] == arm and float(r['rps']) == rps
            and r['pool'] == '400' and r['tokens_per_response'] == '150' and r['transport'] == 'sse'
            and r['backend'] == 'mock' and r['inclusion'] == inclusion
            and r['group'] in ('primary', 'transition')]

def cell(rs):
    p99 = [f(r['success_p99']) for r in rs]
    starts = sum(int(float(r['attempted_main'])) for r in rs)
    succ = sum(int(float(r['success_count'])) for r in rs)
    res = [f(r['residency_mean_s']) for r in rs if r['residency_mean_s']]
    rej = [f(r['reject_delta_main']) for r in rs if r['reject_delta_main']]
    return {
        'n': len(rs), 'runs': sorted(r['run_id'] + '#' + r['attempt'] for r in rs),
        'p99_mean_ms': round(st.mean(p99), 3), 'p99_min_ms': min(p99), 'p99_max_ms': max(p99),
        'p99_runs_ms': p99, 'starts': starts, 'successes': succ, 'non_success': starts - succ,
        'non_success_pct': round(100 * (starts - succ) / starts, 3) if starts else None,
        'completion_rps_mean': round(st.mean(f(r['success_completion_rps']) for r in rs), 3),
        'residency_s_mean': round(st.mean(res), 4) if res else None,
        'residency_s_runs': res,
        'server_rejects_main': sum(rej) if rej else None,
        'reset': sum(int(float(r['err_conn_reset'] or 0)) for r in rs),
        'eof': sum(int(float(r['err_eof'] or 0)) for r in rs),
        'req_timeout': sum(int(float(r['err_req_timeout'] or 0)) for r in rs),
        'attempted_rps_mean': round(st.mean(f(r['attempted_rps']) for r in rs), 3),
        'success_mean_ms': round(st.mean(f(r['success_mean']) for r in rs), 3),
    }

# A. figure-source consistency and the primary-grid counts
prim_rows = [r for r in fig if r['view'] == 'primary-grid']
R['figure_source'] = {
    'rows': len(fig), 'primary_grid_rows': len(prim_rows),
    'primary_grid_runs': sum(int(r['n_runs']) for r in prim_rows),
    'primary_grid_starts': sum(int(r['main_starts']) for r in prim_rows),
    'rates_per_workload_arm': {f"{w}/{a}": sorted({int(r['rps']) for r in prim_rows if r['workload'] == w and r['arm'] == a})
                               for w in ('W0', 'W1', 'W2') for a in ('async-pinned', 'async-handoff', 'reactive')},
    'measured_rows': sum(1 for r in prim_rows if r['comparison_status'] == 'measured'),
    'transport_limited_rows': [f"{r['workload']}/{r['arm']}/{r['rps']}" for r in prim_rows if r['comparison_status'] == 'transport-limited'],
}
# Accepted primary-configuration runs and their main-phase starts (measured only).
acc = [r for r in rows if r['inclusion'] == 'measured' and r['pool'] == '400' and r['tokens_per_response'] == '150'
       and r['transport'] == 'sse' and r['backend'] == 'mock' and r['group'] in ('primary', 'transition')]
R['primary_accepted'] = {'runs': len(acc), 'starts': sum(int(float(r['attempted_main'])) for r in acc)}
inc = defaultdict(int)
for r in rows: inc[r['inclusion']] += 1
R['selected_attempts'] = {'total': len(rows), 'by_inclusion': dict(inc)}
# Cohorts are identified by anonymous batch labels; timing receipts are not needed.

# B. repeated and headline cells per workload and arm
cells = {}
for wl, rates in {'W0': [190, 200, 205, 210, 215, 220, 225, 230, 250, 260, 275, 285, 650],
                  'W1': [175, 190, 195, 200, 205, 210, 215, 220, 225, 400, 650],
                  'W2': [100, 120, 125, 130, 135, 140, 145, 150, 155, 175, 650]}.items():
    for arm in ('async-pinned', 'async-handoff', 'reactive'):
        for rps in rates:
            rs = prim(wl, arm, rps)
            if rs: cells[f'{wl}/{arm}/{rps}'] = cell(rs)
R['cells'] = cells

def ratio(wl, rps, arm='async-pinned'):
    a, b = cells.get(f'{wl}/{arm}/{rps}'), cells.get(f'{wl}/reactive/{rps}')
    return round(a['p99_mean_ms'] / b['p99_mean_ms'], 3) if a and b else None
R['ratios_pinned'] = {f'{wl}/{r}': ratio(wl, r) for wl, rr in {'W0': [205, 210, 215, 220, 225, 230, 260, 275, 285], 'W1': [190, 200, 210, 220], 'W2': [120, 125, 130, 135, 140, 145, 150, 155]}.items() for r in rr}
R['ratios_handoff'] = {f'{wl}/{r}': ratio(wl, r, 'async-handoff') for wl, rr in {'W0': [205, 210, 215, 220, 225, 230, 260, 275, 285], 'W1': [190, 195, 200, 205, 210, 215, 220], 'W2': [120, 125, 130, 135, 140, 145, 150, 155]}.items() for r in rr}
R['handoff_minus_webflux_ms'] = {f'{wl}/{r}': round(cells[f'{wl}/async-handoff/{r}']['p99_mean_ms'] - cells[f'{wl}/reactive/{r}']['p99_mean_ms'], 1)
                                 for wl, rr in {'W0': [205, 210, 215, 220, 225, 230, 250, 260, 275, 285], 'W1': [190, 195, 200, 205, 210, 215, 220], 'W2': [120, 125, 130, 135, 140, 145, 150, 155]}.items()
                                 for r in rr if f'{wl}/async-handoff/{r}' in cells and f'{wl}/reactive/{r}' in cells}
# complete separation of per-run p99 values in repeated cells
sep = {}
for key, c in cells.items():
    wl, arm, rps = key.split('/')
    if arm == 'async-pinned' and c['n'] >= 5:
        w = cells.get(f'{wl}/reactive/{rps}')
        if w and w['n'] >= 5:
            sep[f'{wl}/{rps}'] = {'pinned_min': c['p99_min_ms'], 'webflux_max': w['p99_max_ms'], 'separated': c['p99_min_ms'] > w['p99_max_ms'],
                                  'pinned_span': c['p99_max_ms'] - c['p99_min_ms'], 'webflux_span': w['p99_max_ms'] - w['p99_min_ms']}
R['separation'] = sep

# C. capacity relation (below-transition reference cells and bracketing cells)
ref = {'W0': 210, 'W1': 190, 'W2': 125}
brk = {'W0': (215, 220), 'W1': (200, 210), 'W2': (140, 145)}
cap = {}
for wl in ('W0', 'W1', 'W2'):
    c0 = cells[f'{wl}/async-pinned/{ref[wl]}']
    b = [cells[f'{wl}/async-pinned/{x}'] for x in brk[wl]]
    es = st.mean([v for c in b for v in c['residency_s_runs']])
    mu = st.mean([c['completion_rps_mean'] for c in b])
    cap[wl] = {'ref_rate': ref[wl], 'E_S0_s': c0['residency_s_mean'], 'nominal_T_over_ES0': round(400 / c0['residency_s_mean'], 2),
               'bracket': brk[wl], 'bracket_ratios': [ratio(wl, x) for x in brk[wl]],
               'E_S_bracket_s': round(es, 4), 'T_over_ES_bracket': round(400 / es, 2), 'completions_bracket_rps': round(mu, 2),
               'nominal_over_completions_pct': round(100 * (400 / c0['residency_s_mean'] / mu - 1), 2),
               'bracket_capacity_over_completions_pct': round(100 * (400 / es / mu - 1), 2),
               'Q_over_mu_plus_ES_s': round(4000 / mu + es, 2)}
R['capacity'] = cap
R['w2_residency_by_rate'] = {r: cells[f'W2/async-pinned/{r}']['residency_s_mean'] for r in (100, 120, 125, 130, 135, 140, 145, 150, 155)}
R['w1_residency_by_rate'] = {r: cells[f'W1/async-pinned/{r}']['residency_s_mean'] for r in (175, 190, 200, 210)}
# Saturated plateaus (accepted-request p99): cell means of MVC pinned at the primary rates with admission rejections
plate = {}
for wl, rr in {'W0': [250, 260, 275, 285, 300, 350, 400, 500, 650], 'W1': [220, 225, 250, 300, 350, 400, 500, 650], 'W2': [175, 190, 200, 210, 225, 250, 300, 350, 400, 500, 650]}.items():
    means = [cell(prim(wl, 'async-pinned', rps))['p99_mean_ms'] for rps in rr]
    assert all((cell(prim(wl, 'async-pinned', rps))['server_rejects_main'] or 0) > 0 for rps in rr), wl
    plate[wl] = [min(means), max(means)]
R['pinned_plateau_p99_ms'] = plate
over = {}
for wl in ('W0', 'W1', 'W2'):
    c = cell(prim(wl, 'async-pinned', 650))
    over[wl] = {'p99_ms': c['p99_mean_ms'], 'non_success_pct': c['non_success_pct'], 'server_rejects_main': c['server_rejects_main'],
                'starts': c['starts'], 'one_minus_mu_over_lambda_pct': round(100 * (1 - cap[wl]['completions_bracket_rps'] / 650), 1)}
R['overload_650_pinned'] = over

# D. MVC mechanism (direct counters)
M = {}
by_cell = defaultdict(list)
for row in csv.DictReader(open(EV / 'occupancy-counters.csv', newline='')):
    by_cell[row['workload'], row['arm'], row['rps']].append(row)
by_run = {(r['campaign_id'], r['run_id'], r['attempt']): r for r in rows}
assert len(by_cell) == 9
for (wl, arm, rps), counter_rows in by_cell.items():
    rs = [by_run[r['campaign_id'], r['run_id'], r['attempt']] for r in counter_rows]
    assert len(rs) == 5 and all(r['inclusion'] == 'measured' for r in rs)
    c = cell(rs)
    aggregate = {'repetitions': c['n'], 'client_validated_n': c['successes'],
                 'client_errors': c['non_success'], 'mean_per_run_client_p99_ms': c['p99_mean_ms'],
                 'run_client_p99_min_ms': c['p99_min_ms'], 'run_client_p99_max_ms': c['p99_max_ms'],
                 'reset': c['reset'], 'eof': c['eof'],
                 'server_completed_n': None, 'residency_ms_per_completed': None,
                 'mean_occupied_stream_pool_workers': None, 'stream_pool_observed_s': None}
    if arm != 'reactive':
        total = lambda k: sum(float(r[k]) for r in counter_rows)
        completed, observed = int(total('srv_term_completed')), total('span_elapsed_s')
        aggregate.update(server_completed_n=completed, stream_pool_observed_s=observed,
                         server_completions_per_s=round(completed / observed, 2),
                         residency_ms_per_completed=1000 * total('residency_sum_s') / total('residency_count'),
                         mean_occupied_stream_pool_workers=total('busy_delta_s') / observed)
    M[f'{wl}/{rps}/{arm}'] = aggregate
R['mechanism'] = M

# E. pool-size sweep
pool = {}
for wl in ('W0', 'W1', 'W2'):
    for T in ('200', '400', '800'):
        rs = [r for r in rows if r['workload'] == wl and r['arm'] == 'async-pinned' and r['pool'] == T and r['tokens_per_response'] == '150'
              and r['transport'] == 'sse' and r['backend'] == 'mock' and r['inclusion'] == 'measured'
              and 'pool-sweep' in (r['reported_groups'] + ';' + r['group'])]
        by = defaultdict(list)
        for r in rs: by[float(r['rps'])].append(r)
        pts = {}
        for rps in sorted(by):
            c = cell(by[rps]); pts[int(rps)] = {k: c[k] for k in ('n', 'p99_mean_ms', 'p99_min_ms', 'p99_max_ms', 'non_success_pct', 'completion_rps_mean', 'residency_s_mean', 'server_rejects_main', 'starts')}
            pts[int(rps)]['order'] = sorted(int(r['order']) for r in by[rps]); pts[int(rps)]['campaign'] = sorted({r['campaign_id'] for r in by[rps]})
        pool[f'{wl}/T{T}'] = pts
R['pool_sweep'] = pool
R['pool_nominal_from_T400_ref'] = {f'{wl}/T{T}': round(int(T) / cap[wl]['E_S0_s'], 1) for wl in cap for T in (200, 400, 800)}

# F. output-token probe and G. buffered probe
tok = {}
for r in rows:
    if r['group'] == 'probe-output' and r['inclusion'] == 'measured':
        c = cell([r]); tok[f"k{r['tokens_per_response']}/{r['arm']}/{r['rps']}"] = {k: c[k] for k in ('p99_mean_ms', 'non_success_pct', 'completion_rps_mean', 'residency_s_mean', 'server_rejects_main', 'starts')}
tok['excluded'] = [r['run_id'] for r in rows if r['group'] == 'probe-output' and r['inclusion'] != 'measured']
R['tokens'] = tok
buf = {}
for arm in ('async-pinned', 'reactive'):
    for rps in (100, 200, 400):
        rs = [r for r in rows if r['group'] == 'probe-buffered' and r['arm'] == arm and float(r['rps']) == rps]
        c = cell(rs); buf[f'{arm}/{rps}'] = {k: c[k] for k in ('n', 'p99_mean_ms', 'p99_min_ms', 'p99_max_ms', 'non_success_pct', 'completion_rps_mean', 'server_rejects_main', 'starts')}
        buf[f'{arm}/{rps}']['order'] = sorted(int(r['order']) for r in rs)
R['buffered'] = buf

# H. overload outcomes (transport-limited handoff recoveries, latest isolated attempt)
diag = {}
for r in oo:
    if r['cell_status'] != 'TRANSPORT_LIMITED': continue
    g = lambda k: int(float(r[k] or 0))
    nominal = int(float(r['offered_rps']) * 180)
    d = {'campaign': r['campaign_id'], 'run_id': r['run_id'], 'attempt': r['attempt'], 'nominal_starts': nominal, 'launched': g('main_starts'),
         'not_launched': nominal - g('main_starts'), 'successes': g('success_n'), 'http_error': g('http_5xx'),
         'failed_to_start': g('addr_unavail') + g('dial_timeout'), 'addr_unavail': g('addr_unavail'), 'dial_timeout': g('dial_timeout'),
         'open_stream': g('conn_reset') + g('eof') + g('req_timeout'), 'reset': g('conn_reset'), 'eof': g('eof'), 'req_timeout': g('req_timeout'),
         'p99_successes_s': round(float(r['p99_validated_successes_ms']) / 1000, 2)}
    d['sum_check'] = d['successes'] + d['http_error'] + d['failed_to_start'] + d['open_stream'] == d['launched']
    d['success_pct'] = round(100 * d['successes'] / d['launched'], 1)
    diag[f"{r['workload']}/{r['offered_rps']}"] = d
R['transport_limited_handoff'] = diag
okrows = {f"{r['workload']}/{r['arm']}/{r['offered_rps']}": r for r in oo if r['cell_status'] == 'OK'}
R['overload_ok_outcomes'] = {k: {'starts': int(v['main_starts']), 'success': int(v['success_n']), 'http_5xx': int(float(v['http_5xx'] or 0)),
                                 'reset': int(float(v['conn_reset'] or 0)), 'req_timeout': int(float(v['req_timeout'] or 0))} for k, v in okrows.items()}

# I. live probes
live = {'original_framing': list(csv.DictReader(open(EV / 'qwen-framing-summary.csv', newline=''))),
        'handoff_integration': list(csv.DictReader(open(EV / 'qwen-handoff-integration.csv', newline='')))}
o = live['original_framing']
live['original_totals'] = {'attempts': sum(int(x['attempts']) for x in o), 'validated': sum(int(x['validated_completions']) for x in o), 'failures': sum(int(x['failures']) for x in o), 'runs': sum(int(x['n_runs']) for x in o)}
h = live['handoff_integration']
live['handoff_totals'] = {'starts': sum(int(x['main_starts']) for x in h), 'well_framed': sum(int(x['indeterminate_well_framed']) for x in h), 'incomplete_200': sum(int(x['incomplete_http_200']) for x in h), 'transport': sum(int(x['transport_errors']) for x in h), 'runs': len(h)}
by_prompt = defaultdict(lambda: [0, 0, 0])
for x in h:
    b = by_prompt[x['prompt_size']]; b[0] += int(x['main_starts']); b[1] += int(x['indeterminate_well_framed']); b[2] += int(x['incomplete_http_200'])
live['handoff_by_prompt'] = dict(by_prompt)
R['live'] = live

# J. W2/125 same cohort, K. W1 late block and controls
R['w2_125_same_cohort'] = json.load(open(EV / 'w2-125-same-cohort.json'))
late = {}
for rps in (195, 205, 215):
    rs = [r for r in rows if r['inclusion'] == 'w1-original-late-block' and float(r['rps']) == rps]
    c = cell(rs); late[rps] = {k: c[k] for k in ('n', 'p99_mean_ms', 'non_success_pct', 'completion_rps_mean', 'residency_s_mean', 'server_rejects_main')}
    late[rps]['order'] = sorted(int(r['order']) for r in rs)
R['w1_late_block'] = late
late_period = {}
for label, cond in {'W1 pool-sweep T400': lambda r: r['group'] == 'pool-sweep' and r['workload'] == 'W1' and r['pool'] == '400',
                    'W0 pool-sweep T400': lambda r: r['group'] == 'pool-sweep' and r['workload'] == 'W0' and r['pool'] == '400'}.items():
    rs = [r for r in rows if cond(r)]
    late_period[label] = {'orders': sorted(int(r['order']) for r in rs),
                          'completion_range': [min(f(r['success_completion_rps']) for r in rs), max(f(r['success_completion_rps']) for r in rs)],
                          'residency_range': [min(f(r['residency_mean_s']) for r in rs), max(f(r['residency_mean_s']) for r in rs)]}
R['late_period_cells'] = late_period
ctl = json.load(open(EV / 'w1-controls.json'))
cby = defaultdict(list)
for x in ctl['order']: cby[x['offered_rps']].append(x)
R['w1_controls'] = {str(k): {'n': len(v), 'p99_mean_ms': round(st.mean(x['success_p99'] for x in v), 2), 'p99_runs': [x['success_p99'] for x in v],
                             'completion_range': [min(x['success_completion_rps'] for x in v), max(x['success_completion_rps'] for x in v)],
                             'residency_range': [min(x['residency_mean_s'] for x in v), max(x['residency_mean_s'] for x in v)],
                             'non_success_runs': [x['non_success'] for x in v], 'rejects_runs': [x['reject_delta_main'] for x in v],
                             'reset_eof_runs': [x['err_conn_reset'] + x['err_eof'] for x in v]} for k, v in sorted(cby.items())}
R['w1_controls_all'] = {'completion_range': [min(x['success_completion_rps'] for x in ctl['order']), max(x['success_completion_rps'] for x in ctl['order'])],
                        'residency_range': [min(x['residency_mean_s'] for x in ctl['order']), max(x['residency_mean_s'] for x in ctl['order'])],
                        'contrast_195_200': ctl['contrast_195_200']}
# L. calibration facts
cal = json.load(open(ROOT.parent / 'calibration' / 'calibration.json'))
R['calibration'] = {'collected_at': cal['collected_at'], 'n_ttft': cal['ttft_ms_observed'], 'n_itl': cal['itl_ms_observed'],
                    'tokens_per_stream': sorted(set(cal['token_counts'])),
                    'ttft': {k: (cal['ttft_fits'][k] if not isinstance(cal['ttft_fits'][k], dict) else {kk: cal['ttft_fits'][k][kk] for kk in ('aic', 'bic')}) for k in cal['ttft_fits']},
                    'itl': {k: (cal['itl_fits'][k] if not isinstance(cal['itl_fits'][k], dict) else {kk: cal['itl_fits'][k][kk] for kk in ('aic', 'bic')}) for k in cal['itl_fits']},
                    'ttft_lognormal': cal['ttft_fits']['lognormal'], 'itl_gamma': cal['itl_fits']['gamma']}
ln, gm = cal['ttft_fits']['lognormal'], cal['itl_fits']['gamma']
import math
R['calibration']['expected_150_token_stream_ms'] = round(math.exp(ln['mu'] + ln['sigma'] ** 2 / 2) + 149 * gm['shape'] * gm['scale'], 1)
R['webflux_w1_100'] = cell(prim('W1', 'reactive', 100))
R['webflux_primary_non_success'] = [f"{r['workload']}/{r['rps']}:{r['main_non_success']}" for r in prim_rows if r['arm'] == 'reactive' and int(r['main_non_success'])]
R['w0_webflux_band_ms_205_230'] = [min(v for rps in (205, 210, 215, 220, 225, 230) for v in cells[f'W0/reactive/{rps}']['p99_runs_ms']),
                                   max(v for rps in (205, 210, 215, 220, 225, 230) for v in cells[f'W0/reactive/{rps}']['p99_runs_ms'])]
# M. High-load outcomes for all three arms at W0, W1 and W2 x 400, 500 and 650 requests per second.
# Each cell is the run plotted in the primary grid, selected by its exact (campaign, run, attempt)
# from the figure-source sources key. Client outcomes come from overload-outcomes.csv where it lists
# the attempt (all transport-limited runs); otherwise from the lock file, where the HTTP failures are
# errors minus the categorised transport errors. The rule is asserted against every measured row
# that both files list.
oo_by_id = {(r['campaign_id'], r['run_id'], r['attempt']): r for r in oo}
lock_by_id = {(r['campaign_id'], r['run_id'], r['attempt']): r for r in rows}
ERR = ('err_dial_timeout', 'err_req_timeout', 'err_addr_unavail', 'err_conn_reset', 'err_conn_refused', 'err_eof', 'err_lgen', 'err_other')
def iv(x):
    return int(float(x)) if x not in ('', None) else 0
def lock_outcomes(s):
    launched, succ = iv(s['attempted_main']), iv(s['success_count'])
    http = iv(s['errors']) - sum(iv(s[c]) for c in ERR)
    notconn = iv(s['err_addr_unavail']) + iv(s['err_dial_timeout']) + iv(s['err_conn_refused'])
    stream = iv(s['err_conn_reset']) + iv(s['err_eof']) + iv(s['err_req_timeout'])
    assert iv(s['err_lgen']) + iv(s['err_other']) + iv(s['out_indeterminate']) == 0, s['run_id']
    return launched, succ, http, notconn, stream, float(s['success_p99'])
def oo_outcomes(o):
    return (int(o['main_starts']), int(o['success_n']), int(float(o['http_5xx'] or 0)),
            int(o['addr_unavail']) + int(o['dial_timeout']), int(o['conn_reset']) + int(o['eof']) + int(o['req_timeout']),
            float(o['p99_validated_successes_ms']))
for k, o in oo_by_id.items():
    if o['cell_status'] == 'OK':
        x, y = lock_outcomes(lock_by_id[k]), oo_outcomes(o)
        assert x[:5] == y[:5] and abs(x[5] - y[5]) < 0.01, (k, x, y)
fig_by = {(r['workload'], r['arm'], int(float(r['rps']))): r for r in prim_rows}
hl = {}
for wl in ('W0', 'W1', 'W2'):
    for rps in (400, 500, 650):
        for arm in ('async-pinned', 'async-handoff', 'reactive'):
            fr = fig_by[(wl, arm, rps)]
            src = fr['sources'].split(';')
            assert len(src) == 1, (wl, arm, rps, src)
            camp, rest = src[0].split(':', 1); run, att = rest.split('#')
            k = (camp, run, att)
            if k in oo_by_id:
                o = oo_by_id[k]; status = o['cell_status']; out = oo_outcomes(o)
            else:
                status = 'OK'; out = lock_outcomes(lock_by_id[k])
            launched, succ, http, notconn, stream, p99 = out
            assert succ + http + notconn + stream == launched, (wl, arm, rps)
            assert (status == 'TRANSPORT_LIMITED') == (fr['comparison_status'] == 'transport-limited'), (wl, arm, rps)
            assert int(fr['main_starts']) == launched and int(fr['validated_successes']) == succ, (wl, arm, rps)
            figp99 = fr['diagnostic_success_only_p99_ms'] if status == 'TRANSPORT_LIMITED' else fr['mean_of_run_success_p99_ms']
            assert abs(float(figp99) - p99) < 0.01, (wl, arm, rps, figp99, p99)
            s = lock_by_id[k]
            hl[f'{wl}/{arm}/{rps}'] = {
                'run': f'{camp}:{run}#{att}', 'status': status,
                'nominal': rps * 180, 'launched': launched, 'not_launched': max(0, rps * 180 - launched),
                'successes': succ, 'not_successful_pct': round(100 * (launched - succ) / launched, 2),
                'http_errors': http, 'not_connected': notconn, 'stream_failures': stream,
                'p99_s': round(p99 / 1000, 3),
                'server_rejects_main': (float(s['reject_delta_main']) if arm == 'async-pinned' and s['reject_delta_main'] else None),
            }
R['high_load_three_arm'] = hl
R['ratios_single_run'] = {f'{wl}/{r}': ratio(wl, r) for wl, r in (('W0', 250), ('W2', 175))}

# E. Expected duration of the generated 150-token schedule. The mock truncates each sampled delay
# to whole milliseconds (at least 1 ms): E = E[max(1, floor TTFT)] + 149 * E[max(1, floor ITL)].
def _e_floor(pdf, lo, hi, step=0.001):
    n = int((hi - lo) / step)
    return sum(max(1, math.floor(lo + (i + 0.5) * step)) * pdf(lo + (i + 0.5) * step) * step for i in range(n))
_mu, _sg = ln['mu'], ln['sigma']
_k, _th = gm['shape'], gm['scale']
_ttft_pdf = lambda x: math.exp(-(math.log(x) - _mu) ** 2 / (2 * _sg * _sg)) / (x * _sg * math.sqrt(2 * math.pi))
_itl_pdf = lambda x: math.exp((_k - 1) * math.log(x) - x / _th - math.lgamma(_k) - _k * math.log(_th))
_et, _ei = _e_floor(_ttft_pdf, 60.0, 320.0), _e_floor(_itl_pdf, 4.0, 26.0)
R['calibration']['expected_generated_150_token_ms_truncated'] = {'ttft_ms': round(_et, 2), 'itl_ms': round(_ei, 3),
                                                                 'stream_ms': round(_et + 149 * _ei, 1)}
(OUT / 'benchmark-summary.json').write_text(json.dumps(R, indent=1, sort_keys=False, default=str))
print('wrote', OUT / 'benchmark-summary.json')
