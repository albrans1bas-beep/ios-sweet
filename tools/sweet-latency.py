#!/usr/bin/env python3
"""Measure how long a tap takes to change the screen.

The guest is slow on an x86 host (TCG only), so the interesting number for a
developer is not CPU time but "I tapped, when did the screen look different?".
This tool keeps that honest:

  * it grabs the framebuffer over QMP (pmemsave of the panel band), so it does
    not need a working screendump path;
  * it taps through the same virtio-tablet path as tools/sweet-input.py;
  * it polls until the panel content changes by more than a threshold, and
    reports the elapsed time together with how the frame changed.

Usage:
  python tools/sweet-latency.py --mon tcp:127.0.0.1:57434 --panel 1125x2436 \
      --tap 172,875 --label Settings

Exit status is 0 when a change was seen, 2 when the timeout expired.
"""
import argparse
import hashlib
import json
import os
import socket
import sys
import time

from sweet_brightness import is_lit

AXIS_MAX = 32767
FB_BASE = 0x9c000000
FB_BAND = 0x1000000          # 16 MiB covers 1125x2436x4 with room to spare


# --- QMP ------------------------------------------------------------------
def parse_endpoint(text):
    text = text.strip()
    if text.startswith('tcp:'):
        host, port = text[4:].split(':')
        return (host, int(port))
    if text.startswith('unix:'):
        return text[5:].split(',')[0]
    return text.split(',')[0]


class Qmp:
    """One short-lived QMP session. QEMU accepts a single client at a time, so
    every operation opens, runs and closes; callers retry when a viewer is
    holding the socket."""

    def __init__(self, ep, timeout=10):
        self.ep = ep
        self.sock = None
        self.f = None
        self.timeout = timeout

    def __enter__(self):
        for _ in range(40):
            try:
                if isinstance(self.ep, tuple):
                    self.sock = socket.create_connection(self.ep, timeout=self.timeout)
                else:
                    self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.sock.settimeout(self.timeout)
                    self.sock.connect(self.ep)
            except OSError:
                time.sleep(0.5)
                continue
            self.f = self.sock.makefile('rw')
            json.loads(self.f.readline())          # greeting
            self.cmd({'execute': 'qmp_capabilities'})
            return self
        raise SystemExit(f'cannot connect to QMP at {self.ep}')

    def __exit__(self, *exc):
        try:
            if self.f:
                self.f.close()
        finally:
            if self.sock:
                self.sock.close()

    def cmd(self, c):
        self.f.write(json.dumps(c) + '\n')
        self.f.flush()
        while True:
            line = self.f.readline()
            if not line:
                raise OSError('QMP closed')
            r = json.loads(line)
            if 'return' in r or 'error' in r:
                return r


# --- frames ---------------------------------------------------------------
def grab(ep, path, base=FB_BASE, size=FB_BAND):
    with Qmp(ep) as q:
        r = q.cmd({'execute': 'pmemsave',
                   'arguments': {'val': base, 'size': size, 'filename': path}})
        if 'error' in r:
            raise SystemExit(f'pmemsave: {r["error"]}')
    with open(path, 'rb') as fh:
        return fh.read()


