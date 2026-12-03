#!/usr/bin/env python3
"""Tests for tools/sweet-sandbox-review.py (W3, PLAN-V2 section 6).

The sandbox denial review is the step the W3 "remove the 19-min
stall" work leans on: it turns a captured ring dump or serial log
into a ranked summary of who is being denied what, instead of
eyeballing thousands of lines. Until now it had no suite at all -
it only ever ran on the author's host against a fake ring log.
These checks pin the rules that matter:

  * a denial line parses into process / pid / operation / target,
    and a timestamp-prefixed line parses the same way;
  * malformed Sandbox lines (no pid, no operation) are ignored, and
    a denial with no target still counts;
  * the summary ranks by count (loudest denier first) across
    process, operation, process+operation and target;
  * --process / --operation filter, --top limits the rows, --json
    prints a summary a CI step can read;
  * default mode exits 0 even with denials, --fail-on-deny exits 1
    only when a denial is found, a missing file exits 2;
  * stdin via `-`, several files merged, and the probe-operations
    note appears only when every denial is a probe.

Run: python tools/test_sweet_sandbox_review.py
Exit status is 0 when every check passes. No guest, no QEMU, no
socket - log files and stdin only, so it runs on Windows too.
"""
import json
import os
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-sandbox-review.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def run_tool(log_texts=None, extra_args=None, stdin_text=None):
    """Run the tool on temp log files; return (rc, stdout+stderr)."""
    tmp = tempfile.mkdtemp()
    paths = []
    for i, text in enumerate(log_texts or []):
        path = os.path.join(tmp, f'log{i}.txt')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        paths.append(path)
    args = [sys.executable, TOOL] + paths
    if extra_args:
        args += extra_args
    r = subprocess.run(args, input=stdin_text, capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout + r.stderr


def section(out, heading, next_heading):
    """The text between two section headings, or '' when absent."""
    start = out.find(heading)
    if start < 0:
        return ''
    end = out.find(next_heading, start + len(heading))
    return out[start:end if end >= 0 else len(out)]


DENIAL_SB = ("Sandbox: SpringBoard(123) deny(1) file-read-data "
             "/private/var/mobile/Library/Preferences/com.apple.springboard.plist\n")
DENIAL_BB = ("Sandbox: backboardd(456) deny(1) mach-lookup "
             "com.apple.backboard.services\n")
DENIAL_SB2 = ("Sandbox: SpringBoard(123) deny(1) file-read-data "
             "/private/var/mobile/Library/Caches/com.apple.SpringBoard\n")
NOISE = ("kernel: AppleUSBEthernet: up\n"
         "launchd: com.apple.SpringBoard: Service started\n"
         "backboardd: first frame drawn\n")


def main():
    # 1. a clean log passes and says no denials were found
    rc, out = run_tool([NOISE])
    check('a clean log passes with no denials',
          rc == 0 and '0 denial(s)' in out
          and 'no sandbox denials found' in out, f'rc={rc}')

    # 2. one denial is counted in the header line
    rc, out = run_tool([NOISE + DENIAL_SB])
    check('one denial is counted in the header',
          rc == 0 and '1 denial(s)' in out, f'rc={rc}')

    # 3. the by-process section ranks the loudest denier first
    rc, out = run_tool([DENIAL_SB + DENIAL_SB2 + DENIAL_BB])
    by_process = section(out, 'by process:', 'by operation:')
    check('by process ranks SpringBoard (2) above backboardd (1)',
          by_process.index('SpringBoard') < by_process.index('backboardd'),
          f'rc={rc}')

    # 4. the by-operation section counts each operation
    by_operation = section(out, 'by operation:', 'by process + operation:')
    check('by operation counts file-read-data 2, mach-lookup 1',
          '2' in by_operation.split('file-read-data')[0][-8:]
          and '1' in by_operation.split('mach-lookup')[0][-8:], f'rc={rc}')

    # 5. --process keeps only that process's denials
    rc, out = run_tool([DENIAL_SB + DENIAL_SB2 + DENIAL_BB],
                       extra_args=['--process', 'backboardd'])
    check('--process keeps only backboardd',
          rc == 0 and '1 denial(s)' in out
          and 'SpringBoard' not in section(out, 'by process:', 'by operation:'),
          f'rc={rc}')

    # 6. --operation keeps only that operation's denials
    # (the probe note at the end names file-read-data, so check the
    # by-operation section, not the whole output)
    rc, out = run_tool([DENIAL_SB + DENIAL_SB2 + DENIAL_BB],
                       extra_args=['--operation', 'mach-lookup'])
    by_operation = section(out, 'by operation:', 'by process + operation:')
    check('--operation keeps only mach-lookup',
          rc == 0 and '1 denial(s)' in out
          and 'file-read-data' not in by_operation
          and 'mach-lookup' in by_operation, f'rc={rc}')

    # 7. --json prints a parseable summary with the right counts
    rc, out = run_tool([DENIAL_SB + DENIAL_SB2 + DENIAL_BB],
                       extra_args=['--json'])
    try:
        summary = json.loads(out)
        ok = (rc == 0 and summary.get('total') == 3
              and summary.get('by_process') == {'SpringBoard': 2,
                                                'backboardd': 1}
              and summary.get('by_operation') == {'file-read-data': 2,
                                                  'mach-lookup': 1}
              and summary.get('by_process_operation') == {
                  'SpringBoard file-read-data': 2,
                  'backboardd mach-lookup': 1}
              and summary.get('by_target', {}).get(
                  'SpringBoard file-read-data '
                  '/private/var/mobile/Library/Preferences/'
                  'com.apple.springboard.plist') == 1)
    except ValueError:
        ok = False
    check('--json summary has the right totals and breakdowns', ok, f'rc={rc}')

    # 8. --json --top 1 limits the by-target rows to one
    rc, out = run_tool([DENIAL_SB + DENIAL_SB2 + DENIAL_BB],
                       extra_args=['--json', '--top', '1'])
    try:
        summary = json.loads(out)
        ok = rc == 0 and len(summary.get('by_target', {})) == 1
    except ValueError:
        ok = False
    check('--json --top 1 limits by_target to one row', ok, f'rc={rc}')

    # 9. --fail-on-deny exits 1 when a denial is found
    rc, out = run_tool([DENIAL_SB], extra_args=['--fail-on-deny'])
    check('--fail-on-deny exits 1 with a denial', rc == 1, f'rc={rc}')

    # 10. --fail-on-deny exits 0 on a clean log
    rc, out = run_tool([NOISE], extra_args=['--fail-on-deny'])
    check('--fail-on-deny exits 0 on a clean log', rc == 0, f'rc={rc}')

    # 11. default mode exits 0 even when denials are found
    rc, out = run_tool([DENIAL_SB + DENIAL_BB])
    check('default mode exits 0 with denials present',
          rc == 0 and '2 denial(s)' in out, f'rc={rc}')

    # 12. a missing log file exits 2
    r = subprocess.run([sys.executable, TOOL, '/nonexistent/ring.txt'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    check('a missing log file exits 2', r.returncode == 2,
          f'rc={r.returncode}')

    # 13. `-` reads the denials from stdin
    rc, out = run_tool([], extra_args=['-'], stdin_text=NOISE + DENIAL_SB)
    check('`-` reads denials from stdin',
          rc == 0 and '1 denial(s)' in out, f'rc={rc}')

    # 14. two log files merge into one summary
    rc, out = run_tool([DENIAL_SB, DENIAL_BB + DENIAL_SB2])
    check('two log files merge (3 denials total)',
          rc == 0 and '3 denial(s)' in out, f'rc={rc}')

    # 15. a timestamp-prefixed denial line still parses
    rc, out = run_tool(["[ 123.456] " + DENIAL_SB])
    check('a timestamp-prefixed denial line parses',
          rc == 0 and '1 denial(s)' in out, f'rc={rc}')

    # 16. malformed Sandbox lines are ignored
    rc, out = run_tool(["Sandbox: SpringBoard deny(1) file-read-data /x\n"
                        "Sandbox: deny(1) file-read-data /x\n"
                        "Sandbox: SpringBoard(123) deny(1)\n"])
    check('malformed Sandbox lines are ignored',
          rc == 0 and '0 denial(s)' in out, f'rc={rc}')

    # 17. a denial with no target still counts
    rc, out = run_tool(["Sandbox: kernel(0) deny(1) file-write-data\n"])
    check('a denial with no target still counts',
          rc == 0 and '1 denial(s)' in out, f'rc={rc}')

    # 18. the probe note appears when every denial is a probe op
    rc, out = run_tool([DENIAL_SB + DENIAL_BB])
    check('probe note appears when all denials are probes',
          'every denial is a probe operation' in out, f'rc={rc}')

    # 19. the probe note stays away when a non-probe denial is present
    rc, out = run_tool([DENIAL_SB
                        + "Sandbox: kernel(0) deny(1) file-write-data /x\n"])
    check('probe note absent with a non-probe denial',
          'every denial is a probe operation' not in out, f'rc={rc}')

    # 20. an empty file is a clean log
    rc, out = run_tool([''])
    check('an empty file reports no denials',
          rc == 0 and '0 denial(s)' in out, f'rc={rc}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
