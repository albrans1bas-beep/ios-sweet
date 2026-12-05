#!/usr/bin/env python3
"""Tests for tools/sweet-metric-gate.py (issue #8).

The gate decides whether a build fails, and until now it had no suite at all.
These checks pin the behaviour that matters:

  * identical metrics pass, a small regression passes, a large one fails;
  * a missing performance metric is skipped (we do not always measure it);
  * a missing SAFETY metric must not pass - "unknown" is not "fine";
  * the table output is ASCII, because the product is a Windows app and an em
    dash renders as a question mark in the runner's pane.

Run: python tools/test_sweet_metric_gate.py
Exit status is 0 when every check passes.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from test_sweet_boot_to_home import run_block

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(HERE, 'sweet-metric-gate.py')
BASELINE = os.path.join(HERE, '..', 'docs', 'metrics-baseline.json')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def run_gate(payload):
    tmp = tempfile.mkdtemp()
    cur = os.path.join(tmp, 'cur.json')
    with open(cur, 'w', encoding='utf-8') as f:
        json.dump(payload, f)
    r = subprocess.run([sys.executable, GATE, '--current', cur, '--baseline', BASELINE],
                       encoding='utf-8', errors='replace', capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def main():
    with open(BASELINE, encoding='utf-8') as f:
        base = json.load(f)

    # 1. identical metrics: pass
    same = {k: v['value'] for k, v in base.items() if isinstance(v, dict) and 'value' in v}
    rc, out = run_gate(same)
    check('identical metrics pass', rc == 0, f'rc={rc}')

    # 2. a 10 % regression is inside the default 20 % threshold: pass
    small = dict(same)
    if 'app_launch_s' in small:
        small['app_launch_s'] = small['app_launch_s'] * 1.10
    rc, out = run_gate(small)
    check('a 10% regression passes (threshold is 20%)', rc == 0, f'rc={rc}')

    # 3. a 25 % regression fails
    big = dict(same)
    if 'app_launch_s' in big:
        big['app_launch_s'] = big['app_launch_s'] * 1.25
    rc, out = run_gate(big)
    check('a 25% regression fails', rc != 0, f'rc={rc}')

    # 4. performance metric not measured: skipped, still passes (documented)
    rc, out = run_gate({'panic_count': 0, 'hfs_errors': 0})
    check('a performance metric that was not measured is skipped, not failed',
          rc == 0 and 'skipped: not measured this run' in out, f'rc={rc}')

    # 5. SAFETY metric not measured: must NOT pass (issue #8)
    rc, out = run_gate({})
    check('an unmeasured panic_count / hfs_errors does not pass (issue #8)',
          rc != 0, f'rc={rc} - a run that panics may write no metrics at all')

    # 6. ASCII output only - the product is a Windows app
    rc, out = run_gate(same)
    bad = sorted({c for c in out if ord(c) > 127})
    check('the gate prints ASCII only (Windows console)', not bad,
          f'non-ASCII: {[hex(ord(c)) for c in bad]}' if bad else 'ascii')

    # 7. an unmeasured SAFETY metric fails but is NOT called a regression:
    # run 46870937857 died at startup (bad -chardev), sweetlog.txt never
    # existed, so hfs_errors was unmeasured - and the gate printed
    # "regressed > 20% vs baseline: hfs_errors", which no one measured.
    # The summary must say "not measured", never "regressed", for it.
    rc, out = run_gate({'panic_count': 0})
    summary = [l for l in out.splitlines() if l.startswith('metric-gate: FAIL')]
    check('an unmeasured safety metric is reported as not measured, not a regression',
          rc != 0 and summary and 'not measured' in summary[0]
          and 'regressed' not in ' '.join(summary),
          f'rc={rc} - summary: {summary}')

    # 8. a real regression is still called a regression (check 7 must not
    # have softened the summary for a measured count above baseline)
    rc, out = run_gate(dict(same, hfs_errors=3))
    summary = [l for l in out.splitlines() if l.startswith('metric-gate: FAIL')]
    check('a measured safety count above baseline is still called a regression',
          rc != 0 and summary and 'regressed' in summary[0]
          and 'hfs_errors' in summary[0],
          f'rc={rc} - summary: {summary}')

    # Exercise the workflow producer and the gate together (#107, #124).
    for label, ring, hfs, panic, expected_rc in (
        ('missing ring', None, None, 0, 1),
        ('clean ring', b'normal boot', 0, 0, 0),
        ('corrupt volume', b'hfs_swap_BTNode', 1, 0, 1),
        ('panic in ring', b'SWEET EARLY PANIC:', 0, 1, 1),
    ):
        with tempfile.TemporaryDirectory() as tmp:
            outdir = Path(tmp, 'qemu-out')
            outdir.mkdir()
            (outdir / 'result.json').write_text('{"status":"no_panic_observed"}')
            if ring is not None:
                Path(tmp, 'sweetlog.txt').write_bytes(ring)
            else:
                # Live metrics can already exist when this step runs.
                (outdir / 'metrics.json').write_text('{"hfs_errors":{"value":0,"unit":""}}')
            rc, output, metrics = run_block(tmp)
            check(label + ': producer runs', rc == 0, output if rc else '')
            if rc == 0:
                check(label + ': safety metrics',
                      metrics.get('hfs_errors', {}).get('value') == hfs
                      and metrics['panic_count']['value'] == panic)
                gate_rc, output = run_gate(metrics)
                check(label + ': gate verdict', gate_rc == expected_rc, f'rc={gate_rc}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
