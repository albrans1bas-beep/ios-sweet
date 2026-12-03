#!/usr/bin/env python3
"""Tests for tools/sweet-boot-report.py (W7 boot-time report).

The report is what rootfs.yml prints as the W7 verdict after a smoke run,
and the runner prototype's "Boot report" button shells out to the same
tool, so its milestone detection, timestamps, stall warnings and exit
codes are worth pinning. No guest is needed: every check runs the CLI
against small fake logs in a temp dir.

Checks:
  1-5.   the four timestamp forms parse, and a plain line has none;
  6-8.   an untimestamped ring dump finds every milestone in order,
         with panel / first-frame resolutions captured;
  9.     counts (touches, fb swaps, app execs, panics) are right;
  10.    durations are computed between timestamped milestones;
  11.    a >= 300 s milestone gap is flagged as a possible stall;
  12.    a long quiet gap between non-milestones is flagged once;
  13.    --app changes which exec line is the milestone;
  14-15. --metrics reports bare numbers and the {value, unit} shape;
  16-17. a missing metrics file / non-object metrics JSON exits 2;
  18.    --json output parses and carries milestones + counts;
  19-20. --fail-on-panic exits 1 on a panic, 0 on a clean boot;
  21.    a missing log file exits 2;
  22.    stdin ("-") works;
  23.    milestones from two files are merged, durations never cross files;
  24.    an empty log says no milestones and still exits 0;
  25.    milestone matching is case-insensitive;
  26.    an exec of another app counts but is not the milestone;
  27.    --stall-secs moves the stall threshold;
  28.    a panic adds the "panic line(s) present" warning;
  29.    the first occurrence of a milestone wins;
  30.    a non-numeric metric value is ignored, not a crash.
  31-33. (issue #7) a 200 MB log of repeated IRQ lines finishes in
         seconds with the head+tail window note, milestones from both
         ends found, the panic buried in the dropped middle not
         counted, and bounded peak memory.

Run: python tools/test_sweet_boot_report.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-boot-report.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def write(tmp, name, text):
    path = os.path.join(tmp, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


def run_cli(args, stdin_text=None, timeout=60):
    return subprocess.run([sys.executable, TOOL] + args,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
                          input=stdin_text)


RING = """Darwin Kernel Version 21.0.0: Wed Sep 22 20:56:15 PDT 2021; root:xnu-8019.41.5~1/RELEASE_ARM64_T8030
SWEET VIRTIO: panel 1125x2436
launchd: starting
SpringBoard: starting
SWEET FB: swap 1125x2436
SWEET INPUT: touch down (100, 200)
SWEET INPUT: touch down (300, 400)
exec Preferences
"""

TIMED = """[  10.0] Darwin Kernel Version 21.0.0
[  12.5] SWEET VIRTIO: panel 750x1334
[  15.0] launchd: starting
[ 400.0] SpringBoard: starting
[ 401.0] SWEET FB: swap 750x1334
[ 402.0] SWEET INPUT: touch down (100, 200)
[ 403.0] exec Preferences
"""


def main():
    tmp = tempfile.mkdtemp()

    # 1-5: timestamp parsing, through the --json offsets (unit-level via CLI)
    ring = write(tmp, 'ring.txt', TIMED)
    r = run_cli([ring, '--json'])
    data = json.loads(r.stdout)
    by_name = {m['name']: m for m in data['milestones']}
    check('bracket timestamp "[  10.0]" parses',
          by_name['kernel_start']['offset_s'] == 0.0,
          f"offset={by_name['kernel_start']['offset_s']}")
    check('panel offset is seconds from the first timestamped line',
          by_name['panel']['offset_s'] == 2.5,
          f"offset={by_name['panel']['offset_s']}")
    check('ISO timestamp parses',
          run_cli(['-', '--json'], stdin_text='2026-12-02T10:00:00 Darwin Kernel Version\n'
                   '2026-12-02T10:00:05 SWEET VIRTIO: panel 1125x2436\n').returncode == 0)
    r = run_cli(['-', '--json'], stdin_text='05:12:33.000 Darwin Kernel Version\n'
                 '05:12:38.500 SWEET VIRTIO: panel 1125x2436\n')
    d = json.loads(r.stdout)
    offs = {m['name']: m['offset_s'] for m in d['milestones']}
    check('time-of-day timestamp parses to seconds',
          offs.get('panel') == 5.5, f"offs={offs}")
    r = run_cli(['-', '--json'], stdin_text='123.456 Darwin Kernel Version\n'
                 '128.456 SWEET VIRTIO: panel 1125x2436\n')
    d = json.loads(r.stdout)
    offs = {m['name']: m['offset_s'] for m in d['milestones']}
    check('bare leading float parses as seconds',
          abs(offs.get('panel', -1) - 5.0) < 0.001, f"offs={offs}")
    r = run_cli(['-', '--json'], stdin_text='no timestamp here\nDarwin Kernel Version\n')
    d = json.loads(r.stdout)
    check('a plain line has no timestamp (offset stays null)',
          d['milestones'][0]['offset_s'] is None, str(d['milestones']))

    # 6-8: untimestamped ring — every milestone, in order, with details
    ring = write(tmp, 'ring2.txt', RING)
    r = run_cli([ring, '--json'])
    d = json.loads(r.stdout)
    names = [m['name'] for m in d['milestones']]
    check('untimestamped ring finds every milestone in order',
          names == ['kernel_start', 'panel', 'launchd', 'springboard',
                    'first_frame', 'first_input', 'app_exec'],
          f"names={names}")
    check('panel resolution is captured as the detail',
          [m for m in d['milestones'] if m['name'] == 'panel'][0]['detail'] == '1125x2436',
          str(d['milestones']))
    check('first-frame resolution is captured as the detail',
          [m for m in d['milestones'] if m['name'] == 'first_frame'][0]['detail'] == '1125x2436')

    # 9: counts
    check('counts are right (2 touches, 1 swap, 1 exec, 0 panics)',
          d['counts'] == {'touches': 2, 'fb_swaps': 1, 'app_execs': 1, 'panics': 0},
          str(d['counts']))

    # 10: durations between timestamped milestones
    ring = write(tmp, 'ring3.txt', TIMED)
    r = run_cli([ring, '--json'])
    d = json.loads(r.stdout)
    check('durations are computed between timestamped milestones',
          d['durations_s'].get('kernel_start -> panel') == 2.5,
          str(d['durations_s']))

    # 11: >= 300 s milestone gap flagged
    check('a 385 s gap to SpringBoard is flagged as a possible stall',
          any('385.0s' in w and 'SpringBoard' in w for w in d['warnings']),
          str(d['warnings']))

    # 12: long quiet gap between non-milestones flagged once
    quiet = ("[ 10.0] Darwin Kernel Version 21.0.0\n"
             "[ 12.0] some driver line\n"
             "[ 500.0] another driver line\n"
             "[ 501.0] SWEET VIRTIO: panel 1125x2436\n")
    r = run_cli(['-', '--json'], stdin_text=quiet)
    d = json.loads(r.stdout)
    check('a long quiet gap between non-milestones is flagged once',
          sum(1 for w in d['warnings'] if 'quiet gap' in w) == 1,
          str(d['warnings']))

    # 13: --app changes the milestone
    ring = write(tmp, 'ring4.txt', RING.replace('exec Preferences', 'exec Notes'))
    r = run_cli([ring, '--json'])
    d = json.loads(r.stdout)
    check('exec Notes is not the default Preferences milestone',
          'app_exec' not in [m['name'] for m in d['milestones']])
    r = run_cli([ring, '--json', '--app', 'Notes'])
    d = json.loads(r.stdout)
    check('--app Notes makes exec Notes the milestone',
          'app_exec' in [m['name'] for m in d['milestones']])

    # 14-15: --metrics, bare and {value, unit}
    metrics = write(tmp, 'metrics.json',
                    json.dumps({'boot_to_home': 2280, 'tap_latency_ms': 9700,
                                'app_launch_s': {'value': 18.9, 'unit': 's'}}))
    r = run_cli([ring, '--metrics', metrics, '--json'])
    d = json.loads(r.stdout)
    check('--metrics reports bare numbers and the {value, unit} shape',
          d['metrics'] == {'boot_to_home': 2280, 'tap_latency_ms': 9700,
                           'app_launch_s': 18.9},
          str(d['metrics']))
    r = run_cli([ring, '--metrics', metrics])
    check('text report prints the Metrics: line',
          'Metrics: boot_to_home=2280' in r.stdout, r.stdout.strip()[-120:])

    # 16-17: bad metrics input exits 2
    r = run_cli([ring, '--metrics', os.path.join(tmp, 'nope.json')])
    check('a missing metrics file exits 2', r.returncode == 2, f'rc={r.returncode}')
    bad = write(tmp, 'bad.json', '["not", "an", "object"]')
    r = run_cli([ring, '--metrics', bad])
    check('a non-object metrics JSON exits 2', r.returncode == 2, f'rc={r.returncode}')

    # 18: --json output shape
    r = run_cli([ring, '--json'])
    d = json.loads(r.stdout)
    check('--json carries milestones, durations, counts, warnings, metrics',
          all(k in d for k in ('milestones', 'durations_s', 'counts', 'warnings', 'metrics')),
          str(sorted(d)))

    # 19-20: --fail-on-panic
    panic = write(tmp, 'panic.txt', RING + 'panic(cpu 0 caller 0xffff): Kernel panic\n')
    r = run_cli([panic, '--fail-on-panic'])
    check('--fail-on-panic exits 1 on a panic', r.returncode == 1, f'rc={r.returncode}')
    r = run_cli([ring, '--fail-on-panic'])
    check('--fail-on-panic exits 0 on a clean boot', r.returncode == 0, f'rc={r.returncode}')

    # 21: missing log file exits 2
    r = run_cli([os.path.join(tmp, 'missing.txt')])
    check('a missing log file exits 2', r.returncode == 2, f'rc={r.returncode}')

    # 22: stdin works
    r = run_cli(['-'], stdin_text=RING)
    check('stdin ("-") produces the report',
          r.returncode == 0 and 'Boot report' in r.stdout, f'rc={r.returncode}')

    # 23: two files merge milestones, durations never cross files
    f1 = write(tmp, 'a.txt', '[ 10.0] Darwin Kernel Version 21.0.0\n[ 12.0] launchd: starting\n')
    f2 = write(tmp, 'b.txt', '[ 100.0] SpringBoard: starting\n[ 101.0] SWEET FB: swap 1125x2436\n')
    r = run_cli([f1, f2, '--json'])
    d = json.loads(r.stdout)
    check('milestones from two files merge in encounter order',
          [m['name'] for m in d['milestones']] ==
          ['kernel_start', 'launchd', 'springboard', 'first_frame'],
          str(d['milestones']))
    check('no duration is computed across files',
          'launchd -> springboard' not in d['durations_s'],
          str(d['durations_s']))

    # 24: empty log
    empty = write(tmp, 'empty.txt', '')
    r = run_cli([empty])
    check('an empty log says no milestones and still exits 0',
          r.returncode == 0 and 'no boot milestones found' in r.stdout,
          f'rc={r.returncode}')
    check('report text is pure ASCII (issue #7: em dash rendered as ? on '
          'a Windows console)',
          r.returncode == 0 and all(ord(c) < 128 for c in r.stdout),
          'non-ASCII in: ' + repr(r.stdout[:120]))

    # 25: case-insensitive matching
    r = run_cli(['-'], stdin_text='darwin kernel version 21.0.0\nsweet virtio: panel 1125x2436\n')
    check('milestone matching is case-insensitive',
          r.returncode == 0 and 'kernel start' in r.stdout and 'panel' in r.stdout)

    # 26: exec of another app counts but is not the milestone
    r = run_cli(['-', '--json'], stdin_text='Darwin Kernel Version\n'
                 'exec Notes\nexec Safari\n')
    d = json.loads(r.stdout)
    check('exec of another app counts in app_execs but is not the milestone',
          d['counts']['app_execs'] == 2
          and 'app_exec' not in [m['name'] for m in d['milestones']],
          str(d['counts']))

    # 27: --stall-secs moves the threshold
    r = run_cli(['-', '--json', '--stall-secs', '10'], stdin_text=TIMED)
    d = json.loads(r.stdout)
    check('--stall-secs 10 flags the 385 s gap (and the 2.5 s one is not)',
          any('385.0s' in w for w in d['warnings'])
          and not any('2.5s' in w for w in d['warnings']),
          str(d['warnings']))

    # 28: panic adds the warning
    r = run_cli([panic, '--json'])
    d = json.loads(r.stdout)
    check('a panic adds the "panic line(s) present" warning',
          'panic line(s) present in the log' in d['warnings']
          and d['counts']['panics'] == 1,
          str(d['warnings']))

    # 29: first occurrence wins
    r = run_cli(['-', '--json'], stdin_text='Darwin Kernel Version 21.0.0\n'
                 'SWEET VIRTIO: panel 1125x2436\n'
                 'SWEET VIRTIO: panel 750x1334\n')
    d = json.loads(r.stdout)
    panel = [m for m in d['milestones'] if m['name'] == 'panel'][0]
    check('the first occurrence of a milestone wins',
          panel['detail'] == '1125x2436' and panel['line'] == 2, str(panel))

    # 30: non-numeric metric value ignored, not a crash
    weird = write(tmp, 'weird.json', json.dumps({'boot_to_home': 'soon'}))
    r = run_cli([ring, '--metrics', weird, '--json'])
    d = json.loads(r.stdout)
    check('a non-numeric metric value is ignored, not a crash',
          r.returncode == 0 and d['metrics'] == {}, f'rc={r.returncode}')

    # 31-33: (issue #7) a 200 MB log must not be loaded whole.
    # Head carries the boot milestones, tail carries the app exec, and
    # a panic line is buried in the dropped middle.
    big = os.path.join(tmp, 'big-qemu.log')
    irq_block = ('Taking exception 5 [IRQ] on CPU 0\n'
                 '...from EL1 to EL1\n'
                 '...with ESR 0x15/0x56000080\n')
    chunk = irq_block * 1000          # ~108 KB per write
    target = 200 * 1024 * 1024
    head_text = RING.replace('exec Preferences\n', '')
    tail_text = 'SWEET INPUT: touch down (1, 1)\nexec Preferences\n'
    written = 0
    with open(big, 'w', encoding='utf-8') as f:
        f.write(head_text)
        written += len(head_text.encode())
        half = False
        while written < target:
            f.write(chunk)
            written += len(chunk.encode())
            if not half and written >= target // 2:
                panic_line = 'panic(cpu 0 caller 0xffff): Kernel panic\n'
                f.write(panic_line)
                written += len(panic_line.encode())
                half = True
        f.write(tail_text)
        written += len(tail_text.encode())
    size_mb = os.path.getsize(big) / (1024 * 1024)
    t0 = time.monotonic()
    r = run_cli([big, '--json'], timeout=180)
    elapsed = time.monotonic() - t0
    d = json.loads(r.stdout)
    names = [m['name'] for m in d['milestones']]
    app_exec = [m for m in d['milestones'] if m['name'] == 'app_exec']
    win = d.get('windows', [{}])[0]
    check('a 200 MB log finishes in seconds with both ends found',
          r.returncode == 0 and elapsed < 60
          and 'kernel_start' in names and app_exec
          and app_exec[0]['line'] > d['windows'][0]['total_lines'] - 20000,
          f'{size_mb:.0f} MB, {elapsed:.1f}s, rc={r.returncode}, '
          f'lines={win.get("total_lines")}')
    r_text = run_cli([big], timeout=180)
    check('the report says it read head+tail, with the line count',
          'reading the first 20,000 and last 20,000 lines' in r_text.stdout
          and 'lines' in r_text.stdout
          and 'counts cover that window only' in r_text.stdout,
          r_text.stdout.splitlines()[1] if len(r_text.stdout.splitlines()) > 1 else '')
    check('a panic buried in the dropped middle is not counted',
          d['counts']['panics'] == 0,
          f"panics={d['counts']['panics']} (the line is at ~100 MB, "
          f"outside the window - documented, not hidden)")
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        peak_mb = peak / 1024.0 if sys.platform != 'darwin' else peak / (1024 * 1024)
        mem_ok, mem_detail = peak_mb < 256, f'peak child RSS {peak_mb:.0f} MB'
    except (ImportError, ValueError, OSError):
        mem_ok, mem_detail = True, 'peak RSS not measurable on this platform'
    check('peak memory stays bounded on the 200 MB log (< 256 MB)',
          mem_ok, mem_detail)

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
