#!/usr/bin/env python3
"""Tests for tools/sweet-latency.py (the tap-latency tool).

The S1 baseline table and the M0 gate both quote tap latency, and until now
the tool that measures it had no suite at all. These checks pin the
behaviour that matters:

  * endpoint parsing: tcp:, unix: and a bare path;
  * the framebuffer signature: a 128-block luminance grid plus a lit
    fraction, with the status-bar clock band ignored;
  * differs(): several blocks must move (or the lit fraction must jump)
    before a new screen counts — one clock tick does not;
  * tap(): panel pixels map onto the tablet range, down then up, on the
    named device, and a QMP error fails loudly;
  * grab(): the pmemsave bytes come back, and a failed pmemsave fails
    loudly instead of returning a stale frame;
  * the CLI end to end against a fake QMP server over TCP: --probe prints
    the lit fraction and an ASCII map, a tap that changes the screen
    reports ms_to_first_change and exits 0, a tap that changes nothing
    exits 2, --stable 2 filters out a one-frame flicker, and --settle
    reports how long until the screen stops changing.

33 checks. No QEMU is needed: the QMP side is stubbed in-process or served
by a fake server on TCP loopback, so the suite runs on Windows too
(issue #2) — the only AF_UNIX in the tool is the unix: endpoint the
launcher no longer passes on Windows.

Run: python tools/test_sweet_latency.py
"""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-latency.py')

spec = importlib.util.spec_from_file_location('sweet_latency', TOOL)
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

