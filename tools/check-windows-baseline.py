#!/usr/bin/env python3
"""Fail a test run only on NEW failures, and on baseline entries that got fixed.

The Windows suite has a few checks that are POSIX-only by construction (a fake
`qemu-img` written as a shebang script, QMP over a unix socket). Keeping the
job red forever teaches everyone to ignore it; keeping it quiet hides real
breakage. So the known failures live in `tools/windows-suite-baseline.txt` and
this gate fails when:

  * a FAIL line is not in the baseline (new breakage), or
  * a baseline entry no longer appears (it was fixed - delete it from the
    baseline so the check cannot regress unnoticed).

Usage:
  python tools/check-windows-baseline.py --suite-out suite.txt \
      --baseline tools/windows-suite-baseline.txt
"""
import argparse
import sys


def fail_lines(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('FAIL - '):
            out.append(line[len('FAIL - '):])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--suite-out', required=True)
    ap.add_argument('--baseline', required=True)
    a = ap.parse_args()

    with open(a.suite_out, encoding='utf-8', errors='replace') as fh:
        current = fail_lines(fh.read())
    with open(a.baseline, encoding='utf-8') as fh:
        known = [ln.strip() for ln in fh
                 if ln.strip() and not ln.startswith('#')]

    new = [c for c in current if c not in known]
    fixed = [k for k in known if k not in current]

    print(f'failures now: {len(current)}   known (baseline): {len(known)}')
    for c in current:
        mark = 'NEW ' if c in new else 'known'
        print(f'  [{mark}] {c}')
    rc = 0
    if new:
        print(f'\n::error::{len(new)} check(s) failed that are not in the baseline:')
        for c in new:
            print(f'  - {c}')
        rc = 1
    if fixed:
        print(f'\n::error::{len(fixed)} baseline entr(ies) now pass - remove them '
              f'from {a.baseline} so they cannot regress silently:')
        for c in fixed:
            print(f'  - {c}')
        rc = 1
    if rc == 0:
        print('\nno new failures; baseline is accurate')
    return rc


if __name__ == '__main__':
    sys.exit(main())
