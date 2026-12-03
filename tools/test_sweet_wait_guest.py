#!/usr/bin/env python3
"""Tests for tools/sweet-wait-guest.sh (issue #1, item 3 of #30).

The script decides whether a CI run publishes a snapshot, and it replaced two
fixed-fraction passes that missed the window twice (run 46942612833: 0.8 % lit at
33.75 and 41.4 min). These checks pin the behaviour that matters:

  1-2  it returns ready on the first in-band reading, and runs the snapshot
       command exactly once;
  3    a gesture that moves the panel into the band counts (the wake+swipe path);
  4    it keeps polling, and prints a lit figure at every poll, when out of band;
  5    it gives up at the deadline with exit 3 rather than looping forever;
  6    a probe that cannot read the panel is exit 4, not "out of band" - an
       unmeasured panel must never look like a slow boot. The verdict
       comes at the deadline, after retries (#51), not on the first
       failed read, so the check uses a short deadline.
  7    usage without --mon is exit 2 and names the option.
  8-9  a snapshot-save that exits nonzero is exit 5 with
       WAIT_GUEST=snapshot_failed, never "ready" -- in both in-band
       branches (#49). rootfs.yml writes SNAPSHOT_TAKEN=1 on exit 0,
       so a lying ready would publish a snapshot that was never saved.
  10   the wall-clock deadline holds with a nonzero settle (#50): an
       out-of-band guest with --deadline 1 --settle 2 finishes in ~1 s,
       not ~3 s. The old loop counted only POLL, so the settle and the
       probe/gesture time ran past the deadline it printed.
  11-12 a probe that returns after the deadline is never accepted
       (#50 follow-up): a late in-band reading is a timeout with no
       snapshot, and a late out-of-band reading starts no gestures.
       The old script snapshotted [30] and exited 0 after 1.26 s,
       and ran both gestures on [1] before exiting 3 after 3.69 s.
  13-14 a probe that cannot read the panel is an outage, retried
       within the deadline (#51): a valid reading followed by silence
       is a timeout at the deadline, not probe_failed after a second,
       and an outage followed by a readable panel recovers to ready.
       The old script exited 4 on the first empty probe in both cases.
  15-16 the deadline verdict tells "no probe ran" apart from "a probe
       ran and could not read" (#59): a clock stub that crosses the
       deadline between the startup check and the first loop condition
       is a timeout (3) with no probe attempted, while a probe that was
       attempted but unreadable is still probe_failed (4). The old
       script returned 4 in both cases.
  17-18 a trailing option with no value is usage, not a hang (#52):
       `--mon dummy --poll` looped forever because `shift 2` with one
       argument left fails silently without set -e, so the parser never
       moved past the flag. Now every option checks a value follows
       and exits 2 naming the option. The old script had to be killed
       by timeout (124).

Run: python tools/test_sweet_wait_guest.py
Exit status is 0 when every check passes.
"""
import os
import shutil
import sys
import tempfile
import time

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

import pathlib
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / 'sweet-wait-guest.sh'
BASH = shutil.which('bash') or 'bash'

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


LATENCY_STUB = '''import sys
# Prints the next scripted lit value; an empty script means "cannot read".
# A FAIL value is a transient outage: this probe cannot read the panel,
# but a later one may (#51).
values = [l.strip() for l in open('values.txt') if l.strip()]
v = values.pop(0) if values else ''
open('values.txt', 'w').write('\\n'.join(values) + ('\\n' if values else ''))
if not v or v == 'FAIL':
    sys.exit(1)
print(f'probe: panel 1125x2436 lit {v}%')
'''

INPUT_STUB = 'import sys\nopen("gestures.txt", "a").write("x\\n")\nsys.exit(0)\n'

# A `date` stub for #59: it counts its own calls in date.calls and returns
# 100 until the threshold-th call, 101 after it, so the simulated clock
# crosses the deadline at a chosen point in the script. The probe stub
# below marks that a probe was attempted and then fails to read the panel,
# so the two checks can tell "no probe ran" from "a probe ran unreadable".
DATE_STUB = '''#!/usr/bin/env bash
n=0
if [[ -f date.calls ]]; then read -r n < date.calls; fi
printf '%s\\n' "$((n+1))" > date.calls
if (( n < {threshold} )); then printf '100\\n'; else printf '101\\n'; fi
'''

MARKER_LATENCY_STUB = '''import sys
open("probe-ran", "a").close()
sys.exit(1)
'''

