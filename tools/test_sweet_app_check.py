#!/usr/bin/env python3
"""Tests for tools/sweet-app-check.py (W9 app-exec gate).

The gate is what rootfs.yml's m0-gate job leans on to say the unlock ->
tap -> exec chain really happened, instead of eyeballing the smoke logs,
so its three checks, its --app selection and its exit codes are worth
pinning. No guest is needed: every check runs the CLI against small fake
logs in a temp dir.

Checks:
  1-2.   happy path: text verdict + counts, and --json carries the same
         verdict with 1-based first-hit line numbers;
  3.     no input line fails, and the failure names the --input both fix;
  4.     no exec line fails and names the app;
  5.     no fb swap is a warning, not a failure (exit 0);
  6.     --app Safari is not satisfied by an exec Preferences line;
  7.     the exec match is a whole word: exec PreferencesFoo does not count;
  8.     matching is case-insensitive for touches and exec;
  9.     touches in one file and the exec in another merge;
  10.    stdin ("-") works;
  11.    a missing log file exits 2;
  12.    --metrics reports app_launch_s in JSON and in text;
  13.    --metrics with bad JSON exits 2;
  14.    --metrics with a missing file exits 2;
  15.    --metrics without app_launch_s still exits 0 with no such key;
  16.    --metrics with non-dict JSON still exits 0 with no such key;
  17.    an empty log fails (no touches, no exec);
  18.    counts and first-hit lines are the first occurrence, not the last;
  19.    the real touch line shape ("touch down at 749,1333") matches;
  20.    an --app with regex metacharacters is matched literally;
  21.    text output on FAIL prints the failure lines;
  22.    --json on FAIL still prints JSON and exits 1.

Run: python tools/test_sweet_app_check.py
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-app-check.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    line = (f'{"PASS" if ok else "FAIL"} - {name}'
            + (f'  [{detail}]' if detail else ''))
    # A detail can hold the U+FFFD the decoder emits for invalid UTF-8,
    # and on Windows this suite's own stdout is cp1252, which cannot
    # encode it (issue #15). Escape non-ASCII so every verdict prints.
    print(line.encode('ascii', 'backslashreplace').decode('ascii'))


def write(tmp, name, text):
    path = os.path.join(tmp, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


def run_cli(args, stdin_text=None):
    return subprocess.run([sys.executable, TOOL] + args,
                          encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60,
                          input=stdin_text)


RING = """Darwin Kernel Version 21.0.0: Wed Sep 22 20:56:15 PDT 2021; root:xnu-8019.41.5~1/RELEASE_ARM64_T8030
SWEET FB: swap 1125x2436
SWEET INPUT: touch down at 749,1333
SWEET INPUT: touch down at 562,2380
exec Preferences
SWEET FB: swap 1125x2436
"""

NO_INPUT = """Darwin Kernel Version 21.0.0
SWEET FB: swap 1125x2436
exec Preferences
"""

NO_EXEC = """SWEET FB: swap 1125x2436
SWEET INPUT: touch down at 749,1333
SpringBoard: starting
"""

NO_FB = """SWEET INPUT: touch down at 749,1333
exec Preferences
"""


def main():
    with tempfile.TemporaryDirectory() as tmp:
        ring = write(tmp, 'ring.txt', RING)
        no_input = write(tmp, 'no-input.txt', NO_INPUT)
        no_exec = write(tmp, 'no-exec.txt', NO_EXEC)
        no_fb = write(tmp, 'no-fb.txt', NO_FB)
        empty = write(tmp, 'empty.txt', '')
        metrics = write(tmp, 'metrics.json',
                        json.dumps({'boot_to_home': 2280,
                                    'app_launch_s': 18.9}))
        metrics_no_launch = write(tmp, 'metrics-no-launch.json',
                                  json.dumps({'boot_to_home': 2280}))
        metrics_list = write(tmp, 'metrics-list.json',
                             json.dumps([1, 2, 3]))
        metrics_bad = write(tmp, 'metrics-bad.json', '{not json')

        # 1: happy path, text verdict
        r = run_cli([ring])
        check('happy path exits 0 with the text verdict and counts',
              r.returncode == 0
              and r.stdout.startswith('app-exec check: PASS (2 touches, '
                                      '1 exec Preferences, 2 fb swaps)'),
              f'rc={r.returncode} out={r.stdout!r}')

        # 2: happy path, --json
        r = run_cli([ring, '--json'])
        d = json.loads(r.stdout)
        check('happy path --json carries verdict, counts and first lines',
              r.returncode == 0 and d['verdict'] == 'PASS'
              and d['touches'] == 2 and d['app_exec'] == 1
              and d['fb_swaps'] == 2
              and d['first_touch_line'] == 3
              and d['first_exec_line'] == 5
              and d['first_fb_line'] == 2
              and d['app'] == 'Preferences'
              and d['lines_scanned'] == 6
              and d['failures'] == [] and d['warnings'] == [],
              str(d))

        # 3: no input
        r = run_cli([no_input])
        check('no input line fails and names the --input both fix',
              r.returncode == 1 and 'FAIL' in r.stdout
              and '--input both' in r.stdout,
              f'rc={r.returncode} out={r.stdout!r}')

        # 4: no exec
        r = run_cli([no_exec])
        check('no exec line fails and names the app',
              r.returncode == 1
              and "no 'exec Preferences' line" in r.stdout,
              f'rc={r.returncode} out={r.stdout!r}')

        # 5: no fb swap is a warning, not a failure
        r = run_cli([no_fb, '--json'])
        d = json.loads(r.stdout)
        check('no fb swap still exits 0 with a warning, not a failure',
              r.returncode == 0 and d['verdict'] == 'PASS'
              and len(d['warnings']) == 1 and d['failures'] == [],
              f'rc={r.returncode} {d["warnings"]}')

        # 6: --app Safari is not satisfied by exec Preferences
        r = run_cli([ring, '--app', 'Safari', '--json'])
        d = json.loads(r.stdout)
        check('--app Safari fails on an exec Preferences log',
              r.returncode == 1 and d['verdict'] == 'FAIL'
              and d['app_exec'] == 0,
              f'rc={r.returncode} {d["failures"]}')
        safari = write(tmp, 'safari.txt',
                       'SWEET INPUT: touch down at 749,1333\n'
                       'exec Safari\n')
        r = run_cli([safari, '--app', 'Safari'])
        check('--app Safari passes on an exec Safari log',
              r.returncode == 0
              and '1 exec Safari' in r.stdout,
              f'rc={r.returncode} out={r.stdout!r}')

        # 7: whole-word exec match
        foo = write(tmp, 'foo.txt',
                    'SWEET INPUT: touch down at 749,1333\n'
                    'exec PreferencesFoo\n')
        r = run_cli([foo, '--json'])
        d = json.loads(r.stdout)
        check('exec PreferencesFoo does not count for Preferences',
              r.returncode == 1 and d['app_exec'] == 0,
              f'rc={r.returncode} {d["failures"]}')

        # 8: case-insensitive matching
        mixed = write(tmp, 'mixed.txt',
                      'sweet input: TOUCH DOWN at 749,1333\n'
                      'EXEC preferences\n')
        r = run_cli([mixed, '--json'])
        d = json.loads(r.stdout)
        check('matching is case-insensitive for touches and exec',
              r.returncode == 0 and d['touches'] == 1
              and d['app_exec'] == 1,
              str(d))

        # 9: two files merge (touches in one, exec in the other)
        part1 = write(tmp, 'part1.txt',
                      'SWEET INPUT: touch down at 749,1333\n')
        part2 = write(tmp, 'part2.txt', 'exec Preferences\n')
        r = run_cli([part1, part2, '--json'])
        d = json.loads(r.stdout)
        check('touches in one file and the exec in another merge',
              r.returncode == 0 and d['touches'] == 1
              and d['app_exec'] == 1
              and d['first_exec_line'] == 2
              and d['lines_scanned'] == 2,
              str(d))

        # 10: stdin
        r = run_cli(['-', '--json'], stdin_text=RING)
        d = json.loads(r.stdout)
        check('stdin ("-") works',
              r.returncode == 0 and d['verdict'] == 'PASS'
              and d['touches'] == 2,
              f'rc={r.returncode}')

        # 11: missing log file exits 2
        r = run_cli([os.path.join(tmp, 'nope.txt')])
        check('a missing log file exits 2',
              r.returncode == 2 and 'cannot read logs' in r.stderr,
              f'rc={r.returncode} err={r.stderr!r}')

        # 12: --metrics reports app_launch_s
        r = run_cli([ring, '--metrics', metrics, '--json'])
        d = json.loads(r.stdout)
        check('--metrics reports app_launch_s in JSON',
              r.returncode == 0 and d.get('app_launch_s') == 18.9,
              str(d))
        r = run_cli([ring, '--metrics', metrics])
        check('--metrics reports app_launch_s in text',
              r.returncode == 0 and 'app_launch_s: 18.9' in r.stdout,
              f'rc={r.returncode} out={r.stdout!r}')

        # 13: --metrics with bad JSON exits 2
        r = run_cli([ring, '--metrics', metrics_bad])
        check('--metrics with bad JSON exits 2',
              r.returncode == 2 and 'bad metrics file' in r.stderr,
              f'rc={r.returncode} err={r.stderr!r}')

        # 14: --metrics with a missing file exits 2
        r = run_cli([ring, '--metrics', os.path.join(tmp, 'nope.json')])
        check('--metrics with a missing file exits 2',
              r.returncode == 2 and 'bad metrics file' in r.stderr,
              f'rc={r.returncode} err={r.stderr!r}')

        # 15: --metrics without app_launch_s still exits 0, no such key
        r = run_cli([ring, '--metrics', metrics_no_launch, '--json'])
        d = json.loads(r.stdout)
        check('--metrics without app_launch_s exits 0 with no such key',
              r.returncode == 0 and 'app_launch_s' not in d,
              f'rc={r.returncode}')

        # 16: --metrics with non-dict JSON still exits 0, no such key
        r = run_cli([ring, '--metrics', metrics_list, '--json'])
        d = json.loads(r.stdout)
        check('--metrics with non-dict JSON exits 0 with no such key',
              r.returncode == 0 and 'app_launch_s' not in d,
              f'rc={r.returncode}')

        # 17: empty log fails
        r = run_cli([empty, '--json'])
        d = json.loads(r.stdout)
        check('an empty log fails (no touches, no exec)',
              r.returncode == 1 and d['verdict'] == 'FAIL'
              and d['touches'] == 0 and d['app_exec'] == 0
              and len(d['failures']) == 2,
              f'rc={r.returncode} {d["failures"]}')

        # 18: first-hit lines are the first occurrence
        r = run_cli([ring, '--json'])
        d = json.loads(r.stdout)
        check('first-hit lines are the first occurrence, not the last',
              d['first_touch_line'] == 3
              and d['first_fb_line'] == 2,
              str(d))

        # 19: the real touch line shape matches
        real = write(tmp, 'real.txt',
                     'SWEET INPUT: touch down at 749,1333   input reached the guest\n'
                     'exec Preferences\n')
        r = run_cli([real, '--json'])
        d = json.loads(r.stdout)
        check('the real touch line shape matches',
              r.returncode == 0 and d['touches'] == 1,
              str(d))

        # 20: --app with regex metacharacters is matched literally
        meta = write(tmp, 'meta.txt',
                     'SWEET INPUT: touch down at 749,1333\n'
                     'exec MyXApp\n')
        r = run_cli([meta, '--app', 'My.App', '--json'])
        d = json.loads(r.stdout)
        check('an --app with regex metacharacters is matched literally',
              r.returncode == 1 and d['app_exec'] == 0,
              f'rc={r.returncode} {d["failures"]}')
        meta2 = write(tmp, 'meta2.txt',
                      'SWEET INPUT: touch down at 749,1333\n'
                      'exec My.App\n')
        r = run_cli([meta2, '--app', 'My.App'])
        check('the literal --app still matches its own exec line',
              r.returncode == 0 and '1 exec My.App' in r.stdout,
              f'rc={r.returncode} out={r.stdout!r}')

        # 21: text output on FAIL prints the failure lines
        r = run_cli([no_input])
        check('text output on FAIL prints the failure lines',
              '  FAIL: no input reached the guest' in r.stdout
              and '  FAIL: ' in r.stdout,
              f'out={r.stdout!r}')

        # 22: --json on FAIL still prints JSON and exits 1
        r = run_cli([no_exec, '--json'])
        d = json.loads(r.stdout)
        check('--json on FAIL still prints JSON and exits 1',
              r.returncode == 1 and d['verdict'] == 'FAIL'
              and d['failures'] != [],
              f'rc={r.returncode} {d["failures"]}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
