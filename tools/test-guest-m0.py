#!/usr/bin/env python3
"""End-to-end M0 test against a RUNNING guest: unlock, tap an app, see it draw.

This is the check the CI gate should run after `qemu-sweet.py --resume`
(issue #1). It is deliberately a *test*, not a tool: it prints PASS or FAIL and
exits non-zero when the user-visible result did not happen.

What it asserts, in order:

  1. the guest answers and the panel has content (a black panel fails here);
  2. the home gesture is accepted - the panel changes after the drag;
  3. a tap on an app icon changes the panel within --timeout;
  4. optionally, the ring holds `exec <App>` (when --ring-base is given).

The gesture parameters are the ones proven on 2026-12-01: a 60-step drag at
45 ms per step from the bottom edge. Shorter/faster swipes are silently
ignored by SpringBoard (issue #4), so they are not configurable here on
purpose.

Usage:
  python tools/test-guest-m0.py --mon tcp:127.0.0.1:55779 --tap 172,875 \\
      --app Preferences --ring-base 0xb1c525f8 --ring-size 0x400000
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lat = _load('sweet_latency', 'sweet-latency.py')


def run_input(ep, panel, *args):
    """Drive the guest through the same tool a user runs, so the test cannot
    pass on a code path nobody uses."""
    cmd = [sys.executable, os.path.join(HERE, 'sweet-input.py'),
           '--mon', ep, '--panel', panel] + [str(a) for a in args]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode != 0:
        raise SystemExit(f'sweet-input.py {" ".join(map(str, args))} failed: '
                         f'{(r.stderr or r.stdout).strip()}')
    return r.stdout.strip()

# Proven on 2026-12-01 (live7): 16- and 30-step swipes are ignored by
# SpringBoard; this one is the Home gesture.
HOME_GESTURE = dict(x1=562, y1=2380, x2=562, y2=400, steps=60, ms=45)


def probe(ep, outdir, w, h):
    frame = os.path.join(outdir, 'm0-frame.bin')
    raw = lat.grab(ep, frame)
    return lat.signature(raw, w, h, w * 4)


def read_ring(ep, base, size, outdir):
    path = os.path.join(outdir, 'm0-ring.bin')
    with lat.Qmp(ep) as q:
        r = q.cmd({'execute': 'pmemsave',
                   'arguments': {'val': base, 'size': size, 'filename': path}})
        if 'error' in r:
            return ''
    with open(path, 'rb') as fh:
        return fh.read().rstrip(b'\0').decode('utf-8', 'replace')


def settle(ep, outdir, w, h, timeout=40.0, quiet=2.5):
    """Wait until the panel stops changing: an app mid-animation is not state."""
    t0 = time.monotonic()
    last = probe(ep, outdir, w, h)
    last_change = t0
    while time.monotonic() - t0 < timeout:
        time.sleep(0.4)
        now = probe(ep, outdir, w, h)
        if lat.differs(last, now):
            last_change = time.monotonic()
            last = now
        elif time.monotonic() - last_change >= quiet:
            return last
    return last


def wait_change(ep, outdir, w, h, before, timeout, poll=1.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        now = probe(ep, outdir, w, h)
        if lat.differs(before, now):
            return time.monotonic() - t0, now
        time.sleep(poll)
    return None, probe(ep, outdir, w, h)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', help='QMP endpoint; defaults to OUTDIR/mon.txt like the '
                                   'rest of the tools, so CI need not pass it')
    ap.add_argument('--panel', default='1125x2436')
    ap.add_argument('--tap', default='172,875', metavar='X,Y',
                    help='app icon on the home screen (default: Settings)')
    ap.add_argument('--app', default='Preferences',
                    help='exec name expected in the ring (only checked with --ring-base)')
    ap.add_argument('--ring-base', default='0xb1c525f8',
                    help='kernel address of sweet_log_ring (default: the p0095+ kernel). '
                         'The ring is the ground truth for "the app launched": pixels can '
                         'change for an animation and lie.')
    ap.add_argument('--ring-size', default='0x400000')
    ap.add_argument('--require-fresh-exec', action='store_true',
                    help='the ring accumulates history, so a stale `exec App` can satisfy '
                         'a presence check. This requires one MORE exec after the tap than '
                         'before it (use it when the state is known, e.g. a fresh snapshot)')
    ap.add_argument('--home-band', default='20:45', metavar='LO:HI',
                    help='lit%% range that counts as the home screen. The snapshot the gate '
                         'resumes from must be in this band (unlocked, no app drawing); '
                         'otherwise "cold launch" means nothing - see issue #1. Empty string '
                         'disables the check.')
    ap.add_argument('--unlock-timeout', type=float, default=90.0)
    ap.add_argument('--tap-timeout', type=float, default=60.0)
    ap.add_argument('--outdir', default='D:/ios/run/out')
    a = ap.parse_args()

    w, h = (int(v) for v in a.panel.lower().split('x'))
    if not a.mon:
        mon_txt = os.path.join(a.outdir, 'mon.txt')
        if not os.path.isfile(mon_txt):
            raise SystemExit(f'no --mon given and {mon_txt} does not exist')
        with open(mon_txt, encoding='utf-8') as fh:
            a.mon = fh.read().strip()
    ep = lat.parse_endpoint(a.mon)
    os.makedirs(a.outdir, exist_ok=True)
    fails = []

    def check(name, ok, detail=''):
        print(f'{"PASS" if ok else "FAIL"} - {name}{"  [" + detail + "]" if detail else ""}')
        if not ok:
            fails.append(name)

    # 1. the guest answers and has drawn something
    try:
        sig0 = probe(ep, a.outdir, w, h)
    except SystemExit as e:
        check('guest answers QMP and the panel can be read', False, str(e))
        return summarise(fails)
    check('panel has content before the gesture (not a black screen)',
          sig0[1] > 1.0, f'{sig0[1]:.1f}% lit')
    if a.home_band:
        lo, hi = (float(v) for v in a.home_band.split(':'))
        in_band = lo <= sig0[1] <= hi
        check(f'the starting state looks like the home screen ({a.home_band})',
              in_band,
              f'{sig0[1]:.1f}% lit' + ('' if in_band else
              ' - the snapshot must be unlocked, on the home screen, with the target '
              'app never launched (issue #1: a warm state makes a cold-launch '\
              'assertion meaningless)'))

    # 2. unlock / home gesture
    tx, ty = (int(v) for v in a.tap.split(','))
    run_input(a.mon, a.panel, '--steps', HOME_GESTURE['steps'], '--ms', HOME_GESTURE['ms'],
              'swipe', HOME_GESTURE['x1'], HOME_GESTURE['y1'],
              HOME_GESTURE['x2'], HOME_GESTURE['y2'])
    ms, _sig1_raw = wait_change(ep, a.outdir, w, h, sig0, a.unlock_timeout)
    sig1 = settle(ep, a.outdir, w, h)
    check('home gesture changes the screen', ms is not None,
          f'{ms:.0f} ms, lit {sig0[1]:.1f}% -> {sig1[1]:.1f}%' if ms else
          f'no change in {a.unlock_timeout:.0f} s, lit {sig1[1]:.1f}%')

    # 3. the tap must make the app draw
    before_exec = None
    if a.require_fresh_exec:
        before_exec = read_ring(ep, int(a.ring_base, 0), int(a.ring_size, 0),
                                a.outdir).count(f'exec {a.app}')
    base = sig1
    run_input(a.mon, a.panel, 'tap', tx, ty)
    ms2, _sig2_raw = wait_change(ep, a.outdir, w, h, base, a.tap_timeout)
    sig2 = settle(ep, a.outdir, w, h)
    check(f'a tap at {tx},{ty} changes the screen', ms2 is not None,
          f'{ms2:.0f} ms, lit {base[1]:.1f}% -> {sig2[1]:.1f}%' if ms2 else
          f'no change in {a.tap_timeout:.0f} s, lit {sig2[1]:.1f}%')

    # 4. the ring is the ground truth: a pixel change can be an animation
    text = read_ring(ep, int(a.ring_base, 0), int(a.ring_size, 0), a.outdir)
    ring_ok = 'SWEET ' in text
    if ring_ok:
        after = text.count(f'exec {a.app}')
        if a.require_fresh_exec and before_exec is not None:
            check(f'ring gained an `exec {a.app}` because of this tap',
                  after > before_exec,
                  f'{before_exec} before, {after} after')
        else:
            check(f'ring shows `exec {a.app}`', after > 0,
                  f'{text.count("exec ")} exec lines in the ring')
    else:
        # Muse, issue #1: an empty ring cannot prove anything.  A lit > 20 % fallback
        # would pass on a drawn screen with no evidence that the app launched - the
        # same pass-looking-without-proof shape that made the old gate meaningless.
        check('the ring dump is readable at --ring-base', False,
              f'no `SWEET ` line in {len(text)} bytes at {a.ring_base}: wrong ring '
              'address for this kernel/payload, so M0 cannot be proven')

    return summarise(fails)


def summarise(fails):
    if fails:
        print(f'M0: FAIL ({len(fails)} check(s)): ' + '; '.join(fails))
        return 1
    print('M0: PASS - unlock, tap and app draw all observed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