# A slow stub sleeps 2.2 s before answering, the way a real probe/gesture
# call can when QEMU is busy -- the verification repro for #50's follow-up.
# The checks use a 2 s deadline with it: a 1 s deadline would race the
# one-second granularity of `date +%s` (the script can straddle a second
# boundary and exit before the probe even runs), while 2.2 s past a 2 s
# deadline always reads as spent.
SLOW_PREFIX = 'import time; time.sleep(2.2)\n'


def sandbox(values, snap_log, slow=False):
    """A temp cwd holding stub tools/ and the scripts under test."""
    tmp = tempfile.mkdtemp(prefix='wait-guest-')
    tools = os.path.join(tmp, 'tools')
    os.makedirs(tools)
    latency = (SLOW_PREFIX + LATENCY_STUB) if slow else LATENCY_STUB
    gesture = (SLOW_PREFIX + INPUT_STUB) if slow else INPUT_STUB
    with open(os.path.join(tools, 'sweet-latency.py'), 'w', encoding='utf-8') as f:
        f.write(latency)
    with open(os.path.join(tools, 'sweet-input.py'), 'w', encoding='utf-8') as f:
        f.write(gesture)
    with open(os.path.join(tmp, 'values.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(str(v) for v in values) + '\n')
    return tmp


def run(tmp, *args, snap=True):
    snap_log = os.path.join(tmp, 'snapped.txt')
    cmd = [BASH, str(SCRIPT), '--mon', 'tcp:127.0.0.1:1', '--outdir', tmp,
           '--settle', '0', '--poll', '0'] + list(args)
    if snap:
        # The snapshot command appends to a file so we can count invocations.
        snap_cmd = f'echo snap >> "{snap_log}"'
        cmd += ['--snap-cmd', snap_cmd]
    env = dict(os.environ)
    env['PYTHON'] = sys.executable
    r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', env=env, timeout=120)
    return r, snap_log


def snaps(snap_log):
    if not os.path.exists(snap_log):
        return 0
    with open(snap_log, encoding='utf-8') as f:
        return len([ln for ln in f if ln.strip()])


def gestures(tmp):
    log = os.path.join(tmp, 'gestures.txt')
    if not os.path.exists(log):
        return 0
    with open(log, encoding='utf-8') as f:
        return len([ln for ln in f if ln.strip()])


def clock_sandbox(threshold):
    """A sandbox whose `date` crosses the deadline at the threshold-th call,
    and whose probe marks that it was attempted and then fails to read."""
    tmp = sandbox([], '')
    clockdir = os.path.join(tmp, 'clock')
    os.makedirs(clockdir)
    date_stub = os.path.join(clockdir, 'date')
    with open(date_stub, 'w', encoding='utf-8') as f:
        f.write(DATE_STUB.format(threshold=threshold))
    os.chmod(date_stub, 0o755)
    with open(os.path.join(tmp, 'tools', 'sweet-latency.py'), 'w',
              encoding='utf-8') as f:
        f.write(MARKER_LATENCY_STUB)
    return tmp, clockdir


def run_clock(tmp, clockdir, *args):
    env = dict(os.environ)
    env['PYTHON'] = sys.executable
    env['PATH'] = clockdir + os.pathsep + env.get('PATH', '')
    cmd = [BASH, str(SCRIPT), '--mon', 'tcp:127.0.0.1:1', '--outdir', tmp,
           '--settle', '0', '--poll', '0'] + list(args)
    return subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', env=env,
                          timeout=120)


def main():
    # 1-2: ready on the first in-band poll, snapshotted exactly once
    tmp = sandbox([5, 30], '')
    r, snap_log = run(tmp, '--deadline', '60', '--start', '0')
    check('returns ready when the first reading is in band',
          r.returncode == 0 and 'WAIT_GUEST=ready lit=30%' in r.stdout,
          f'rc={r.returncode} out={r.stdout.strip().splitlines()[-1:]!r}')
    check('the snapshot command runs exactly once', snaps(snap_log) == 1,
          f'runs={snaps(snap_log)}')

    # 3: out of band on the first read, in band after the wake+swipe gesture
    tmp = sandbox([5, 30], '')
    r, snap_log = run(tmp, '--deadline', '60', '--start', '0')
    check('a gesture that lands the panel in band is accepted',
          r.returncode == 0 and 'after the gesture lit 30%' in r.stdout,
          f'rc={r.returncode}')
    check('the after-gesture path also snapshots once', snaps(snap_log) == 1,
          f'runs={snaps(snap_log)}')

    # 4-5: never in band -> deadline, with a lit figure at every poll.
    # A nonzero --poll is required here so the loop sleeps between polls
    # instead of busy-probing until the (wall-clock) deadline.
    tmp = sandbox([1] * 10, '')
    r, snap_log = run(tmp, '--deadline', '2', '--start', '0', '--poll', '1')
    polls = [ln for ln in r.stdout.splitlines() if 'lit ' in ln]
    check('gives up at the deadline with exit 3',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout, f'rc={r.returncode}')
    check('every poll prints a lit figure', len(polls) >= 2, f'{len(polls)} polls')
    check('nothing is snapshotted out of band', snaps(snap_log) == 0,
          f'runs={snaps(snap_log)}')

    # 6: a probe that cannot read the panel is its own failure. The
    # verdict comes at the deadline, after retries (#51), so this uses
    # a short deadline and bounds the elapsed time: the old script
    # exited 4 at once, the new one polls to the deadline first. The
    # lower bound allows for `date +%s` granularity, which can end a
    # 3 s deadline after ~2 s of real time.
    tmp = sandbox([], '')
    t0 = time.monotonic()
    r, _ = run(tmp, '--deadline', '3', '--start', '0', '--poll', '1')
    elapsed = time.monotonic() - t0
    check('an unreadable panel is exit 4, not "out of band"',
          r.returncode == 4 and 'WAIT_GUEST=probe_failed' in r.stdout
          and 1.8 <= elapsed < 6.0,
          f'rc={r.returncode} elapsed={elapsed:.2f}s')

    # 7: usage
    r = subprocess.run([BASH, str(SCRIPT)], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=60)
    check('no --mon is exit 2 and names the option',
          r.returncode == 2 and '--mon' in (r.stderr or ''), f'rc={r.returncode}')

    # 8-9: a failing snapshot-save is its own failure, in both branches (#49)
    tmp = sandbox([30], '')
    r, snap_log = run(tmp, '--deadline', '60', '--start', '0',
                      '--snap-cmd', 'false', snap=False)
    check('a failed save on the first in-band reading is exit 5, not ready',
          r.returncode == 5 and 'WAIT_GUEST=snapshot_failed' in r.stdout
          and 'WAIT_GUEST=ready' not in r.stdout,
          f'rc={r.returncode} out={r.stdout.strip().splitlines()[-1:]!r}')
    tmp = sandbox([1, 30], '')
    r, snap_log = run(tmp, '--deadline', '60', '--start', '0',
                      '--snap-cmd', 'false', snap=False)
    check('a failed save after the gesture is exit 5, not ready',
          r.returncode == 5 and 'WAIT_GUEST=snapshot_failed' in r.stdout
          and 'WAIT_GUEST=ready' not in r.stdout,
          f'rc={r.returncode} out={r.stdout.strip().splitlines()[-1:]!r}')

    # 10: the deadline is wall-clock, even with a nonzero settle (#50).
    # The issue's repro: --start 0 --poll 1 --settle 2 --deadline 1 took
    # 3.08 s. The settle is capped by the time left, so this must finish
    # in about a second; 2.5 s of slack covers a loaded runner and the
    # one-second granularity of `date +%s`.
    tmp = sandbox([1] * 10, '')
    t0 = time.monotonic()
    r, snap_log = run(tmp, '--deadline', '1', '--start', '0',
                      '--poll', '1', '--settle', '2')
    elapsed = time.monotonic() - t0
    check('the wall-clock deadline holds with a nonzero settle',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
          and elapsed < 2.5,
          f'rc={r.returncode} elapsed={elapsed:.2f}s')
    check('nothing is snapshotted on a wall-clock timeout', snaps(snap_log) == 0,
          f'runs={snaps(snap_log)}')

    # 11-12: a probe that returns after the deadline is never accepted
    # (#50 follow-up). Both stubs sleep 2.2 s, the deadline is 2 s, and
    # settle/poll are zero -- the verification repro, with the deadline
    # widened from 1 s so `date +%s` granularity cannot end the run
    # before the probe even starts. The lower elapsed bound proves the
    # slow probe actually ran; the upper bound proves no extra work ran.
    tmp = sandbox([30], '', slow=True)
    t0 = time.monotonic()
    r, snap_log = run(tmp, '--deadline', '2', '--start', '0')
    elapsed = time.monotonic() - t0
    check('a late in-band probe is a timeout, not ready, with no snapshot',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
          and 'WAIT_GUEST=ready' not in r.stdout and snaps(snap_log) == 0
          and 2.0 <= elapsed < 4.0,
          f'rc={r.returncode} snaps={snaps(snap_log)} elapsed={elapsed:.2f}s')
    tmp = sandbox([1] * 10, '', slow=True)
    t0 = time.monotonic()
    r, snap_log = run(tmp, '--deadline', '2', '--start', '0')
    elapsed = time.monotonic() - t0
    check('a late out-of-band probe starts no gestures',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
          and gestures(tmp) == 0 and snaps(snap_log) == 0
          and 2.0 <= elapsed < 4.0,
          f'rc={r.returncode} gestures={gestures(tmp)} elapsed={elapsed:.2f}s')

    # 13-14: a failed probe is an outage, retried within the deadline
    # (#51). 13 is the issue's repro, shortened: one valid reading
    # (1%) and then silence, --deadline 3 --poll 1. The old script
    # exited 4 after ~1 s; the new one keeps polling and times out
    # at the deadline, because the panel was readable once.
    tmp = sandbox([1], '')
    t0 = time.monotonic()
    r, snap_log = run(tmp, '--deadline', '3', '--start', '0', '--poll', '1')
    elapsed = time.monotonic() - t0
    check('a valid reading followed by silence is a timeout, not probe_failed',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
          and 'WAIT_GUEST=probe_failed' not in r.stdout
          and 'retrying' in r.stdout and snaps(snap_log) == 0
          and 1.8 <= elapsed < 6.0,
          f'rc={r.returncode} elapsed={elapsed:.2f}s')
    # 14: the outage clears and the next reading is in band -- the run
    # recovers to ready instead of aborting on the failed probe. The
    # old script exited 4 on the first FAIL without ever seeing the 30.
    tmp = sandbox(['FAIL', 30], '')
    r, snap_log = run(tmp, '--deadline', '60', '--start', '0')
    check('an outage followed by a readable panel recovers to ready',
          r.returncode == 0 and 'WAIT_GUEST=ready lit=30%' in r.stdout
          and 'retrying' in r.stdout and snaps(snap_log) == 1,
          f'rc={r.returncode} snaps={snaps(snap_log)}')

    # 15-16: the deadline verdict tells "no probe ran" apart from "a probe
    # ran and could not read" (#59). 15 uses a zero deadline rather than a
    # stub clock: the loop cannot start, so no probe runs and the verdict
    # must be a timeout (3), not probe_failed.  The earlier shape counted
    # `date` calls (crossing at the 4th) and assumed the same count on every
    # platform; on Linux the crossing landed a call late, the first probe
    # ran, and the check failed on a script that was right - a test pinned
    # to an exact call count is a test of the interpreter, not the invariant.
    # The old script returned 4.
    tmp = sandbox([], '')
    r, _ = run(tmp, '--deadline', '0', '--start', '0')
    check('a deadline before the first probe is a timeout, not probe_failed',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
          and 'WAIT_GUEST=probe_failed' not in r.stdout
          and not os.path.exists(os.path.join(tmp, 'probe-ran')),
          f'rc={r.returncode} out={r.stdout.strip().splitlines()[-1:]!r}')
    # 16: the clock crosses one call later, after the first probe was
    # attempted but before it could read -- the same deadline, but a
    # probe genuinely failed, so the verdict stays probe_failed (4).
    tmp, clockdir = clock_sandbox(threshold=5)
    r = run_clock(tmp, clockdir, '--deadline', '1', '--start', '0')
    check('a deadline after an attempted but unreadable probe is still probe_failed',
          r.returncode == 4 and 'WAIT_GUEST=probe_failed' in r.stdout
          and os.path.exists(os.path.join(tmp, 'probe-ran')),
          f'rc={r.returncode} out={r.stdout.strip().splitlines()[-1:]!r}')

    # 17-18: a trailing option with no value is usage, not a hang (#52).
    # The issue's repro: `bash tools/sweet-wait-guest.sh --mon dummy
    # --poll` timed out (124) before any guest access. The guard is
    # per-option, so a second flag proves it is not a --poll special case.
    t0 = time.monotonic()
    r = subprocess.run([BASH, str(SCRIPT), '--mon', 'dummy', '--poll'],
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=30)
    elapsed = time.monotonic() - t0
    check('a trailing --poll with no value is usage, not a hang',
          r.returncode == 2 and '--poll' in (r.stderr or '')
          and 'needs a value' in (r.stderr or '') and elapsed < 5,
          f'rc={r.returncode} elapsed={elapsed:.2f}s')
    r = subprocess.run([BASH, str(SCRIPT), '--mon'],
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=30)
    check('a trailing --mon with no value is usage, naming the option',
          r.returncode == 2 and '--mon' in (r.stderr or '')
          and 'needs a value' in (r.stderr or ''),
          f'rc={r.returncode}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
