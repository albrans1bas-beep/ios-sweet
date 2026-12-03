#!/usr/bin/env python3
"""Tests for tools/check-windows-baseline.py (W9, PLAN-V2 section 13).

The Windows gate is the only thing standing between the
host-tools-windows.yml job and a red-forever board: it fails the job
on NEW failures only, and on baseline entries that got fixed (so the
baseline can only shrink). Until now it had no suite at all - it only
ever ran in that one workflow step. These checks pin the rules that
matter:

  * fail_lines pulls the name out of a 'FAIL - <name>' line and
    ignores PASS lines, other output, blank lines and leading
    whitespace;
  * 'FAIL -' with no trailing space is not a failure line;
  * a clean run with an empty baseline passes and says the baseline
    is accurate;
  * a FAIL line that is in the baseline passes and is marked known;
  * a FAIL line that is not in the baseline fails with a ::error::
    block naming it;
  * a baseline entry that no longer fails also fails, telling the
    owner to remove it;
  * new and fixed together fail with both error blocks;
  * baseline comments (#) and blank lines are ignored;
  * the header counts line reports failures now / known;
  * CRLF suite output still parses (the Windows runner writes it);
  * a missing suite-out or baseline file exits nonzero;
  * --help exits 0;
  * a UTF-16 suite log in --logs-dir mode still reports a new FAIL
    when the suite's exit code is already baselined (issue #10);
  * a UTF-16 suite log with only known failures still passes;
  * a UTF-8 log with a BOM still reports a first-line FAIL, in both
    --suite-out and --logs-dir mode, and a known first-line FAIL
    still matches the baseline once the BOM is stripped;
  * a UTF-16BE suite log is read the same way.

Run: python tools/test_sweet_check_windows_baseline.py
Exit status is 0 when every check passes. No guest, no QEMU, no
socket - temp files only, so it runs on Windows too.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'check-windows-baseline.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_tool():
    spec = importlib.util.spec_from_file_location(
        'check_windows_baseline', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_gate(suite_text=None, baseline_text=None, suite_path=None,
             baseline_path=None, extra_args=None):
    """Run the gate on temp files; return (rc, stdout+stderr)."""
    tmp = tempfile.mkdtemp()
    if suite_path is None:
        suite_path = os.path.join(tmp, 'suite.txt')
        with open(suite_path, 'w', encoding='utf-8', newline='') as f:
            f.write(suite_text if suite_text is not None else '')
    if baseline_path is None:
        baseline_path = os.path.join(tmp, 'baseline.txt')
        with open(baseline_path, 'w', encoding='utf-8') as f:
            f.write(baseline_text if baseline_text is not None else '')
    args = [sys.executable, TOOL,
            '--suite-out', suite_path, '--baseline', baseline_path]
    if extra_args:
        args += extra_args
    r = subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout + r.stderr


def run_gate_logs(logs, baseline_text):
    """Run the gate in --logs-dir mode.

    logs: {name: (text, encoding, rc or None)} - one .txt per suite,
    plus a .txt.rc file when rc is not None. Returns (rc, output).
    """
    tmp = tempfile.mkdtemp()
    logs_dir = os.path.join(tmp, 'logs')
    os.mkdir(logs_dir)
    for name, (text, encoding, rc) in logs.items():
        path = os.path.join(logs_dir, name + '.txt')
        with open(path, 'w', encoding=encoding, newline='') as f:
            f.write(text)
        if rc is not None:
            with open(path + '.rc', 'w', encoding='utf-8') as f:
                f.write(str(rc) + '\n')
    baseline_path = os.path.join(tmp, 'baseline.txt')
    with open(baseline_path, 'w', encoding='utf-8') as f:
        f.write(baseline_text)
    r = subprocess.run([sys.executable, TOOL, '--logs-dir', logs_dir,
                        '--baseline', baseline_path],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout + r.stderr


def write_suite(path, text, encoding):
    with open(path, 'w', encoding=encoding, newline='') as f:
        f.write(text)


def main():
    mod = load_tool()

    # 1. fail_lines pulls the name out of a FAIL line
    out = mod.fail_lines('PASS - tap reaches guest\n'
                         'FAIL - tap reaches guest\n'
                         'some other output\n')
    check('fail_lines extracts the name after FAIL - ',
          out == ['tap reaches guest'], f'got {out!r}')

    # 2. PASS lines and other output are ignored
    out = mod.fail_lines('PASS - a\nPASS - b\nnot a result\n')
    check('fail_lines ignores PASS lines and other output',
          out == [], f'got {out!r}')

    # 3. blank lines and leading whitespace are ignored
    out = mod.fail_lines('\n   FAIL - indented failure\n\n')
    check('fail_lines ignores blanks and leading whitespace',
          out == ['indented failure'], f'got {out!r}')

    # 4. 'FAIL -' with no trailing space is not a failure line
    out = mod.fail_lines('FAIL -\nFAIL -   \nFAIL - x\n')
    check("'FAIL -' with no name is not a failure line",
          out == ['x'], f'got {out!r}')

    # 5. duplicate FAIL lines are both kept
    out = mod.fail_lines('FAIL - same check\nFAIL - same check\n')
    check('fail_lines keeps duplicate FAIL lines',
          out == ['same check', 'same check'], f'got {out!r}')

    # 6. 'FAIL - ' inside a longer line is not a failure line
    out = mod.fail_lines('xFAIL - not a failure\n')
    check("'xFAIL - ...' is not a failure line",
          out == [], f'got {out!r}')

    # 7. a clean run with an empty baseline passes
    rc, out = run_gate(suite_text='PASS - a\nPASS - b\n',
                       baseline_text='')
    check('a clean run with an empty baseline passes',
          rc == 0 and 'no new failures; baseline is accurate' in out,
          f'rc={rc}')

    # 8. a FAIL line that is in the baseline passes, marked known
    rc, out = run_gate(suite_text='FAIL - tap reaches guest\n',
                       baseline_text='tap reaches guest\n')
    check('a known failure passes and is marked known',
          rc == 0 and '[known] tap reaches guest' in out
          and 'NEW' not in out, f'rc={rc}')

    # 9. a FAIL line that is not in the baseline fails with ::error::
    rc, out = run_gate(suite_text='FAIL - brand new breakage\n',
                       baseline_text='')
    check('a new failure fails with a ::error:: block',
          rc == 1 and '::error::1 check(s) failed' in out
          and '- brand new breakage' in out, f'rc={rc}')

    # 10. a baseline entry that no longer fails also fails
    rc, out = run_gate(suite_text='PASS - a\n',
                       baseline_text='fixed long ago\n')
    check('a fixed baseline entry fails and names the removal',
          rc == 1 and 'baseline entr(ies) now pass' in out
          and '- fixed long ago' in out, f'rc={rc}')

    # 11. new and fixed together fail with both error blocks
    rc, out = run_gate(suite_text='FAIL - brand new breakage\n',
                       baseline_text='fixed long ago\n')
    check('new + fixed together fail with both error blocks',
          rc == 1 and '::error::1 check(s) failed' in out
          and 'baseline entr(ies) now pass' in out, f'rc={rc}')

    # 12. baseline comments and blank lines are ignored
    rc, out = run_gate(suite_text='FAIL - tap reaches guest\n',
                       baseline_text='# a comment\n\n'
                       'tap reaches guest\n# another\n')
    check('baseline comments and blank lines are ignored',
          rc == 0 and 'failures now: 1   known (baseline): 1' in out,
          f'rc={rc}')

    # 13. the header counts line reports failures now / known
    rc, out = run_gate(suite_text='FAIL - one\nFAIL - two\nPASS - ok\n',
                       baseline_text='one\n')
    check('header counts failures now and known',
          'failures now: 2   known (baseline): 1' in out, f'rc={rc}')

    # 14. CRLF suite output still parses
    rc, out = run_gate(suite_text='PASS - a\r\nFAIL - crlf failure\r\n',
                       baseline_text='crlf failure\r\n')
    check('CRLF suite output still parses',
          rc == 0 and '[known] crlf failure' in out, f'rc={rc}')

    # 15. a missing suite-out file exits nonzero
    rc, out = run_gate(suite_text=None,
                       baseline_text='',
                       suite_path=os.path.join(tempfile.mkdtemp(),
                                               'no-such-suite.txt'))
    check('a missing suite-out file exits nonzero', rc != 0, f'rc={rc}')

    # 16. a missing baseline file exits nonzero
    rc, out = run_gate(suite_text='PASS - a\n',
                       baseline_text=None,
                       baseline_path=os.path.join(tempfile.mkdtemp(),
                                                  'no-such-baseline.txt'))
    check('a missing baseline file exits nonzero', rc != 0, f'rc={rc}')

    # 17. --help exits 0
    r = subprocess.run([sys.executable, TOOL, '--help'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    check('--help exits 0',
          r.returncode == 0 and '--suite-out' in r.stdout,
          f'rc={r.returncode}')

    # 18. UTF-16 log, known exit code: a NEW fail is still reported (#10)
    rc, out = run_gate_logs(
        {'demo': ('FAIL - new regression\n', 'utf-16', 1)},
        'demo::EXIT1\n')
    check('UTF-16 log with baselined exit still reports a new FAIL',
          rc == 1 and 'demo::new regression' in out
          and '::error::1 check(s) failed' in out, f'rc={rc}')

    # 19. UTF-16 log with only known failures still passes (#10)
    rc, out = run_gate_logs(
        {'demo': ('FAIL - old breakage\n', 'utf-16', 1)},
        'demo::old breakage\ndemo::EXIT1\n')
    check('UTF-16 log with only known failures still passes',
          rc == 0 and 'no new failures; baseline is accurate' in out,
          f'rc={rc}')

    # 20. UTF-8 with BOM, first-line FAIL via --suite-out (#10)
    tmp = tempfile.mkdtemp()
    bom_path = os.path.join(tmp, 'suite.txt')
    write_suite(bom_path, 'FAIL - new regression\n', 'utf-8-sig')
    rc, out = run_gate(suite_text=None, baseline_text='',
                       suite_path=bom_path)
    check('UTF-8+BOM suite-out still reports a first-line FAIL',
          rc == 1 and 'new regression' in out, f'rc={rc}')

    # 21. UTF-8 with BOM, first-line FAIL that IS known still passes
    write_suite(bom_path, 'FAIL - known failure\n', 'utf-8-sig')
    rc, out = run_gate(suite_text=None,
                       baseline_text='known failure\n',
                       suite_path=bom_path)
    check('UTF-8+BOM first-line known FAIL passes',
          rc == 0 and '[known] known failure' in out, f'rc={rc}')

    # 22. UTF-8 with BOM log in --logs-dir mode, first-line FAIL (#10)
    rc, out = run_gate_logs(
        {'demo': ('FAIL - new regression\n', 'utf-8-sig', 1)},
        'demo::EXIT1\n')
    check('UTF-8+BOM log in --logs-dir mode reports a first-line FAIL',
          rc == 1 and 'demo::new regression' in out, f'rc={rc}')

    # 23. UTF-16BE log with a BOM is read the same way
    tmp = tempfile.mkdtemp()
    logs_dir = os.path.join(tmp, 'logs')
    os.mkdir(logs_dir)
    be_path = os.path.join(logs_dir, 'demo.txt')
    with open(be_path, 'wb') as f:
        f.write(b'\xfe\xff' + 'FAIL - new regression\n'.encode('utf-16-be'))
    with open(be_path + '.rc', 'w', encoding='utf-8') as f:
        f.write('1\n')
    baseline_path = os.path.join(tmp, 'baseline.txt')
    with open(baseline_path, 'w', encoding='utf-8') as f:
        f.write('demo::EXIT1\n')
    r = subprocess.run([sys.executable, TOOL, '--logs-dir', logs_dir,
                        '--baseline', baseline_path],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    check('UTF-16BE log with BOM reports a new FAIL',
          r.returncode == 1 and 'demo::new regression' in r.stdout + r.stderr,
          f'rc={r.returncode}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
