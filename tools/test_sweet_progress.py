#!/usr/bin/env python3
"""Tests for tools/progress.py (W9).

The progress tool is the ground truth for "how far are we": CI fails when
docs/PROGRESS.md is stale, so a silent miscount here corrupts every
percentage we report. Until now it had no suite at all. These checks pin
the behaviour that matters:

  * counting: [x] done, [~] started, [ ] and [!] total-only;
  * proven: the **proven:** marker, the evidence rule (a run id, a
    commit or a measurement), and --check failing a proven item whose
    evidence names none of those;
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
    line = (f'{"PASS" if ok else "FAIL"} - {name}'
            + (f'  [{detail}]' if detail else ''))
    # A detail can hold the U+FFFD the decoder emits for invalid UTF-8,
    # and on Windows this suite's own stdout is cp1252, which cannot
    # encode it (issue #15). Escape non-ASCII so every verdict prints.
    print(line.encode('ascii', 'backslashreplace').decode('ascii'))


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
        '**Overall:** 25% (1 of 4 tasks done, 1 in progress, 1 proven)',
        '',
        '## Alpha',
        '',
        '- [x] done one **proven:** run 1234567 green',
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
        '| Section | Done | Started | Proven | Total | % |',
        '| --- | --- | --- | --- | --- | --- |',
        '| Alpha | 1 | 1 | 1 | 4 | 25% |',
        '| **TOTAL** | 1 | 1 | 1 | 4 | **25%** |',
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
                          encoding='utf-8', errors='replace', capture_output=True, text=True, cwd=cwd)


def main():
    mod = load_progress()

    # --- parse(): counting ---
    secs = mod.parse(['## Alpha', '- [x] a', '- [~] b', '- [ ] c', '- [!] d'])
    check('parse counts [x] as done, [~] as started, [ ] and [!] as total-only',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 1, 'proven': 0,
                    'total': 4}],
          str(secs))
    secs = mod.parse(['## A', '- [x] a', '## B', '- [~] b', '- [ ] c'])
    check('parse counts sections separately',
          secs == [{'name': 'A', 'done': 1, 'started': 0, 'proven': 0,
                    'total': 1},
                  {'name': 'B', 'done': 0, 'started': 1, 'proven': 0,
                    'total': 2}],
          str(secs))
    secs = mod.parse(['## A', '- [x] a', '## Empty', '', '## B', '- [ ] b'])
    check('a section with no items is dropped from the table',
          [s['name'] for s in secs] == ['A', 'B'], str(secs))
    secs = mod.parse(['## A', '- [x] a', '### A-sub', '- [x] b'])
    check('a ### heading starts a section too',
          [s['name'] for s in secs] == ['A', 'A-sub'], str(secs))
    secs = mod.parse(['# Title', '- [x] a', '## A', '- [x] b'])
    check('items before any ## heading are ignored',
          secs == [{'name': 'A', 'done': 1, 'started': 0, 'proven': 0,
                    'total': 1}],
          str(secs))
    secs = mod.parse(['## A', '  - [x] indented', '\t- [~] tabbed'])
    check('indented list items still count',
          secs == [{'name': 'A', 'done': 1, 'started': 1, 'proven': 0,
                    'total': 2}],
          str(secs))
    secs = mod.parse(['## A', 'prose mentioning [x] done', '- [x] real'])
    check('prose that merely mentions [x] does not count',
          secs == [{'name': 'A', 'done': 1, 'started': 0, 'proven': 0,
                    'total': 1}],
          str(secs))
    secs = mod.parse(['## A', '- [x]no space after the bracket', '- [x] real'])
    check('"- [x]" with no trailing space does not count',
          secs == [{'name': 'A', 'done': 1, 'started': 0, 'proven': 0,
                    'total': 1}],
          str(secs))

    # --- parse(): skipped headings end the previous section ---
    lines = ['## Alpha', '- [x] a', '- [ ] b',
             '## Recent updates', '- [x] changelog row', '- [x] another',
             '## Beta', '- [~] c']
    secs = mod.parse(lines)
    check('items under "Recent updates" do not leak into the section above',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 0, 'proven': 0,
                    'total': 2},
                  {'name': 'Beta', 'done': 0, 'started': 1, 'proven': 0,
                    'total': 1}],
          str(secs))
    secs = mod.parse(['## Alpha', '- [x] a', '## Summary',
                      '- [x] a row inside the summary', '## Beta', '- [ ] b'])
    check('items under "Summary" do not leak either',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 0, 'proven': 0,
                    'total': 1},
                  {'name': 'Beta', 'done': 0, 'started': 0, 'proven': 0,
                    'total': 1}],
          str(secs))
    secs = mod.parse(['## Alpha', '- [x] a', '## How to read this',
                      '- [x] a how-to row', '## Beta', '- [ ] b'])
    check('items under a "How ..." heading do not leak either',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 0, 'proven': 0,
                    'total': 1},
                  {'name': 'Beta', 'done': 0, 'started': 0, 'proven': 0,
                    'total': 1}],
          str(secs))
    secs = mod.parse(['## recent results', '- [x] a', '## Alpha', '- [x] b'])
    check('the skip match is case-insensitive and "Recent results" starts clean',
          secs == [{'name': 'Alpha', 'done': 1, 'started': 0, 'proven': 0,
                    'total': 1}],
          str(secs))

    # --- parse(): the proven marker ---
    secs = mod.parse(['## A', '- [x] a **proven:** run 1234567 green',
                      '- [~] b', '- [x] c **proven:** boot 2280 s'])
    check('parse counts **proven:** items per section',
          secs == [{'name': 'A', 'done': 2, 'started': 1, 'proven': 2,
                    'total': 3}],
          str(secs))
    secs = mod.parse(['## A', '- [x] a **proven to compile** in CI',
                      '- [x] b **proven:** e495993b'])
    check('"**proven to compile**" (no colon) does not count as the marker',
          secs == [{'name': 'A', 'done': 2, 'started': 0, 'proven': 1,
                    'total': 2}],
          str(secs))
    secs = mod.parse(['## A', '- [ ] a **proven:** run 1234567 green'])
    check('a planned item can still be marked proven (the flag is '
          'independent of the effort state)',
          secs == [{'name': 'A', 'done': 0, 'started': 0, 'proven': 1,
                    'total': 1}],
          str(secs))

    # --- evidence_ok(): what counts as evidence ---
    check('evidence_ok accepts a CI run id',
          mod.evidence_ok('qemu-build run 46776668895 SUCCESS'))
    check('evidence_ok accepts a commit hash',
          mod.evidence_ok('wired in e495993b'))
    check('evidence_ok accepts a measurement in seconds',
          mod.evidence_ok('resume first frame ~25 s after process start'))
    check('evidence_ok accepts a percentage in parentheses',
          mod.evidence_ok('panel 28.8% -> 100.0%'))
    check('evidence_ok accepts a WxH dimension',
          mod.evidence_ok('1125x2436 panel drawn, live8'))
    check('evidence_ok accepts a counted thing',
          mod.evidence_ok('126 touches reached the guest'))
    check('evidence_ok rejects a bare session name',
          not mod.evidence_ok('live7 only'))
    check('evidence_ok rejects a bare date',
          not mod.evidence_ok('2026-12-02'))
    check('evidence_ok rejects empty evidence',
          not mod.evidence_ok(''))
    check('evidence_ok rejects prose with no number at all',
          not mod.evidence_ok('exec Preferences, live7'))

    # --- check_proven(): the --check rule ---
    check('check_proven passes a proven item with a run id',
          mod.check_proven(['## A',
                            '- [x] a **proven:** run 1234567 green']) == [])
    check('check_proven passes an unmarked item without evidence',
          mod.check_proven(['## A', '- [x] a']) == [])
    errs = mod.check_proven(['## A', '- [x] a **proven:**'])
    check('check_proven fails a marker with nothing after it',
          len(errs) == 1 and 'no evidence' in errs[0], str(errs))
    errs = mod.check_proven(['## A',
                             '- [x] a **proven:** live7 only'])
    check('check_proven fails evidence naming no run, commit or measurement',
          len(errs) == 1 and 'no run id' in errs[0], str(errs))
    errs = mod.check_proven(['## A', '- [x] a **proven:** live7 only',
                             '## Recent updates',
                             '- [x] changelog **proven:** nothing'])
    check('check_proven ignores markers under a skipped heading',
          len(errs) == 1 and 'live7' in errs[0], str(errs))

    # --- pct() and table() ---
    check('pct(0, 0) is 0, not a crash', mod.pct(0, 0) == 0)
    check('pct rounds to the nearest whole percent',
          mod.pct(1, 2) == 50 and mod.pct(1, 3) == 33 and mod.pct(2, 3) == 67,
          f"1/2={mod.pct(1, 2)} 1/3={mod.pct(1, 3)} 2/3={mod.pct(2, 3)}")
    rows, td, ts, tp, tt = mod.table(
        [{'name': 'A', 'done': 1, 'started': 1, 'proven': 1, 'total': 4},
         {'name': 'B', 'done': 2, 'started': 0, 'proven': 0, 'total': 2}])
    check('table rows carry per-section counts and the TOTAL row sums them',
          rows[-1] == '| **TOTAL** | 3 | 1 | 1 | 6 | **50%** |'
          and '| A | 1 | 1 | 1 | 4 | 25% |' in rows
          and '| B | 2 | 0 | 0 | 2 | 100% |' in rows
          and tp == 1,
          str(rows))
    rows, td, ts, tp, tt = mod.table([])
    check('an empty table is just the header and a zero TOTAL',
          (td, ts, tp, tt) == (0, 0, 0, 0)
          and rows[-1] == '| **TOTAL** | 0 | 0 | 0 | 0 | **0%** |',
          str(rows))

    # --- CLI against a fake PROGRESS.md ---
    with tempfile.TemporaryDirectory() as tmp:
        write_fake(tmp, fake_doc())
        r = run_cli(['--print'], tmp)
        check('--print exits 0 and prints the TOTAL row',
              r.returncode == 0
              and '| **TOTAL** | 1 | 1 | 1 | 4 | **25%** |' in r.stdout,
              f'rc={r.returncode}')
        r = run_cli(['--check'], tmp)
        check('--check passes on a consistent file',
              r.returncode == 0 and 'consistent' in r.stdout,
              f'rc={r.returncode} out={r.stdout.strip()}')
        r = run_cli([], tmp)
        check('no mode prints the same table as --print',
              r.returncode == 0
              and '| **TOTAL** | 1 | 1 | 1 | 4 | **25%** |' in r.stdout,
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
              and '| Alpha | 2 | 1 | 1 | 4 | 50% |' in after
              and '| **TOTAL** | 2 | 1 | 1 | 4 | **50%** |' in after,
              f'rc={r.returncode}')
        check('--update rewrites the Overall line to the new numbers',
              '**Overall:** 50% (2 of 4 tasks done, 1 in progress, 1 proven)'
              in after)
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
        doc = fake_doc().replace('run 1234567 green', 'live7 only')
        write_fake(tmp, doc)
        r = run_cli(['--check'], tmp)
        check('--check fails a proven item whose evidence names no run, '
              'commit or measurement',
              r.returncode != 0 and 'proven evidence' in r.stdout,
              f'rc={r.returncode} out={r.stdout.strip()}')
    with tempfile.TemporaryDirectory() as tmp:
        doc = fake_doc().replace(' **proven:** run 1234567 green', '')
        write_fake(tmp, doc)
        r = run_cli(['--check'], tmp)
        check('--check on the marker-removed doc fails STALE (the table '
              'still says 1 proven), not on proven evidence',
              r.returncode != 0 and 'STALE' in r.stdout
              and 'proven evidence' not in r.stdout,
              f'rc={r.returncode} out={r.stdout.strip()}')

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
