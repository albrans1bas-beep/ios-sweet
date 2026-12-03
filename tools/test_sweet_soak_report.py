#!/usr/bin/env python3
"""Tests for tools/sweet-soak-report.py (W9, PLAN-V2 R8).

The soak report is the verdict a nightly 60-minute run stands or falls
on, and until now it had no suite at all. These checks pin the rules
that matter:

  * a clean log passes, and a panic / HFS+ damage line fails;
  * a volume fsck repaired is a warning, not a failure - unless
    --fail-on-warn is given;
  * a daemon restarting 5+ times is a spiral, 4 times is not, and
    20+ restarts spread across services is a spiral too;
  * a short soak fails coverage, a full 3600 s soak passes it, and
    the {value, unit} metrics shape counts the same as a bare number;
  * bad input exits 2, and --json prints a verdict a CI step can read.

Run: python tools/test_sweet_soak_report.py
Exit status is 0 when every check passes. No guest, no QEMU, no
socket - log files and metrics.json only, so it runs on Windows too.
"""
import json
import os
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-soak-report.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def run_tool(log_texts, metrics=None, extra_args=None, raw_metrics=None):
    """Run the tool on temp log files; return (rc, stdout+stderr)."""
    tmp = tempfile.mkdtemp()
    paths = []
    for i, text in enumerate(log_texts):
        path = os.path.join(tmp, f'log{i}.txt')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        paths.append(path)
    args = [sys.executable, TOOL] + paths
    if metrics is not None or raw_metrics is not None:
        mpath = os.path.join(tmp, 'metrics.json')
        with open(mpath, 'w', encoding='utf-8') as f:
            if raw_metrics is not None:
                f.write(raw_metrics)
            else:
                json.dump(metrics, f)
        args += ['--metrics', mpath]
    if extra_args:
        args += extra_args
    r = subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout + r.stderr


CLEAN = (
    "kernel: AppleUSBEthernet: up\n"
    "launchd: com.apple.SpringBoard: Service started\n"
    "backboardd: first frame drawn\n"
)


def main():
    # 1. a clean log passes and says R8 holds
    rc, out = run_tool([CLEAN])
    check('a clean log passes', rc == 0 and 'R8 holds' in out, f'rc={rc}')

    # 2. a panic line fails and names the panic
    rc, out = run_tool([CLEAN + "panic(cpu 0 caller 0xffff000123456789): "
                        "Kernel trap\n"])
    check('a panic line fails the soak', rc == 1 and 'panic' in out, f'rc={rc}')

    # 3. HFS+ damage fails
    rc, out = run_tool([CLEAN + "hfs: disk0s1 corrupt - invalid b-tree node\n"])
    check('HFS+ damage fails the soak', rc == 1 and 'hfs' in out, f'rc={rc}')

    # 4. a volume fsck repaired is a warning, not a failure
    rc, out = run_tool([CLEAN + "fsck_hfs: repaired 3 files on disk0s1\n"])
    check('a repaired volume only warns', rc == 0 and 'WARN' in out, f'rc={rc}')

    # 5. --fail-on-warn turns that warning into a failure
    rc, out = run_tool([CLEAN + "fsck_hfs: repaired 3 files on disk0s1\n"],
                       extra_args=['--fail-on-warn'])
    check('--fail-on-warn fails on the warning', rc == 1, f'rc={rc}')

    # 6. one service restarting 5 times is a spiral
    spiral = ''.join(
        "com.apple.SpringBoard: Service exited with abnormal code\n"
        for _ in range(5))
    rc, out = run_tool([CLEAN + spiral])
    check('5 restarts of one service is a spiral',
          rc == 1 and 'daemon spiral' in out and 'SpringBoard' in out,
          f'rc={rc}')

    # 7. four restarts of one service is not a spiral
    calm = ''.join(
        "com.apple.SpringBoard: Service exited with abnormal code\n"
        for _ in range(4))
    rc, out = run_tool([CLEAN + calm])
    check('4 restarts of one service is not a spiral', rc == 0, f'rc={rc}')

    # 8. 20+ restarts spread across services is a spiral too
    spread = ''.join(
        f"com.apple.svc{i}: Service only ran for 2 seconds\n"
        for i in range(7) for _ in range(3))
    rc, out = run_tool([CLEAN + spread])
    check('21 restarts across 7 services is a spiral (total limit 20)',
          rc == 1 and 'daemon spiral' in out and '21 total' in out, f'rc={rc}')

    # 9. a short soak fails coverage
    rc, out = run_tool([CLEAN], metrics={'soak_s': 600})
    check('a 600 s soak fails coverage (expected 3600 s)',
          rc == 1 and 'coverage' in out, f'rc={rc}')

    # 10. a full soak passes coverage
    rc, out = run_tool([CLEAN], metrics={'soak_s': 3600})
    check('a 3600 s soak passes coverage', rc == 0, f'rc={rc}')

    # 11. the {value, unit} metrics shape counts the same as a bare number
    rc, out = run_tool([CLEAN],
                       metrics={'soak_s': {'value': 3600, 'unit': 's'}})
    check('soak_s as {value, unit} passes coverage', rc == 0, f'rc={rc}')
    rc, out = run_tool([CLEAN],
                       metrics={'soak_s': {'value': 600, 'unit': 's'}})
    check('soak_s as {value, unit} still fails a short soak',
          rc == 1 and 'coverage' in out, f'rc={rc}')

    # 12. a panic in the second of two log files still fails
    rc, out = run_tool([CLEAN, "Kernel panic - not syncing\n"])
    check('a panic in the second log file fails too', rc == 1, f'rc={rc}')

    # 13. missing input exits 2
    r = subprocess.run([sys.executable, TOOL, '/nonexistent/ring.txt'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    check('a missing log file exits 2', r.returncode == 2,
          f'rc={r.returncode}')

    # 14. bad metrics JSON exits 2
    rc, out = run_tool([CLEAN], raw_metrics='{not json')
    check('bad metrics JSON exits 2', rc == 2, f'rc={rc}')

    # 15. --json prints a verdict CI can read
    rc, out = run_tool([CLEAN], metrics={'soak_s': 3600},
                       extra_args=['--json'])
    try:
        verdict = json.loads(out)
        ok = (rc == 0 and verdict.get('verdict') == 'PASS'
              and verdict.get('soak_s') == 3600
              and verdict.get('panics') == 0)
    except ValueError:
        ok = False
    check('--json prints a parseable PASS verdict', ok, f'rc={rc}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
