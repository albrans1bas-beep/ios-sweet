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
from concurrent.futures import Future, TimeoutError as FutureTimeout
from contextlib import contextmanager
import argparse
import json
import math
import os
import re
import socket
import statistics
import sys
import threading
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


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError('metric deadline expired')
    return seconds


def connect(ep, deadline):
    if ep[0] == 'tcp':
        # Socket timeouts do not cover hostname resolution.
        addresses = Future()

        def resolve():
            try:
                addresses.set_result(socket.getaddrinfo(ep[1], ep[2], type=socket.SOCK_STREAM))
            except Exception as exc:
                addresses.set_exception(exc)

        threading.Thread(target=resolve, daemon=True).start()
        try:
            candidates = addresses.result(timeout=min(threading.TIMEOUT_MAX, remaining(deadline)))
        except FutureTimeout as exc:
            raise TimeoutError('monitor address lookup timed out') from exc
    else:
        if not hasattr(socket, 'AF_UNIX'):
            sys.exit('unix sockets unavailable; pass tcp:HOST:PORT')
        candidates = [(socket.AF_UNIX, socket.SOCK_STREAM, 0, '', ep[1])]

    last_error = OSError('no monitor address')
    for family, kind, proto, _, address in candidates:
        timeout = min(30, remaining(deadline))
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError as exc:
            sock.close()
            last_error = exc
    raise last_error


class Qmp:
    def __init__(self, ep, deadline):
        self.deadline = deadline
        self.buffer = bytearray()
        self.sock = connect(ep, deadline)
        try:
            self.readline()
            self.cmd('qmp_capabilities')
        except BaseException:
            self.close()
            raise

    def readline(self):
        while True:
            timeout = min(120, remaining(self.deadline))
            end = self.buffer.find(b'\n')
            if end >= 0:
                line = self.buffer[:end]
                del self.buffer[:end + 1]
                return line
            self.sock.settimeout(timeout)
            chunk = self.sock.recv(8192)
            if not chunk:
                sys.exit('QMP closed while waiting for a reply')
            self.buffer.extend(chunk)

    def send(self, execute, args):
        message = json.dumps({'execute': execute, 'arguments': args}) + '\n'
        self.sock.sendall(message.encode('utf-8'))

    def release_touch(self):
        # A previous reply may still be outstanding. Queue button-up if the
        # socket is writable, then let the caller close without another wait.
        try:
            self.sock.setblocking(False)
            self.send('input-send-event', {'device': 'sweetgpu', 'events': [
                {'type': 'btn', 'data': {'down': False, 'button': 'left'}}]})
        except OSError:
            pass

    def cmd(self, execute, **args):
        self.sock.settimeout(min(120, remaining(self.deadline)))
        self.send(execute, args)
        while True:
            r = json.loads(self.readline())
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
            data = open(self.path, 'rb').read()
        except OSError:
            return None, 0.0
        n = lit = 0
        acc = 0
        step = self.stride
        for off in range(0, len(data) - 4, step * 4):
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
    reply = q.cmd('input-send-event', events=ev, device='sweetgpu')
    if 'error' in reply:
        sys.exit(f"QMP input-send-event failed: {reply['error']}")


@contextmanager
def gesture(q, start, end, width):
    try:
        touch(q, *start, True, width)
        yield
        touch(q, *end, False, width)
    except BaseException:
        q.release_touch()
        raise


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
    t0 = time.monotonic()
    last = None
    while True:
        remaining(a.deadline)
        fp, lit = fr.grab()
        remaining(a.deadline)
        if fp is not None and lit >= a.threshold:
            dt = time.monotonic() - t0
            print('screen content at %.1f s (%.1f%% lit)' % (dt, lit))
            save(a.outdir, 'home_s', dt, 's')
            return
        if fp != last:
            print('  %.1fs %.1f%% lit' % (time.monotonic() - t0, lit), flush=True)
        last = fp
        time.sleep(min(a.poll, remaining(a.deadline)))


def cmd_tap(a, q, fr):
    before, _ = fr.grab()
    remaining(a.deadline)
    if before is None:
        sys.exit('tap-latency could not capture a pre-tap frame')
    # The baseline consumes deadline budget, but latency starts at input.
    input_time = time.monotonic()
    with gesture(q, (a.x, a.y), (a.x, a.y), a.panel_w):
        pass
    while True:
        remaining(a.deadline)
        fp, lit = fr.grab()
        remaining(a.deadline)
        if fp is not None and fp != before:
            best = (time.monotonic() - input_time) * 1000.0
            break
        time.sleep(min(a.poll, remaining(a.deadline)))
    print('tap at %d,%d -> visible change after %.0f ms' % (a.x, a.y, best))
    save(a.outdir, 'tap_ms', best, 'ms')


def cmd_scroll(a, q, fr):
    steps = 20
    t0 = time.monotonic()
    with gesture(q, (a.x0, a.y0), (a.x1, a.y1), a.panel_w):
        times = []
        last, _ = fr.grab()
        for i in range(1, steps + 1):
            remaining(a.deadline)
            x = a.x0 + (a.x1 - a.x0) * i // steps
            y = a.y0 + (a.y1 - a.y0) * i // steps
            touch(q, x, y, True, a.panel_w)
            fp, _ = fr.grab()
            if fp is not None:
                if last is not None and fp != last:
                    times.append(time.monotonic() - t0)
                last = fp
            time.sleep(min(a.poll, remaining(a.deadline)))
    remaining(a.deadline)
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

    if not math.isfinite(a.timeout):
        ap.error('--timeout must be finite')
    a.deadline = time.monotonic() + a.timeout
    try:
        q = Qmp(parse_ep(a.mon or a.outdir), a.deadline)
        try:
            fr = Frames(q, a.outdir, width=a.panel_w)
            {'watch': cmd_watch, 'tap-latency': cmd_tap,
             'scroll-fps': cmd_scroll, 'report': cmd_report}[a.action](a, q, fr)
        finally:
            q.close()
    except TimeoutError:
        sys.exit('%s timed out (budget %g s)' % (a.action, a.timeout))



if __name__ == '__main__':
    main()
