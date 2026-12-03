#!/usr/bin/env python3
"""Hygiene checks for the suite harness itself (issue #15).

Two rules, both about the same failure mode: a Windows-specific encoding detail
deciding whether a suite passes.

  1. Every subprocess call that produces text passes encoding= explicitly. Without
     it Python decodes with the machine ANSI code page (cp1252 here), so non-ASCII
     child output becomes mojibake and bytes cp1252 does not define raise
     UnicodeDecodeError - the six reports in #15/#17/#23/#24/#26/#29.
  2. Every test suite makes its own stdout tolerant, because once the decode is
     fixed a detail string can legitimately contain U+FFFD and printing it through
     a cp1252 console raises UnicodeEncodeError instead.

Checked by parsing, not by running: "unknown" must not quietly read as "fine".

Run: python tools/test_sweet_suite_hygiene.py
Exit status is 0 when every check passes.
"""
import ast
import pathlib
import sys

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = pathlib.Path(__file__).resolve().parent
CALLS = ('run', 'check_output', 'check_call', 'Popen', 'call')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def text_calls_without_encoding(path):
    """Line numbers of subprocess calls that decode text without naming a codec."""
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except SyntaxError as e:
        return [f'<unparseable: {e.lineno}>']
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, 'attr', getattr(node.func, 'id', ''))
        if name not in CALLS:
            continue
        kw = {k.arg for k in node.keywords if k.arg}
        if ('text' in kw or 'universal_newlines' in kw) and 'encoding' not in kw:
            bad.append(node.lineno)
    return bad


def has_stdout_guard(path):
    src = path.read_text(encoding='utf-8')
    return 'sys.stdout.reconfigure(errors=' in src


def main():
    srcs = sorted(HERE.glob('*.py'))

    offenders = {}
    for p in srcs:
        lines = text_calls_without_encoding(p)
        if lines:
            offenders[p.name] = lines
    check('no subprocess text call relies on the locale codec',
          not offenders,
          f'{len(offenders)} files: ' + ', '.join(f'{k}:{v[:3]}' for k, v in list(offenders.items())[:4])
          if offenders else 'all explicit')

    suites = sorted(HERE.glob('test_*.py'))
    unguarded = [p.name for p in suites if not has_stdout_guard(p)]
    check('every suite makes its stdout tolerant of non-ASCII',
          not unguarded, ', '.join(unguarded[:5]) if unguarded else f'{len(suites)} suites')

    # The rule has to be able to fail: prove the detector sees a violation.
    probe = HERE.parent / 'suite-hygiene-probe.py'
    try:
        probe.write_text('import subprocess\n'
                         'subprocess.run(["x"], text=True)\n', encoding='utf-8')
        found = text_calls_without_encoding(probe)
        check('the detector flags a violating call', found == [2], f'found={found}')
    finally:
        if probe.exists():
            probe.unlink()

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
