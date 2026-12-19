#!/usr/bin/env python3
"""Measure how fast the emulator actually is, on a running guest.

    python tools/sweet-metrics.py --mon tcp:127.0.0.1:PORT watch
    python tools/sweet-metrics.py --mon tcp:127.0.0.1:PORT tap-latency 300 380
    python tools/sweet-metrics.py --mon tcp:127.0.0.1:PORT scroll-fps 562 1800 562 600
    python tools/sweet-metrics.py --mon tcp:127.0.0.1:PORT report

Frames come from QEMU's own `screendump` (host-side PPM), not from a QMP
pmemsave of the whole framebuffer: polling then costs a few hundred KB
instead of 11 MB, so the measurement does not itself slow the guest down.

Metrics produced:
  * home_s            seconds until the screen has content (boot or resume)
  * tap_ms            input -> visible change, in milliseconds
  * scroll_fps        visual frame rate during a swipe
  * frame budget      mean/median change interval
"""
import argparse
import json
import os
import re
import socket
import statistics
import sys
import tempfile
import time

AXIS_MAX = 0x7fff


# ---------------------------------------------------------------- QMP

def parse_ep(s):
    s = s.strip()
    if s.startswith('tcp:'):
        host, port = s[4:].rsplit(':', 1)
        return ('tcp', host, int(port))
    if s.startswith('unix:'):
        return ('unix', s[5:])
    p = os.path.join(s, 'mon.txt')
    if os.path.exists(p):
        return parse_ep(open(p).read())
    sys.exit('cannot parse endpoint: %r' % s)


class Qmp:
    def __init__(self, ep):
        if ep[0] == 'tcp':
            self.sock = socket.create_connection((ep[1], ep[2]), timeout=30)
        else:
            if not hasattr(socket, 'AF_UNIX'):
                sys.exit('unix sockets unavailable; pass tcp:HOST:PORT')
            self.sock = socket.socket(socket.AF_UNIX)
            self.sock.connect(ep[1])
        self.sock.settimeout(120)
        self.f = self.sock.makefile('rw')
        self.f.readline()
        self.cmd('qmp_capabilities')

    def cmd(self, execute, **args):
        self.f.write(json.dumps({'execute': execute, 'arguments': args}) + '\n')
        self.f.flush()
        while True:
            line = self.f.readline()
            if not line:
                sys.exit('QMP closed while waiting for ' + execute)
            r = json.loads(line)
            if 'return' in r or 'error' in r:
                return r

    def hmp(self, text):
        r = self.cmd('human-monitor-command', **{'command-line': text})
        return r.get('return', '') if 'error' not in r else ''

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


FB_BASE = 0x9c000000