# A small panel keeps the fake frames cheap: stride 640, 179,200 bytes.
W, H = 160, 280
STRIDE = W * 4
DARK = bytes(W * H * 4)
LIT = bytes([0xff]) * (W * H * 4)

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def frame_with(top_bright=False, left_bright=False):
    raw = bytearray(W * H * 4)
    if top_bright:
        for y in range(120):
            raw[y * STRIDE:(y + 1) * STRIDE] = b'\xff' * STRIDE
    if left_bright:
        for y in range(120, H):
            raw[y * STRIDE:y * STRIDE + (W // 2) * 4] = b'\xff' * (W // 2) * 4
    return bytes(raw)


def frame_with_pill(start, width, colour=(128, 128, 128)):
    raw = bytearray(W * H * 4)
    yy = int(H * 0.885)
    for x in range(start, start + width):
        o = yy * STRIDE + x * 4
        raw[o:o + 3] = bytes(colour)
    return bytes(raw)


class StubQmp:
    """Records input-send-event calls; answers pmemsave by writing bytes."""

    def __init__(self, pattern=b'\xff', fail_input=False, fail_pmemsave=False):
        self.pattern = pattern
        self.fail_input = fail_input
        self.fail_pmemsave = fail_pmemsave
        self.events = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cmd(self, c):
        ex = c.get('execute')
        if ex == 'pmemsave':
            if self.fail_pmemsave:
                return {'error': {'class': 'GenericError', 'desc': 'no fb'}}
            with open(c['arguments']['filename'], 'wb') as f:
                f.write(self.pattern * c['arguments']['size'])
            return {'return': {}}
        if ex == 'input-send-event':
            if self.fail_input:
                return {'error': {'class': 'GenericError', 'desc': 'no input'}}
            self.events.append(c['arguments'])
            return {'return': {}}
        return {'return': {}}


class FakeQmpServer(threading.Thread):
    """Minimal QMP on TCP loopback: greeting, capabilities, pmemsave
    writing a scripted frame (or flipping dark->lit on the first tap),
    input-send-event recorded. Accepts connections in a loop, because
    sweet-latency.py opens one short-lived session per grab and per tap."""

    def __init__(self, frames=None, flip_after_tap=False):
        super().__init__(daemon=True)
        self.frames = frames
        self.flip_after_tap = flip_after_tap
        self.flipped = False
        self.grabs = 0
        self.events = []
        self.stop = threading.Event()
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(('127.0.0.1', 0))
        self.srv.settimeout(0.2)
        self.srv.listen(5)
        self.port = self.srv.getsockname()[1]

    def current_frame(self):
        if self.frames is not None:
            i = min(self.grabs, len(self.frames) - 1)
            self.grabs += 1
            return self.frames[i]
        return LIT if self.flipped else DARK

    def serve(self, conn):
        f = conn.makefile('rw')
        f.write(json.dumps({'QMP': {'version': {}, 'capabilities': []}}) + '\n')
        f.flush()
        while True:
            line = f.readline()
            if not line:
                return
            msg = json.loads(line)
            ex = msg.get('execute')
            if ex == 'pmemsave':
                with open(msg['arguments']['filename'], 'wb') as out:
                    out.write(self.current_frame())
                f.write(json.dumps({'return': {}}) + '\n')
            elif ex == 'input-send-event':
                self.events.append(msg['arguments'].get('events', []))
                if self.flip_after_tap:
                    self.flipped = True
                f.write(json.dumps({'return': {}}) + '\n')
            else:
                f.write(json.dumps({'return': {}}) + '\n')
            f.flush()

    def run(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self.serve(conn)
            except OSError:
                pass
            finally:
                conn.close()

    def close(self):
        self.stop.set()
        self.srv.close()


def run_cli(fake, *extra):
    outdir = tempfile.mkdtemp()
    r = subprocess.run([sys.executable, TOOL, '--mon', f'tcp:127.0.0.1:{fake.port}',
                        '--panel', f'{W}x{H}', '--outdir', outdir, *extra],
                       encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60)
    return r, outdir


def main():
    # 1-3: endpoint parsing
    check('parse_endpoint reads tcp:HOST:PORT',
          M.parse_endpoint('tcp:127.0.0.1:4444') == ('127.0.0.1', 4444))
    check('parse_endpoint reads unix:PATH',
          M.parse_endpoint('unix:/tmp/mon.sock') == '/tmp/mon.sock')
    check('parse_endpoint passes a bare path through unchanged',
          M.parse_endpoint('/tmp/mon.sock') == '/tmp/mon.sock')

    # 4-10: the framebuffer signature
    grid, lit = M.signature(DARK, W, H, STRIDE)
    check('a dark framebuffer is 0% lit', lit == 0.0, f'lit={lit}')
    check('a dark framebuffer grids all zeros',
          len(grid) == 128 and all(v == 0 for v in grid))
    grid2, lit2 = M.signature(DARK, W, H, STRIDE)
    check('identical content signatures the same', grid2 == grid and lit2 == lit)
    grid, lit = M.signature(LIT, W, H, STRIDE)
    check('a lit framebuffer is 100% lit', lit == 100.0, f'lit={lit}')
    check('a lit framebuffer grids all 255',
          len(grid) == 128 and all(v == 255 for v in grid))
    grid, lit = M.signature(frame_with(top_bright=True), W, H, STRIDE)
    check('the status-bar band is ignored (bright clock, dark screen)',
          lit == 0.0 and all(v == 0 for v in grid), f'lit={lit}')
    grid, lit = M.signature(frame_with(left_bright=True), W, H, STRIDE)
    check('a half-lit screen grids bright left, dark right, lit 50%',
          grid[0] == 255 and grid[7] == 0 and lit == 50.0,
          f'grid[0]={grid[0]} grid[7]={grid[7]} lit={lit}')
    # A dim wallpaper sets a small nonzero value in every byte. The old
    # "any channel set" test called that 100 % lit (run 47621812614), so
    # the home band could never be measured on the dark theme.
    dim = bytes([6, 5, 5, 0xFF]) * (W * H)
    _grid, lit = M.signature(dim, W, H, STRIDE)
    check('a dim wallpaper is not 100% lit', lit == 0.0, f'lit={lit}')

    # 10a-10d: lock-screen detection. The lock screen's centred Emergency
    # pill must not pass as the home screen (the "iPhone Unavailable" bug).
    check('a centred grey pill is the lock screen',
          M.lock_screen(frame_with_pill(60, 40), W, H, STRIDE) == 1)
    check('a full-width grey bar is not the lock screen',
          M.lock_screen(frame_with_pill(0, W), W, H, STRIDE) == 0)
    check('a dark frame is not the lock screen',
          M.lock_screen(DARK, W, H, STRIDE) == 0)
    check('a saturated centred pill is not the grey Emergency pill',
          M.lock_screen(frame_with_pill(60, 40, colour=(0, 0, 255)),
                        W, H, STRIDE) == 0)

    # 11-15: differs() needs several blocks or a lit jump
    a = (bytes([10] * 128), 50.0)
    check('differs says no for identical signatures', M.differs(a, a) is False)
    moved4 = (bytes([10] * 124 + [28] * 4), 50.0)
    check('differs says yes when 4 blocks move by the threshold',
          M.differs(a, moved4) is True)
    moved3 = (bytes([10] * 125 + [28] * 3), 50.0)
    check('differs says no when only 3 blocks move',
          M.differs(a, moved3) is False)
    check('differs says yes on a lit-fraction jump alone',
          M.differs(a, (bytes([10] * 128), 51.0)) is True)
    small = (bytes([15] * 10 + [10] * 118), 50.0)
    check('differs says no when blocks move less than the threshold',
          M.differs(a, small) is False)

    # 16-19: tap() against a stubbed QMP session
    real_qmp = M.Qmp
    try:
        stub = StubQmp()
        M.Qmp = lambda ep, timeout=10: stub
        M.tap(('127.0.0.1', 4444), 562, 1218, 1125, 2436)
        x0 = int(562 * M.AXIS_MAX / 1124)
        y0 = int(1218 * M.AXIS_MAX / 2435)
        down, up = stub.events
        check('tap scales panel pixels onto the tablet range',
              down['events'][0]['data']['value'] == x0
              and down['events'][1]['data']['value'] == y0,
              f'x={down["events"][0]["data"]["value"]} want {x0}')
        check('tap sends down then up on device sweetgpu',
              down['events'][2]['data']['down'] is True
              and up['events'][0]['data']['down'] is False
              and down.get('device') == 'sweetgpu'
              and len(stub.events) == 2)
        stub2 = StubQmp()
        M.Qmp = lambda ep, timeout=10: stub2
        M.tap(('127.0.0.1', 4444), 10, 10, 1125, 2436, device=None)
        check('tap with no device sends no device key',
              all('device' not in e for e in stub2.events))
        stub3 = StubQmp(fail_input=True)
        M.Qmp = lambda ep, timeout=10: stub3
        try:
            M.tap(('127.0.0.1', 4444), 10, 10, 1125, 2436)
            check('tap fails loudly when QMP refuses the event', False)
        except SystemExit:
            check('tap fails loudly when QMP refuses the event', True)
    finally:
        M.Qmp = real_qmp

    # 20-21: grab() against a stubbed QMP session
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, 'frame.bin')
    stub = StubQmp(pattern=b'\xab')
    M.Qmp = lambda ep, timeout=10: stub
    try:
        data = M.grab(('127.0.0.1', 4444), path, size=64)
        check('grab returns the pmemsave bytes',
              data == b'\xab' * 64, f'len={len(data)}')
    finally:
        M.Qmp = real_qmp
    stub = StubQmp(fail_pmemsave=True)
    M.Qmp = lambda ep, timeout=10: stub
    try:
        try:
            M.grab(('127.0.0.1', 4444), path, size=64)
            check('grab fails loudly on a pmemsave error', False)
        except SystemExit:
            check('grab fails loudly on a pmemsave error', True)
    finally:
        M.Qmp = real_qmp

    # 22: --help exits 0 before any QMP connection is attempted
    r = subprocess.run([sys.executable, TOOL, '--help'],
                       encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60)
    check('--help exits 0 without a guest', r.returncode == 0)

    # 23: --probe prints the lit fraction and an ASCII map
    fake = FakeQmpServer(frames=[LIT])
    fake.start()
    try:
        r, _ = run_cli(fake, '--probe')
        check('--probe prints lit 100% and an ASCII map',
              r.returncode == 0 and 'lit 100.0%' in r.stdout
              and 'probe|' in r.stdout and '@' in r.stdout,
              f'rc={r.returncode} {r.stdout.splitlines()[:1]}')
    finally:
        fake.close()

    # 24: a tap that changes the screen reports the latency and exits 0
    fake = FakeQmpServer(flip_after_tap=True)
    fake.start()
    try:
        r, _ = run_cli(fake, '--tap', '80,140', '--label', 'Settings',
                       '--timeout', '5', '--interval', '0.02')
        data = json.loads(r.stdout) if r.returncode == 0 else {}
        check('CLI tap that changes the screen exits 0 with a latency',
              r.returncode == 0 and data.get('changed') is True
              and isinstance(data.get('ms_to_first_change'), int)
              and data.get('lit_after') == 100.0,
              f'rc={r.returncode} {r.stdout.strip()[:120]}')
    finally:
        fake.close()

    # 25: a tap that changes nothing exits 2 with changed false
    fake = FakeQmpServer(frames=[DARK])
    fake.start()
    try:
        r, _ = run_cli(fake, '--tap', '80,140', '--timeout', '0.5',
                       '--interval', '0.02')
        data = json.loads(r.stdout) if r.stdout.strip() else {}
        check('CLI tap that changes nothing exits 2',
              r.returncode == 2 and data.get('changed') is False
              and data.get('ms_to_first_change') is None,
              f'rc={r.returncode} {r.stdout.strip()[:120]}')
    finally:
        fake.close()

    # 26: --stable 2 filters out a one-frame flicker
    fake = FakeQmpServer(frames=[DARK, LIT, DARK])
    fake.start()
    try:
        r, _ = run_cli(fake, '--tap', '80,140', '--timeout', '0.5',
                       '--interval', '0.02', '--stable', '2')
        data = json.loads(r.stdout) if r.stdout.strip() else {}
        check('--stable 2 ignores a one-frame flicker',
              r.returncode == 2 and data.get('changed') is False,
              f'rc={r.returncode} {r.stdout.strip()[:120]}')
    finally:
        fake.close()

    # 27: --settle reports how long until the screen stops changing
    fake = FakeQmpServer(flip_after_tap=True)
    fake.start()
    try:
        r, _ = run_cli(fake, '--tap', '80,140', '--timeout', '5',
                       '--interval', '0.02', '--settle', '0.3')
        data = json.loads(r.stdout) if r.returncode == 0 else {}
        check('--settle reports ms_to_settled after the screen stops',
              r.returncode == 0 and data.get('ms_to_settled') is not None
              and data['ms_to_settled'] >= 250
              and data['ms_to_settled'] >= (data.get('ms_to_first_change') or 0),
              f'rc={r.returncode} {r.stdout.strip()[:120]}')
    finally:
        fake.close()

    # --tap is required unless --probe is given
    r = subprocess.run([sys.executable, TOOL, '--mon', 'tcp:127.0.0.1:1',
                        '--panel', f'{W}x{H}', '--outdir', tempfile.mkdtemp()],
                       encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60)
    check('no --tap and no --probe exits non-zero without a guest',
          r.returncode != 0, f'rc={r.returncode}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