def signature(raw, panel_w, panel_h, stride):
    """Coarse 8x16 block-luminance grid plus a lit fraction.

    The status-bar clock ticks every minute and would make a per-pixel hash
    useless, so the comparison works on block means and skips the top band.

    A pixel is lit only when its channels sum to at least 24 (mean >= 8).
    The dark iOS wallpaper gives every pixel a small nonzero value, so the
    old "any channel set" test reported a lock screen at 100 % (run
    47621812614) and could never distinguish it from the home screen.
    """
    BX, BY = 8, 16
    top = 120                                   # status bar, contains the clock
    usable_h = panel_h - top
    grid = []
    lit = total = 0
    for by in range(BY):
        y0 = top + by * usable_h // BY
        y1 = top + (by + 1) * usable_h // BY
        for bx in range(BX):
            x0 = bx * panel_w // BX
            x1 = (bx + 1) * panel_w // BX
            acc = n = 0
            for y in range(y0, y1, 21):
                row = raw[y * stride:y * stride + panel_w * 4]
                for x in range(x0, x1, 60):
                    o = x * 4
                    if o + 2 >= len(row):
                        continue
                    r, g, b = row[o], row[o + 1], row[o + 2]
                    acc += (r + g + b) // 3
                    n += 1
                    if is_lit(r, g, b):
                        lit += 1
                    total += 1
            grid.append(acc // max(1, n))
    return bytes(grid), 100.0 * lit / max(1, total)


def lock_screen(raw, panel_w, panel_h, stride):
    """1 when the frame looks like the iOS lock screen.

    The lock screen carries a narrow, centred, low-saturation "Emergency"
    pill near the bottom; the home screen's dock is much wider (or absent
    on a page without one). A guest stuck on the "iPhone Unavailable"
    lockout screen matches this too, and that frame is exactly why a
    20-45% lit band must never be accepted as the home screen by itself
    (#5: the old SBDeviceLockBlocked=True pref put every CI boot there).
    """
    y = int(panel_h * 0.885)
    row = raw[y * stride:y * stride + panel_w * 4]
    best_width = best_start = 0
    run_start = None
    for x in range(panel_w):
        o = x * 4
        if o + 2 >= len(row):
            break
        b, g, r = row[o], row[o + 1], row[o + 2]
        bright = (r + g + b) // 3
        sat = max(r, g, b) - min(r, g, b)
        hit = bright > 55 and sat < 25
        if hit and run_start is None:
            run_start = x
        elif not hit and run_start is not None:
            if x - run_start > best_width:
                best_width, best_start = x - run_start, run_start
            run_start = None
    if run_start is not None and panel_w - run_start > best_width:
        best_width, best_start = panel_w - run_start, run_start
    centre = best_start + best_width / 2.0
    return 1 if (0.12 * panel_w <= best_width <= 0.5 * panel_w
                 and abs(centre - panel_w / 2.0) <= 0.12 * panel_w) else 0


def differs(a, b, lit_delta=1.0, blocks=4, block_delta=18):
    """A new screen means several coarse blocks moved, not one clock tick."""
    (ga, la), (gb, lb) = a, b
    moved = sum(1 for x, y in zip(ga, gb) if abs(x - y) >= block_delta)
    return moved >= blocks or abs(la - lb) >= lit_delta


# --- input ----------------------------------------------------------------
def tap(ep, x, y, panel_w, panel_h, device='sweetgpu', hold=0.05):
    def absv(v, span):
        return int(v * AXIS_MAX / max(1, span - 1))
    xv, yv = absv(x, panel_w), absv(y, panel_h)
    events = [{'type': 'abs', 'data': {'axis': 'x', 'value': xv}},
              {'type': 'abs', 'data': {'axis': 'y', 'value': yv}},
              {'type': 'btn', 'data': {'down': True, 'button': 'left'}}]
    args = {'events': events}
    if device:
        args['device'] = device
    with Qmp(ep) as q:
        r = q.cmd({'execute': 'input-send-event', 'arguments': args})
        if 'error' in r:
            raise SystemExit(f'input-send-event: {r["error"]}')
    time.sleep(hold)
    events = [{'type': 'btn', 'data': {'down': False, 'button': 'left'}}]
    args = {'events': events}
    if device:
        args['device'] = device
    with Qmp(ep) as q:
        r = q.cmd({'execute': 'input-send-event', 'arguments': args})
        if 'error' in r:
            raise SystemExit(f'input-send-event: {r["error"]}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', required=True, help='QMP endpoint (tcp:host:port or unix:path)')
    ap.add_argument('--panel', default='1125x2436')
    ap.add_argument('--tap', metavar='X,Y',
                    help='panel pixel to tap (omit with --probe to only describe the screen)')
    ap.add_argument('--probe', action='store_true',
                    help='do not tap: print lit%% and an ASCII luminance map of the panel, '
                         'so a CI log shows which screen the guest is on')
    ap.add_argument('--label', default='tap')
    ap.add_argument('--device', default='sweetgpu')
    ap.add_argument('--timeout', type=float, default=120.0, help='give up after this many seconds')
    ap.add_argument('--interval', type=float, default=0.0, help='extra sleep between polls')
    ap.add_argument('--lit-delta', type=float, default=1.0,
                    help='lit-percentage change that counts as a new screen')
    ap.add_argument('--blocks', type=int, default=4,
                    help='how many coarse blocks must move to count as a new screen')
    ap.add_argument('--block-delta', type=float, default=18,
                    help='luminance change (0-255) that counts as a moved block')
    ap.add_argument('--settle', type=float, default=0.0, metavar='SECS',
                    help='also report how long until the screen stops changing for this '
                         'many seconds (the app finished drawing). 0 disables.')
    ap.add_argument('--stable', type=int, default=1,
                    help='how many consecutive differing polls confirm the change '
                         '(2 filters out a one-frame animation)')
    ap.add_argument('--outdir', default=r'D:\ios\run\latency')
    a = ap.parse_args()

    w, h = (int(v) for v in a.panel.lower().split('x'))
    stride = w * 4
    ep = parse_endpoint(a.mon)
    os.makedirs(a.outdir, exist_ok=True)
    frame = os.path.join(a.outdir, 'frame.bin')

    if a.probe:
        raw = grab(ep, frame)
        grid, lit = signature(raw, w, h, stride)
        print(f'probe: panel {w}x{h} lit {lit:.1f}% lock {lock_screen(raw, w, h, stride)}')
        top = 0
        for ry in range(0, h, 96):
            row = ''
            for rx in range(0, w, w // 56):
                o = ry * stride + rx * 4
                v = (raw[o] + raw[o + 1] + raw[o + 2]) // 3 if o + 2 < len(raw) else 0
                row += ' .:-=+*#%@'[min(9, v // 26)]
            print('probe|' + row)
        return 0

    if not a.tap:
        raise SystemExit('--tap X,Y is required unless --probe is given')

    before = signature(grab(ep, frame), w, h, stride)
    tx, ty = (int(v) for v in a.tap.split(','))
    t0 = time.monotonic()
    tap(ep, tx, ty, w, h, device=a.device or None)

    first_change = None
    settled = None
    last = before
    polls = 0
    streak = 0
    last_change = t0
    while True:
        raw = grab(ep, frame)
        prev, last = last, signature(raw, w, h, stride)
        polls += 1
        changed = differs(prev, last, a.lit_delta, a.blocks, a.block_delta)
        if changed:
            last_change = time.monotonic()
        if differs(before, last, a.lit_delta, a.blocks, a.block_delta):
            streak += 1
            if streak >= max(1, a.stable) and first_change is None:
                first_change = time.monotonic() - t0
                if not a.settle:
                    break
        else:
            streak = 0
        if a.settle and first_change is not None:
            if time.monotonic() - last_change >= a.settle:
                settled = time.monotonic() - t0
                break
        if time.monotonic() - t0 > a.timeout:
            break
        if a.interval:
            time.sleep(a.interval)

    print(json.dumps({
        'label': a.label,
        'tap': [tx, ty],
        'panel': f'{w}x{h}',
        'changed': first_change is not None,
        'ms_to_first_change': None if first_change is None else round(first_change * 1000),
        'ms_to_settled': None if settled is None else round(settled * 1000),
        'lit_before': round(before[1], 1),
        'lit_after': round(last[1], 1),
        'polls': polls,
    }))
    return 0 if first_change is not None else 2


if __name__ == '__main__':
    sys.exit(main())
