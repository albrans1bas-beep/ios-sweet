#!/usr/bin/env python3
"""Fail a test run only on NEW failures, and on baseline entries that got fixed.

The Windows suite has a few checks that are POSIX-only by construction (a fake
`qemu-img` written as a shebang script, QMP over a unix socket). Keeping the
job red forever teaches everyone to ignore it; keeping it quiet hides real
breakage. So the known failures live in `tools/windows-suites-baseline.txt` and
this gate fails when:

  * a FAIL line is not in the baseline (new breakage), or
  * a baseline entry no longer appears (it was fixed - delete it from the
    baseline so the check cannot regress unnoticed).

Usage:
  python tools/check-windows-baseline.py --suite-out suite.txt \
      --baseline tools/windows-suites-baseline.txt
"""
import argparse
import os
import sys


def read_text(path):
    """Read a suite log whatever PowerShell wrote it as.

    `*>` under Windows PowerShell 5.1 produces UTF-16LE with a BOM; the sweep
    writes utf8 now, but a stale log or a different shell should not read as
    "no FAIL lines" - which would look like a passing suite.
    """
    with open(path, 'rb') as f:
        raw = f.read()
    le = bytes([255, 254])
    be = bytes([254, 255])
    if raw[:2] in (le, be):
        return raw.decode('utf-16', 'replace')
    # utf-8-sig strips a UTF-8 BOM if one is there and reads plain UTF-8
    # identically otherwise; a BOM left in place would hide a FAIL on the
    # first line, since fail_lines matches 'FAIL - ' at the line start.
    return raw.decode('utf-8-sig', 'replace')


def fail_lines(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('FAIL - '):
            name = line[len('FAIL - '):]
            # Drop the bracketed detail: it quotes the run (paths, temp dirs),
            # so a baseline that kept it would never match twice.
            cut = name.find('  [')
            out.append(name[:cut] if cut > 0 else name)
    return out


def sweep_failures(logs_dir):
    """Every failing check across a directory of per-suite logs.

    Entries are keyed "suite::check", so the baseline says which check in which
    suite is known-bad.  A suite that dies without printing a verdict has no
    FAIL lines, so its non-zero exit is recorded as "suite::EXIT<n>" - otherwise
    a crashing suite would look like a passing one.
    """
    import glob
    out = []
    for path in sorted(glob.glob(os.path.join(logs_dir, '*.txt'))):
        suite = os.path.basename(path)[:-4]
        text = read_text(path)
        for name in fail_lines(text):
            out.append(f'{suite}::{name}')
        rc_file = path + '.rc'
        if os.path.isfile(rc_file):
            with open(rc_file, encoding='utf-8') as fh:
                rc = fh.read().strip()
            if rc not in ('0', ''):
                out.append(f'{suite}::EXIT{rc}')
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--suite-out')
    ap.add_argument('--logs-dir')
    ap.add_argument('--baseline', required=True)
    a = ap.parse_args()

    if a.logs_dir:
        current = sweep_failures(a.logs_dir)
    else:
        current = fail_lines(read_text(a.suite_out))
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
