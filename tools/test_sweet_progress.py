#!/usr/bin/env python3
"""Tests for tools/progress.py (W9).

The progress tool is the ground truth for "how far are we": CI fails when
docs/PROGRESS.md is stale, so a silent miscount here corrupts every
percentage we report. Until now it had no suite at all. These checks pin
the behaviour that matters:

  * counting: [x] done, [~] started, [ ] and [!] total-only;
  * skipped headings (Recent / Summary / How ...) end the previous
    section instead of letting their list items leak into it;
  * rounding and the TOTAL row;
  * the CLI: --print, --check on a consistent and a stale file,
    --update rewriting the summary block and the Overall line and then
    passing --check, and the failure modes (no markers, no file,
    unknown mode).

Run: python tools/test_sweet_progress.py
Exit status is 0 when every check passes.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRESS = os.path.join(HERE, 'progress.py')
REPO = os.path.dirname(HERE)

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_progress():
    spec = importlib.util.spec_from_file_location('sweet_progress', PROGRESS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fake_doc(planned='- [ ] planned one'):
    """A small PROGRESS.md whose summary block matches its checkboxes."""
    return '\n'.join([
        '# Test progress',
        '',
        '**Overall:** 25% (1 of 4 tasks done, 1 in progress)',
        '',
        '## Alpha',
        '',
        '- [x] done one',
        '- [~] started one',
        planned,
        '- [!] blocked one',
        '',
        '## Recent updates',
        '',
        '- [x] a changelog row, not a task',
        '',
        '## Summary',
        '',
        '<!-- progress:summary -->',
        '| Section | Done | Started | Total | % |',
        '| --- | --- | --- | --- | --- |',
        '| Alpha | 1 | 1 | 4 | 25% |',
        '| **TOTAL** | 1 | 1 | 4 | **25%** |',
        '<!-- progress:end -->',
        '',
    ])


def write_fake(root, text):
    docs = os.path.join(root, 'docs')
    os.makedirs(docs, exist_ok=True)
    path = os.path.join(docs, 'PROGRESS.md')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    return path


def run_cli(args, cwd):
    return subprocess.run([sys.executable, PROGRESS] + args,
                          capture_output=True, text=True, cwd=cwd)


def main():
    mod = load_progress()

    # --- parse(): counting ---
    secs = mod.parse(['## Alpha', '- [x] a', '- [~] b', '- [ ] c', '- [!] d'])
    check('parse counts [x] as done, [~] as started, [ ] and [!] as total-only',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 1, 'total': 4}],
          str(secs))
    secs = mod.parse(['## A', '- [x] a', '## B', '- [~] b', '- [ ] c'])
    check('parse counts sections separately',
          secs == [{'name': 'A', 'done': 1, 'started': 0, 'total': 1},
                  {'name': 'B', 'done': 0, 'started': 1, 'total': 2}],
          str(secs))
    secs = mod.parse(['## A', '- [x] a', '## Empty', '', '## B', '- [ ] b'])
    check('a section with no items is dropped from the table',
          [s['name'] for s in secs] == ['A', 'B'], str(secs))
    secs = mod.parse(['## A', '- [x] a', '### A-sub', '- [x] b'])
    check('a ### heading starts a section too',
          [s['name'] for s in secs] == ['A', 'A-sub'], str(secs))
    secs = mod.parse(['# Title', '- [x] a', '## A', '- [x] b'])
    check('items before any ## heading are ignored',
          secs == [{'name': 'A', 'done': 1, 'started': 0, 'total': 1}],
          str(secs))
    secs = mod.parse(['## A', '  - [x] indented', '\t- [~] tabbed'])
    check('indented list items still count',
          secs == [{'name': 'A', 'done': 1, 'started': 1, 'total': 2}],
          str(secs))
    secs = mod.parse(['## A', 'prose mentioning [x] done', '- [x] real'])
    check('prose that merely mentions [x] does not count',
          secs == [{'name': 'A', 'done': 1, 'started': 0, 'total': 1}],
          str(secs))
    secs = mod.parse(['## A', '- [x]no space after the bracket', '- [x] real'])
    check('"- [x]" with no trailing space does not count',
          secs == [{'name': 'A', 'done': 1, 'started': 0, 'total': 1}],
          str(secs))

    # --- parse(): skipped headings end the previous section ---
    lines = ['## Alpha', '- [x] a', '- [ ] b',
             '## Recent updates', '- [x] changelog row', '- [x] another',
             '## Beta', '- [~] c']
    secs = mod.parse(lines)
    check('items under "Recent updates" do not leak into the section above',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 0, 'total': 2},
                  {'name': 'Beta', 'done': 0, 'started': 1, 'total': 1}],
          str(secs))
    secs = mod.parse(['## Alpha', '- [x] a', '## Summary',
                      '- [x] a row inside the summary', '## Beta', '- [ ] b'])
    check('items under "Summary" do not leak either',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 0, 'total': 1},
                  {'name': 'Beta', 'done': 0, 'started': 0, 'total': 1}],
          str(secs))
    secs = mod.parse(['## Alpha', '- [x] a', '## How to read this',
                      '- [x] a how-to row', '## Beta', '- [ ] b'])
    check('items under a "How ..." heading do not leak either',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 0, 'total': 1},
                  {'name': 'Beta', 'done': 0, 'started': 0, 'total': 1}],
          str(secs))
    secs = mod.parse(['## recent results', '- [x] a', '## Alpha', '- [x] b'])
    check('the skip match is case-insensitive and "Recent results" starts clean',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 0, 'total': 1}],
          str(secs))

    # --- pct() and table() ---
    check('pct(0, 0) is 0, not a crash', mod.pct(0, 0) == 0)
    check('pct rounds to the nearest whole percent',
          mod.pct(1, 2) == 50 and mod.pct(1, 3) == 33 and mod.pct(2, 3) == 67,
          f"1/2={mod.pct(1, 2)} 1/3={mod.pct(1, 3)} 2/3={mod.pct(2, 3)}")
    rows, td, ts, tt = mod.table(
        [{'name': 'A', 'done': 1, 'started': 1, 'total': 4},
         {'name': 'B', 'done': 2, 'started': 0, 'total': 2}])
    check('table rows carry per-section counts and the TOTAL row sums them',
          rows[-1] == '| **TOTAL** | 3 | 1 | 6 | **50%** |'
          and '| A | 1 | 1 | 4 | 25% |' in rows
          and '| B | 2 | 0 | 2 | 100% |' in rows,
          str(rows))
    rows, td, ts, tt = mod.table([])
    check('an empty table is just the header and a zero TOTAL',
          (td, ts, tt) == (0, 0, 0)
          and rows[-1] == '| **TOTAL** | 0 | 0 | 0 | **0%** |',
          str(rows))

    # --- CLI against a fake PROGRESS.md ---
    with tempfile.TemporaryDirectory() as tmp:
        write_fake(tmp, fake_doc())
        r = run_cli(['--print'], tmp)
        check('--print exits 0 and prints the TOTAL row',
              r.returncode == 0
              and '| **TOTAL** | 1 | 1 | 4 | **25%** |' in r.stdout,
              f'rc={r.returncode}')
        r = run_cli(['--check'], tmp)
        check('--check passes on a consistent file',
              r.returncode == 0 and 'consistent' in r.stdout,
              f'rc={r.returncode} out={r.stdout.strip()}')
        r = run_cli([], tmp)
        check('no mode prints the same table as --print',
              r.returncode == 0
              and '| **TOTAL** | 1 | 1 | 4 | **25%** |' in r.stdout,
              f'rc={r.returncode}')

    with tempfile.TemporaryDirectory() as tmp:
        path = write_fake(tmp, fake_doc(planned='- [x] planned one, now done'))
        r = run_cli(['--check'], tmp)
        check('--check fails on a stale file and says STALE',
              r.returncode != 0 and 'STALE' in r.stdout,
              f'rc={r.returncode} out={r.stdout.strip()}')
        before = open(path, encoding='utf-8').read()
        r = run_cli(['--update'], tmp)
        after = open(path, encoding='utf-8').read()
        check('--update rewrites the summary rows to the new counts',
              r.returncode == 0
              and '| Alpha | 2 | 1 | 4 | 50% |' in after
              and '| **TOTAL** | 2 | 1 | 4 | **50%** |' in after,
              f'rc={r.returncode}')
        check('--update rewrites the Overall line to the new numbers',
              '**Overall:** 50% (2 of 4 tasks done, 1 in progress)' in after)
        outside_before = before.split('<!-- progress:summary -->')[0]
        outside_after = after.split('<!-- progress:summary -->')[0]
        # The Overall line sits above the markers and is rewritten on
        # purpose; everything else outside the markers must not move.
        strip_overall = lambda t: '\n'.join(
            ln for ln in t.split('\n') if not ln.startswith('**Overall:**'))
        check('--update leaves everything outside the markers untouched '
              '(except the Overall line it rewrites)',
              strip_overall(outside_before) == strip_overall(outside_after))
        r = run_cli(['--check'], tmp)
        check('--check passes after --update',
              r.returncode == 0, f'rc={r.returncode}')
        second = open(path, encoding='utf-8').read()
        r = run_cli(['--update'], tmp)
        check('--update is idempotent',
              r.returncode == 0
              and open(path, encoding='utf-8').read() == second)

    with tempfile.TemporaryDirectory() as tmp:
        write_fake(tmp, fake_doc().replace('<!-- progress:summary -->\n', '')
                   .replace('<!-- progress:end -->\n', ''))
        r = run_cli(['--check'], tmp)
        check('a file with no progress markers fails --check',
              r.returncode != 0 and 'markers missing' in (r.stdout + r.stderr),
              f'rc={r.returncode}')
    with tempfile.TemporaryDirectory() as tmp:
        r = run_cli(['--check'], tmp)
        check('a missing PROGRESS.md fails --check',
              r.returncode != 0, f'rc={r.returncode}')
    with tempfile.TemporaryDirectory() as tmp:
        write_fake(tmp, fake_doc())
        r = run_cli(['--bogus'], tmp)
        check('an unknown mode fails',
              r.returncode != 0 and 'unknown mode' in (r.stdout + r.stderr),
              f'rc={r.returncode}')

    # --- the real file we ship must be consistent ---
    r = run_cli(['--check'], REPO)
    check('the real docs/PROGRESS.md passes --check (ground truth stays true)',
          r.returncode == 0, f'rc={r.returncode} out={r.stdout.strip()}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
