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
       ran and could not read" (#59): a clock function that crosses the
       deadline between the startup check and the first loop condition
       is a timeout (3) with no probe attempted, while a probe that was
       attempted but unreadable is still probe_failed (4). The clock is
       a `date` function installed by a launcher that sources the script
       (#60), so it controls the deadline even under Git Bash, where
       /usr/bin precedes any fixture on PATH; each check asserts its
       `date` call count, so a bypassed clock fails instead of passing
       on the real clock. The old script returned 4 in both cases.
  17-18 a trailing option with no value is usage, not a hang (#52):
       `--mon dummy --poll` looped forever because `shift 2` with one
       argument left fails silently without set -e, so the parser never
       moved past the flag. Now every option checks a value follows
       and exits 2 naming the option. The old script had to be killed
       by timeout (124).
  19   a zero deadline is a timeout, not probe_failed: the startup guard
       exits before any probe runs, so no probe was attempted (#59).
  20-22 a zero-padded deadline means the same as the unpadded one
       (#61): with a clock that sits at the 8 s deadline on the
       post-probe check, --deadline 8 and --deadline 08 both time
       out with no snapshot, while --deadline 010 behaves as
       decimal 10 and snapshots. The old script read 08 as octal,
       errored "value too great for base", and the empty remaining()
       let the deadline check fall through -- it snapshotted after
       the budget was spent.
  23   a non-numeric deadline is usage, not a hang or a silent
       default: --deadline 8x exits 2 naming the option.
  24-25 a fractional readiness bound is accepted (#76): the deadline
       parser change in 1df5647 applied whole-second validation to
       --lo/--hi, so --lo 30.5 exited 2 before probing. The issue's
       fixture -- a 30.5% reading against a 30.5 bound, on each side
       of the band -- must return ready with one snapshot.
  26   a slow tap starts no swipe after the deadline (#50 follow-up):
       the tap and the swipe are two separate blocking calls, and the
       deadline was only re-checked after both. The issue's repro --
       readings [1, 30], --deadline 2, a tap that sleeps 2.2 s --
       ran both gestures on main and exited 3 after 2.30 s. Now only
       the tap runs, and the swipe never starts.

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
lock = 1 if v.endswith('L') else 0
if lock:
    v = v[:-1]
print(f'probe: panel 1125x2436 lit {v}% lock {lock}')
'''

INPUT_STUB = ('import sys\n'
              'open("gestures.txt", "a").write(" ".join(sys.argv[1:]) + "\\n")\n'
              'sys.exit(0)\n')

# A gesture stub that sleeps 2.2 s on tap only and logs swipe immediately --
# the #50 follow-up repro: the tap is the slow blocking call, the swipe is
# the work that must not start after the deadline.
TAP_SLOW_INPUT_STUB = '''import sys, time
if 'tap' in sys.argv:
    time.sleep(2.2)
open("gestures.txt", "a").write("x\\n")
sys.exit(0)
'''

# A `date` function for #59/#60: it counts its own calls in date.calls and
# returns 100 until the threshold-th call, 101 after it, so the simulated
# clock crosses the deadline at a chosen point in the script. It is a
# function, not a `date` binary on PATH: under Git Bash on Windows, MSYS2
# prepends /usr/bin, so a fake `date` binary loses to the real date.exe
# and the fixture silently runs on the real clock (#60). A function wins
# over PATH lookup, so the stub is observed on every platform. The probe
# stub below marks that a probe was attempted and then fails to read the
# panel, so the two checks can tell "no probe ran" from "a probe ran
# unreadable".
DATE_FUNC = '''date() {{
  local n=0
  if [[ -f date.calls ]]; then read -r n < date.calls; fi
  printf '%s\\n' "$((n + 1))" > date.calls
  if (( n < {threshold} )); then printf '100\\n'; else printf '101\\n'; fi
}}
'''


def _sh_quote(path):
    """Single-quote a path for a POSIX shell script."""
    return "'" + str(path).replace("'", "'\\''") + "'"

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


def sandbox(values, snap_log, slow=False, slow_tap=False):
    """A temp cwd holding stub tools/ and the scripts under test."""
    tmp = tempfile.mkdtemp(prefix='wait-guest-')
    tools = os.path.join(tmp, 'tools')
    os.makedirs(tools)
    latency = (SLOW_PREFIX + LATENCY_STUB) if slow else LATENCY_STUB
    gesture = TAP_SLOW_INPUT_STUB if slow_tap else (
        (SLOW_PREFIX + INPUT_STUB) if slow else INPUT_STUB)
    with open(os.path.join(tools, 'sweet-latency.py'), 'w', encoding='utf-8') as f:
        f.write(latency)
    with open(os.path.join(tools, 'sweet-input.py'), 'w', encoding='utf-8') as f:
        f.write(gesture)
    with open(os.path.join(tmp, 'values.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(str(v) for v in values) + '\n')
    return tmp


def run(tmp, *args, snap=True, env_extra=None, script=SCRIPT):
    snap_log = os.path.join(tmp, 'snapped.txt')
    cmd = [BASH, str(script), '--mon', 'tcp:127.0.0.1:1', '--outdir', tmp,
           '--settle', '0', '--poll', '0'] + list(args)
    if snap:
        # The snapshot command appends to a file so we can count invocations.
        snap_cmd = f'echo snap >> "{snap_log}"'
        cmd += ['--snap-cmd', snap_cmd]
    env = dict(os.environ)
    env['PYTHON'] = sys.executable
    env.update(env_extra or {})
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
    and whose probe marks that it was attempted and then fails to read.

    The clock is a `date` function installed by a launcher that sources the
    script (#60), the way the USB Ethernet tests install `sleep`: a function
    wins over PATH lookup, so the stub is observed even under Git Bash on
    Windows, where MSYS2 prepends /usr/bin and the real date.exe beats a
    fake `date` binary on PATH. The launcher is written LF-only
    (newline='\\n'): a CR would break the function definition under Git
    Bash. Returns (tmp, launcher)."""
    tmp = sandbox([], '')
    launcher = os.path.join(tmp, 'launcher.sh')
    with open(launcher, 'w', encoding='utf-8', newline='\n') as f:
        f.write('#!/usr/bin/env bash\n')
        f.write(DATE_FUNC.format(threshold=threshold))
        f.write('. ' + _sh_quote(SCRIPT) + ' "$@"\n')
    with open(os.path.join(tmp, 'tools', 'sweet-latency.py'), 'w',
              encoding='utf-8') as f:
        f.write(MARKER_LATENCY_STUB)
    return tmp, launcher


# A `date` function for #61: it returns 100 until the 5th call, 108 after
# it, so the simulated clock sits at the 8 s deadline on the post-probe
# check -- exactly the issue's repro, which runs --start 0 with a [30]
# reading. The probe reads the panel (unlike clock_sandbox), so the bug
# shows as a snapshot taken after the budget was spent.
DATE_FUNC_61 = '''date() {
  local n=0
  if [[ -f date.calls ]]; then read -r n < date.calls; fi
  n=$((n + 1))
  printf '%s\\n' "$n" > date.calls
  if ((n < 5)); then printf '100\\n'; else printf '108\\n'; fi
}
'''


def decimal_deadline_sandbox():
    """A sandbox for #61: a [30] reading and a clock that crosses the
    8 s deadline on the post-probe check. Modelled on clock_sandbox,
    but the probe reads the panel, so the verdict is decided by the
    deadline parsing, not by probe failure. Returns (tmp, launcher)."""
    tmp = sandbox([30], '')
    launcher = os.path.join(tmp, 'launcher.sh')
    with open(launcher, 'w', encoding='utf-8', newline='\n') as f:
        f.write('#!/usr/bin/env bash\n')
        f.write(DATE_FUNC_61)
        f.write('. ' + _sh_quote(SCRIPT) + ' "$@"\n')
    return tmp, launcher


def run_clock(tmp, launcher, *args):
    # Model Git Bash on Windows: BASH_ENV runs at startup and prepends
    # /usr/bin, so a PATH-based `date` stub would lose to date.exe (#60).
    # The launcher installs `date` as a function, which wins over PATH,
    # so the fixture still controls the clock under that ordering.
    startup = os.path.join(tmp, 'startup')
    with open(startup, 'w', encoding='utf-8', newline='\n') as f:
        f.write('PATH=/usr/bin:$PATH\n')
    env = dict(os.environ)
    env['PYTHON'] = sys.executable
    env['BASH_ENV'] = startup
    cmd = [BASH, launcher, '--mon', 'tcp:127.0.0.1:1', '--outdir', tmp,
           '--settle', '0', '--poll', '0'] + list(args)
    return subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', env=env,
                          timeout=120)


def date_calls(tmp):
    """How many times the `date` function ran (0 when it never ran)."""
    path = os.path.join(tmp, 'date.calls')
    if not os.path.exists(path):
        return 0
    with open(path, encoding='utf-8') as f:
        return int(f.read().strip() or 0)


def check_wake_retry(first_result, expected_times):
    # Exercise the real key CLI against a fake QMP session. Only a second
    # press lights the panel, so premature toggles also fail the controls.
    tmp = pathlib.Path(sandbox([0.2] * 10, ''))
    tools = tmp / 'tools'
    shutil.copyfile(HERE / 'sweet-input.py', tools / 'key-cli.py')
    (tools / 'sweet-input.py').write_text('''import runpy, sys
if sys.argv[-2:] == ["key", "power"]:
    runpy.run_path("tools/key-cli.py", run_name="__main__")
''', encoding='utf-8')
    (tools / 'qemu-sweet.py').write_text('''import os
from pathlib import Path

def qmp_session(ep):
    def call(command, **args):
        assert command == "send-key"
        log = Path("presses")
        first = not log.exists()
        with log.open("a") as f:
            print(os.environ["SECONDS_ELAPSED"], file=f)
        if not first:
            Path("values.txt").write_text("30")
        else:
            if os.environ["FIRST_RESULT"] == "rejected":
                return {"error": {"class": "GenericError", "desc": "rejected"}}
            if os.environ["FIRST_RESULT"] == "timeout":
                raise TimeoutError("lost reply")
        return {"return": {}}
    return None, call
''', encoding='utf-8')
    launcher = tmp / 'clock.sh'
    with launcher.open('w', encoding='utf-8', newline='\n') as f:
        f.write('export SECONDS_ELAPSED=0\n'
                'date() { echo "$SECONDS_ELAPSED"; }\n'
                'sleep() { SECONDS_ELAPSED=$((SECONDS_ELAPSED + $1)); }\n'
                '. ' + _sh_quote(SCRIPT) + ' "$@"\n')
    r, log = run(tmp, '--start', '0', '--deadline', '250', '--poll', '60',
                 script=launcher, env_extra={'WAKE_AFTER': '0', 'WAKE_EVERY': '300',
                                             'FIRST_RESULT': first_result})
    presses = (tmp / 'presses').read_text().splitlines()
    retry = first_result == 'rejected'
    check(f'power cooldown after {first_result}',
          presses == expected_times and r.returncode == (0 if retry else 3)
          and snaps(log) == int(retry) and (not retry or 'at=64s' in r.stdout),
          f'rc={r.returncode} presses={presses} {r.stdout} {r.stderr}')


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

    # 3b: an in-band frame that is the lock screen must not be accepted.
    # The old band-only check snapshotted the "iPhone Unavailable" screen
    # as the home screen, so every drive ran against a locked device (#5).
    tmp = sandbox(['30L', '30'], '')
    r, snap_log = run(tmp, '--deadline', '60', '--start', '0', '--settle', '0')
    check('an in-band lock screen is rejected, then the home screen is accepted',
          r.returncode == 0
          and 'is the lock screen, not the home screen' in r.stdout
          and 'WAIT_GUEST=ready lit=30%' in r.stdout,
          f'rc={r.returncode}')
    check('the lock screen is not snapshotted', snaps(snap_log) == 1,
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
    # ran and could not read" (#59), on a clock the fixture controls (#60).
    # 15: the clock crosses between the startup check and the first loop
    # condition, so no probe can run -- a timeout (3), not probe_failed.
    # Four `date` calls: T0, the start-sleep cap, the startup check, and
    # the loop condition that sees the clock cross. The old script
    # returned 4 -- this is the #59 negative control #68 found missing.
    tmp, launcher = clock_sandbox(threshold=3)
    r = run_clock(tmp, launcher, '--deadline', '1', '--start', '0')
    check('a deadline before the first probe is a timeout, not probe_failed',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
          and 'WAIT_GUEST=probe_failed' not in r.stdout
          and not os.path.exists(os.path.join(tmp, 'probe-ran'))
          and date_calls(tmp) == 4,
          f'rc={r.returncode} calls={date_calls(tmp)} out={r.stdout.strip().splitlines()[-1:]!r}')
    # 16: the clock crosses one call later, after the first probe was
    # attempted but before it could read -- the same deadline, but a
    # probe genuinely failed, so the verdict stays probe_failed (4).
    # Eight `date` calls: T0, the start-sleep cap, the startup check,
    # the loop condition, the post-probe deadline check, the retry
    # message's elapsed, the poll-sleep cap, and the loop condition that
    # sees the clock cross.
    tmp, launcher = clock_sandbox(threshold=5)
    r = run_clock(tmp, launcher, '--deadline', '1', '--start', '0')
    check('a deadline after an attempted but unreadable probe is still probe_failed',
          r.returncode == 4 and 'WAIT_GUEST=probe_failed' in r.stdout
          and os.path.exists(os.path.join(tmp, 'probe-ran'))
          and date_calls(tmp) == 8,
          f'rc={r.returncode} calls={date_calls(tmp)} out={r.stdout.strip().splitlines()[-1:]!r}')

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

    # 19: a zero deadline is a timeout, not probe_failed: the startup
    # guard exits before any probe runs, so no probe was attempted.
    tmp = sandbox([], '')
    r, _ = run(tmp, '--deadline', '0', '--start', '0')
    check('a zero deadline is a timeout, not probe_failed',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
          and 'WAIT_GUEST=probe_failed' not in r.stdout
          and not os.path.exists(os.path.join(tmp, 'probe-ran')),
          f'rc={r.returncode} out={r.stdout.strip().splitlines()[-1:]!r}')

    # 20-21: a zero-padded deadline means the same as the unpadded one
    # (#61). The clock sits at 100 until the post-probe check, then
    # jumps to 108: at --deadline 8 the budget is spent, so the in-band
    # reading must time out with no snapshot. The old script read 08
    # as octal, errored "value too great for base", and the empty
    # remaining() let the deadline check fall through -- it snapshotted
    # and exited 0. Five `date` calls: T0, the start-sleep cap, the
    # startup check, the loop condition, and the post-probe check.
    for deadline in ('8', '08'):
        tmp, launcher = decimal_deadline_sandbox()
        snap_log = os.path.join(tmp, 'snapped.txt')
        r = run_clock(tmp, launcher, '--deadline', deadline, '--start', '0',
                      '--snap-cmd', f'echo snap >> "{snap_log}"')
        check(f'a zero-padded deadline {deadline} times out like the unpadded one',
              r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
              and 'WAIT_GUEST=ready' not in r.stdout and snaps(snap_log) == 0
              and 'value too great for base' not in r.stderr
              and date_calls(tmp) == 5,
              f'rc={r.returncode} snaps={snaps(snap_log)} calls={date_calls(tmp)} '
              f'out={r.stdout.strip().splitlines()[-1:]!r}')

    # 22: 010 is decimal 10, not octal 8: at 8 s the budget is not
    # spent, so the same fixture must snapshot and exit ready. The
    # old script read it as octal 8 and timed out.
    tmp, launcher = decimal_deadline_sandbox()
    snap_log = os.path.join(tmp, 'snapped.txt')
    r = run_clock(tmp, launcher, '--deadline', '010', '--start', '0',
                  '--snap-cmd', f'echo snap >> "{snap_log}"')
    check('a zero-padded deadline 010 behaves as decimal 10, not octal 8',
          r.returncode == 0 and 'WAIT_GUEST=ready lit=30%' in r.stdout
          and snaps(snap_log) == 1,
          f'rc={r.returncode} snaps={snaps(snap_log)} '
          f'out={r.stdout.strip().splitlines()[-1:]!r}')

    # 23: a non-numeric deadline is usage, naming the option.
    tmp = sandbox([30], '')
    r = subprocess.run([BASH, str(SCRIPT), '--mon', 'dummy', '--outdir', tmp,
                        '--deadline', '8x'],
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', timeout=30)
    check('a non-numeric deadline is usage, naming the option',
          r.returncode == 2 and '--deadline' in (r.stderr or '')
          and 'needs a whole number' in (r.stderr or ''),
          f'rc={r.returncode} err={(r.stderr or "").strip()!r}')

    # 24-25: a fractional readiness bound is accepted (#76). The
    # issue's fixture, verbatim: a 30.5% reading against a 30.5 bound
    # on each side of the band. On the first parent both returned
    # ready with one snapshot; on main both exited 2 with zero
    # snapshots, because to_decimal's whole-number check rejected
    # the bound before any probe ran.
    for flag in ('--lo', '--hi'):
        tmp = sandbox(['30.5'], '')
        r, snap_log = run(tmp, '--start', '0', '--deadline', '5',
                          flag, '30.5')
        check(f'a fractional {flag} 30.5 accepts a 30.5% reading',
              r.returncode == 0 and 'WAIT_GUEST=ready lit=30.5%' in r.stdout
              and snaps(snap_log) == 1,
              f'rc={r.returncode} snaps={snaps(snap_log)} '
              f'out={r.stdout.strip().splitlines()[-1:]!r}')

    # 26: a slow tap must not start a swipe after the deadline (#50
    # follow-up). The issue's repro, verbatim: readings [1, 30], zero
    # poll/settle, --start 0 --deadline 2, a gesture stub that sleeps
    # 2.2 s on tap and logs swipe immediately. On the first parent both
    # gestures ran and the run exited 3 after 2.30 s; the fix re-checks
    # the deadline between tap and swipe, so only the tap runs. The
    # lower elapsed bound proves the slow tap actually ran.
    tmp = sandbox([1, 30], '', slow_tap=True)
    t0 = time.monotonic()
    r, snap_log = run(tmp, '--deadline', '2', '--start', '0')
    elapsed = time.monotonic() - t0
    check('a slow tap starts no swipe after the deadline',
          r.returncode == 3 and 'WAIT_GUEST=timeout' in r.stdout
          and gestures(tmp) == 1 and snaps(snap_log) == 0
          and 2.0 <= elapsed < 4.0,
          f'rc={r.returncode} gestures={gestures(tmp)} '
          f'snaps={snaps(snap_log)} elapsed={elapsed:.2f}s')

    # 27-29. A black panel after the boot window is a sleeping display: the
    # side button is pressed before the unlock swipe, because tap-to-wake
    # does not wake this guest. A bright panel is never toggled, and a press
    # is spaced out (WAKE_EVERY) so it cannot bounce a waking panel off.
    # WAKE_AFTER is 0 here so the short fixture clock passes the gate.
    def gesture_kinds(tmp):
        path = os.path.join(tmp, 'gestures.txt')
        if not os.path.exists(path):
            return []
        seq = [ln.strip() for ln in open(path, encoding='utf-8')]
        return [('power' if 'key power' in ln else
                 'tap' if 'tap' in ln else
                 'swipe' if 'swipe' in ln else ln) for ln in seq]

    tmp = sandbox([0.2, 30], '')
    r, _ = run(tmp, '--deadline', '60', '--start', '0',
               env_extra={'WAKE_AFTER': '0'})
    kinds = gesture_kinds(tmp)
    check('a dark panel presses power before the unlock swipe',
          r.returncode == 0 and 'power' in kinds
          and kinds.index('power') < kinds.index('swipe'),
          f'rc={r.returncode} gestures={kinds}')
    tmp = sandbox([30.0], '')
    r, _ = run(tmp, '--deadline', '60', '--start', '0',
               env_extra={'WAKE_AFTER': '0'})
    check('a bright panel does not press power',
          r.returncode == 0 and 'power' not in gesture_kinds(tmp),
          f'rc={r.returncode} gestures={gesture_kinds(tmp)}')
    # A panel that stays black across several polls must not be pressed on
    # every one: if the first press was waking an on-but-black panel, the
    # next would turn it off again. WAKE_EVERY is the gap.
    tmp = sandbox([0.5] * 20, '')
    r, _ = run(tmp, '--deadline', '8', '--start', '0', '--poll', '1',
               env_extra={'WAKE_AFTER': '0', 'WAKE_EVERY': '3600'})
    kinds = gesture_kinds(tmp)
    check('a black panel is not woken on every poll',
          r.returncode == 3 and kinds.count('power') == 1,
          f'rc={r.returncode} gestures={kinds}')

    check_wake_retry('rejected', ['0', '62'])
    check_wake_retry('accepted', ['0'])
    check_wake_retry('timeout', ['0'])

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
