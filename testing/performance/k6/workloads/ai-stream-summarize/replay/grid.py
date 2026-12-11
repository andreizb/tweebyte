"""Join the primary grid to the selected run-level measurements."""
import csv
from statistics import mean

def read(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))

def key(row):
    return row['campaign_id'], row['run_id'], row['attempt']

def by_id(rows):
    by_key = {key(r): r for r in rows}
    if len(by_key) != len(rows):
        raise ValueError('duplicate selected run')
    return by_key

def parse_ref(ref):
    batch, rest = ref.split(':', 1)
    run, attempt = rest.rsplit('#', 1)
    return batch, run, attempt

def load_grid(data):
    runs = read(data / 'selected-runs.csv')
    overload = read(data / 'overload-outcomes.csv')
    selected, diag = by_id(runs), by_id(overload)
    result, seen, used = [], set(), set()
    for c in read(data / 'primary-grid.csv'):
        ids = [parse_ref(x) for x in c['sources'].split(';')]
        row_key = (c['workload'], c['arm'], c['rps'])
        if row_key in seen or used.intersection(ids) or len(set(ids)) != len(ids):
            raise ValueError(f'duplicate cell or run: {row_key}')
        seen.add(row_key)
        used.update(ids)
        rows = [selected[i] for i in ids]
        for r in rows:
            expected = (*row_key, '400', '150', 'sse', 'mock', 'canonical')
            actual = tuple(r[k] for k in ('workload','arm','rps','pool','tokens_per_response','transport','backend','prompt_variant'))
            if expected != actual:
                raise ValueError(f'incompatible configuration: {r["run_id"]}')
        if c['status'] == 'measured' and all(r['inclusion'] == 'measured' for r in rows):
            starts = sum(int(r['attempted_main']) for r in rows)
            successes = sum(int(r['success_count']) for r in rows)
            p99_ms = str(mean(float(r['success_p99']) for r in rows))
            diag_p99_ms = ''
        elif c['status'] == 'transport-limited' and len(rows) == 1 and rows[0]['inclusion'] == 'transport-diagnostic':
            d = diag[ids[0]]
            starts = int(d['main_starts'])
            successes = int(d['success_n'])
            p99_ms = ''
            diag_p99_ms = d['p99_validated_successes_ms']
        else:
            raise ValueError(f'bad status: {row_key}')
        if not (0 <= successes <= starts):
            raise ValueError(f'invalid counts: {row_key}')
        result.append(dict(c, view='primary-grid', n_runs=str(len(ids)), main_starts=str(starts),
                           validated_successes=str(successes), main_non_success=str(starts-successes),
                           mean_of_run_success_p99_ms=p99_ms, diagnostic_success_only_p99_ms=diag_p99_ms,
                           comparison_status=c['status']))
    return runs, overload, result
