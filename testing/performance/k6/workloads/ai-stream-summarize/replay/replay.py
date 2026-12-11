"""Recompute published streaming measurements using only the tracked benchmark inputs."""
import argparse
import csv
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT.parents[4] / 'RESULTS.md'
ARMS = ('async-pinned', 'async-handoff', 'reactive')
PATTERN = re.compile(r'(\d+\.\d+)(†?) / (\d+\.\d+)% / (\d+)')

def check_public_results(points_path):
    primary = RESULTS.read_text(encoding="utf-8").split('### 4.3 ', 1)[1].split('### 4.4 ', 1)[0]
    published = {}
    for line in primary.splitlines():
        if line.startswith('#### W'):
            workload = line.split()[1]
        if not re.match(r'^\| \d+ \|', line):
            continue
        rate, *cells = (s.strip() for s in line.strip('|').split('|'))
        for arm, cell in zip(ARMS, cells, strict=True):
            if match := PATTERN.fullmatch(cell):
                latency, diagnostic, errors, count = match.groups()
                published[workload, arm, rate] = (latency, errors, count, 'transport-limited' if diagnostic else 'measured')
            elif cell not in ('–', '—', '-'):
                raise ValueError(f'unrecognized published cell: {cell}')
    with points_path.open(newline='') as f:
        actual = {(r['workload'], r['arm'], r['rps']):
                  (r['p99_s'], r['not_successful_pct'], r['n_runs'], r['status']) for r in csv.DictReader(f)}
    if published != actual or not actual:
        diff = [k for k in sorted(published.keys() | actual.keys()) if published.get(k) != actual.get(k)]
        raise ValueError(f'generated points differ from RESULTS.md: {diff}')
    print(f'Verified {len(actual)} primary-grid cells against RESULTS.md')

def table(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)

def export_tables(out):
    report = json.loads((out / 'benchmark-summary.json').read_text())
    cell_fields = ('n','p99_mean_ms','p99_min_ms','p99_max_ms','starts','successes','non_success','non_success_pct')
    table(out/'primary-latency.csv',[dict(zip(('workload','arm','offered_rps'),k.split('/')),**{a:v[a] for a in cell_fields}) for k,v in report['cells'].items()])
    table(out/'capacity.csv',[dict(workload=k,**v) for k,v in report['capacity'].items()])
    table(out/'high-load-outcomes.csv',[dict(zip(('workload','arm','offered_rps'),k.split('/')),**v) for k,v in report['high_load_three_arm'].items()])
    table(out/'worker-occupancy.csv',[dict(zip(('workload','offered_rps','arm'),k.split('/')),**v) for k,v in report['mechanism'].items()])
    table(out/'pool-sweep.csv',[dict(zip(('workload','pool'),k.split('/')),offered_rps=r,**v) for k,rr in report['pool_sweep'].items() for r,v in rr.items()])
    table(out/'output-length.csv',[dict(zip(('tokens','arm','offered_rps'),k.split('/')),**v) for k,v in report['tokens'].items() if k != 'excluded'])
    table(out/'buffered-control.csv',[dict(zip(('arm','offered_rps'),k.split('/')),**v) for k,v in report['buffered'].items()])
    handoff_framing = []
    for prompt, (starts, indeterminate, incomplete) in report['live']['handoff_by_prompt'].items():
        handoff_framing.append(dict(
            arm='async-handoff', prompt=prompt, attempts=starts,
            indeterminate_well_framed=indeterminate, incomplete_http_200=incomplete,
        ))
    table(out/'live-framing.csv', report['live']['original_framing'] + handoff_framing)

if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out', type=Path, required=True, help='new or empty output directory')
    out = cli.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        cli.error('--out must be empty')
    for name in ('summarize.py','plot.py','topology.py'):
        subprocess.run([sys.executable, '-E', '-B', str(ROOT/name), str(out)], check=True)
    check_public_results(out/'plotted-points.csv')
    export_tables(out)
    print(f'Wrote benchmark tables and figures to {out}')