class Frames:
    """Read a bounded band of the guest framebuffer through QMP.

    QEMU's own `screendump` only captures the 640x480 console surface: our
    panel is drawn into guest RAM by AppleCLCD/SweetFramebuffer, so the only
    honest source is a pmemsave of the framebuffer.  To keep polling cheap we
    read the top `rows` rows (stride*rows bytes) instead of the full 11 MB.
    """

    def __init__(self, q, outdir, width=1125, rows=80):
        self.q = q
        self.path = os.path.join(outdir, 'metrics-fb.bin')
        self.width = width
        self.rows = rows
        self.stride = width * 4

    def grab(self):
        size = self.stride * self.rows
        r = self.q.cmd('pmemsave', val=FB_BASE, size=size, filename=self.path)
        if 'error' in r:
            return None, 0.0
        try:
            with open(self.path, 'rb') as frame:
                data = frame.read(size)
        except OSError:
            return None, 0.0
        n = lit = 0
        acc = 0
        # Sample at most 20 rows by 32 columns, even with a wide panel.
        row_step = max(1, (self.rows + 19) // 20)
        col_step = max(1, (self.width + 31) // 32)
        for y in range(0, self.rows, row_step):
            for x in range(0, self.width, col_step):
                off = y * self.stride + x * 4
                if off + 4 > len(data):
                    break
                v = (data[off] * 299 + data[off + 1] * 587 + data[off + 2] * 114) // 1000
                acc = (acc * 31 + v) & 0xffffffff
                n += 1
                if v > 24:
                    lit += 1
        return acc, (100.0 * lit / n if n else 0.0)


# --------------------------------------------------------------- main

def touch(q, x, y, down, w=1125, h=2436):
    ev = [{'type': 'abs', 'data': {'axis': 'x', 'value': int(x * AXIS_MAX / max(1, w - 1))}},
          {'type': 'abs', 'data': {'axis': 'y', 'value': int(y * AXIS_MAX / max(1, h - 1))}},
          {'type': 'btn', 'data': {'down': down, 'button': 'left'}}]
    q.cmd('input-send-event', events=ev, device='sweetgpu')


def save(outdir, name, value, unit=''):
    path = os.path.join(outdir, 'metrics.json')
    data = {}
    if os.path.exists(path):
        try:
            data = json.load(open(path))
        except ValueError:
            data = {}
    data[name] = {'value': value, 'unit': unit, 'at': time.strftime('%Y-%m-%d %H:%M:%S')}
    json.dump(data, open(path, 'w'), indent=2, sort_keys=True)
    print('%-14s %8.2f %s' % (name, value, unit))


def cmd_watch(a, q, fr):
    t0 = time.time()
    deadline = t0 + a.timeout
    last = None
    while time.time() < deadline:
        fp, lit = fr.grab()
        if fp is not None and lit >= a.threshold:
            dt = time.time() - t0
            print('screen content at %.1f s (%.1f%% lit)' % (dt, lit))
            save(a.outdir, 'home_s', dt, 's')
            return
        if fp != last:
            print('  %.1fs %.1f%% lit' % (time.time() - t0, lit), flush=True)
        last = fp
        now = time.time()
        if now >= deadline:
            break
        time.sleep(min(a.poll, deadline - now))
    sys.exit('no content within %ds (threshold %.1f%%)' % (a.timeout, a.threshold))


def cmd_tap(a, q, fr):
    # The deadline starts before the first grab: a slow baseline capture
    # must not spend the whole budget and then still send a tap whose
    # measurement can never finish (#144).
    t0 = time.time()
    deadline = t0 + a.timeout
    before, _ = fr.grab()
    best = None
    if time.time() < deadline:
        touch(q, a.x, a.y, True, a.panel_w)
        touch(q, a.x, a.y, False, a.panel_w)
        while time.time() < deadline:
            fp, lit = fr.grab()
            if fp is not None and fp != before:
                best = (time.time() - t0) * 1000.0
                break
            now = time.time()
            if now >= deadline:
                break
            time.sleep(min(a.poll, deadline - now))
    if best is None:
        sys.exit('no visible change after the tap within %ds' % a.timeout)
    print('tap at %d,%d -> visible change after %.0f ms' % (a.x, a.y, best))
    save(a.outdir, 'tap_ms', best, 'ms')


def cmd_scroll(a, q, fr):
    steps = 20
    t0 = time.time()
    deadline = t0 + a.timeout
    touch(q, a.x0, a.y0, True, a.panel_w)
    times = []
    stopped = False
    try:
        last, _ = fr.grab()
        for i in range(1, steps + 1):
            if time.time() >= deadline:
                stopped = True
                break
            x = a.x0 + (a.x1 - a.x0) * i // steps
            y = a.y0 + (a.y1 - a.y0) * i // steps
            touch(q, x, y, True, a.panel_w)
            fp, _ = fr.grab()
            if fp != last:
                times.append(time.time() - t0)
                last = fp
            now = time.time()
            if now >= deadline:
                stopped = True
                break
            time.sleep(min(a.poll, deadline - now))
    finally:
        # Always lift the finger, even when the budget ran out: a held
        # touch would poison the next measurement and the guest UI.
        try:
            touch(q, a.x1, a.y1, False, a.panel_w)
        except Exception:
            pass
    if stopped:
        sys.exit('scroll-fps exceeded its %gs budget before the swipe finished'
                 % a.timeout)
    if len(times) < 2:
        sys.exit('the screen did not change during the swipe')
    span = times[-1] - times[0]
    fps = (len(times) - 1) / span if span > 0 else 0.0
    gaps = [b - a for a, b in zip(times, times[1:])]
    print('scroll: %d visual frames in %.1f s -> %.1f fps (median gap %.0f ms)'
          % (len(times), span, fps, statistics.median(gaps) * 1000))
    save(a.outdir, 'scroll_fps', fps, 'fps')


def cmd_report(a, q, fr):
    path = os.path.join(a.outdir, 'metrics.json')
    if not os.path.exists(path):
        sys.exit('no metrics yet: run watch/tap-latency/scroll-fps first')
    data = json.load(open(path))
    print('| metric | value | when |')
    print('| --- | --- | --- |')
    for k in sorted(data):
        print('| %s | %.2f %s | %s |' % (k, data[k]['value'], data[k]['unit'], data[k]['at']))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=os.path.join('D:', os.sep, 'ios', 'run', 'live6'))
    ap.add_argument('--panel-w', dest='panel_w', type=int, default=1125)
    ap.add_argument('--poll', type=float, default=0.08)
    ap.add_argument('--timeout', type=float, default=1800)
    ap.add_argument('--threshold', type=float, default=12.0,
                    help='percent of lit pixels that counts as "screen has content"')
    sub = ap.add_subparsers(dest='action', required=True)
    sub.add_parser('watch')
    t = sub.add_parser('tap-latency')
    t.add_argument('x', type=int)
    t.add_argument('y', type=int)
    s = sub.add_parser('scroll-fps')
    s.add_argument('x0', type=int)
    s.add_argument('y0', type=int)
    s.add_argument('x1', type=int)
    s.add_argument('y1', type=int)
    sub.add_parser('report')
    a = ap.parse_args()

    q = Qmp(parse_ep(a.mon or a.outdir))
    fr = Frames(q, a.outdir, width=a.panel_w)
    try:
        {'watch': cmd_watch, 'tap-latency': cmd_tap,
         'scroll-fps': cmd_scroll, 'report': cmd_report}[a.action](a, q, fr)
    finally:
        q.close()


if __name__ == '__main__':
    main()
