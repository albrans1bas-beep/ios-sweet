#!/usr/bin/env python3
"""Tests for tools/sweet-metrics.py (the W9 measurement tool).

The metric gate and the rootfs smoke step both trust what this tool writes
into metrics.json, and until now it had no suite at all. These checks pin
the behaviour that matters:

  * endpoint parsing: tcp:, unix: and the mon.txt file the launcher writes;
  * touch events: panel pixels map onto the tablet range, down then up;
  * the framebuffer fingerprint: identical content hashes the same, changed
    content hashes differently, the lit fraction is 0% dark / 100% lit;
  * save(): metrics.json merges across calls and a corrupt file resets
    instead of crashing the run;
  * the four subcommands against stubbed QMP/frames: watch finds content,
    tap-latency measures the change, scroll-fps counts visual frames,
    report prints the table — and each one fails loudly when nothing
    changes instead of recording a number it never measured;
  * the CLI end to end: `watch` against a fake QMP server over TCP.

No QEMU is needed: the QMP side is stubbed in-process or served by a fake
server on TCP loopback, so the suite runs on Windows too (issue #2) — the
only AF_UNIX in the tool is the unix: endpoint the launcher no longer
passes on Windows.

Run: python tools/test_sweet_metrics.py
"""
import argparse
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-metrics.py')

spec = importlib.util.spec_from_file_location('sweet_metrics', TOOL)
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


class StubQmp:
    """Records input-send-event calls; answers pmemsave by writing bytes."""

    def __init__(self, pattern=b'\xff', fail_pmemsave=False):
        self.pattern = pattern
        self.fail_pmemsave = fail_pmemsave
        self.events = []

    def cmd(self, execute, **args):
        if execute == 'pmemsave':
            if self.fail_pmemsave:
                return {'error': {'class': 'GenericError', 'desc': 'no fb'}}
            with open(args['filename'], 'wb') as f:
                f.write(self.pattern * args['size'])
            return {'return': {}}
        if execute == 'input-send-event':
            self.events.append(args['events'])
            return {'return': {}}
        return {'return': {}}


class ScriptedFrames:
    """Frames whose grab() returns a script, then repeats the last frame."""

    def __init__(self, script):
        self.script = list(script)
        self.i = 0

    def grab(self):
        if self.i < len(self.script):
            out = self.script[self.i]
            self.i += 1
        else:
            out = self.script[-1]
        return out


class CountingFrames:
    """Frames whose fingerprint changes on every grab (a live screen)."""

    def __init__(self):
        self.n = 0

    def grab(self):
        self.n += 1
        return (self.n, 50.0)


class StillFrames:
    """Frames that never change (a hung guest)."""

    def grab(self):
        return (7, 0.0)


def ns(**kw):
    a = argparse.Namespace(outdir=kw.pop('outdir'), timeout=kw.pop('timeout', 5),
                           poll=kw.pop('poll', 0.001), threshold=kw.pop('threshold', 12.0))
    a.deadline = time.monotonic() + a.timeout
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def main():
    # 1-4: endpoint parsing
    check('parse_ep reads tcp:HOST:PORT',
          M.parse_ep('tcp:127.0.0.1:4444') == ('tcp', '127.0.0.1', 4444))
    check('parse_ep reads unix:PATH',
          M.parse_ep('unix:/tmp/mon.sock') == ('unix', '/tmp/mon.sock'))
    tmp = tempfile.mkdtemp()
    with open(os.path.join(tmp, 'mon.txt'), 'w') as f:
        f.write('tcp:127.0.0.1:9999\n')
    check('parse_ep reads the mon.txt file the launcher writes',
          M.parse_ep(tmp) == ('tcp', '127.0.0.1', 9999))
    try:
        M.parse_ep('not-an-endpoint')
        check('parse_ep refuses garbage instead of guessing', False)
    except SystemExit:
        check('parse_ep refuses garbage instead of guessing', True)

    # 5-7: touch events map panel pixels onto the tablet range
    q = StubQmp()
    M.touch(q, 562, 2380, True)
    M.touch(q, 562, 2380, False)
    x0 = int(562 * M.AXIS_MAX / 1124)
    y0 = int(2380 * M.AXIS_MAX / 2435)
    ev = q.events[0]
    check('touch scales x onto the tablet range',
          ev[0]['data']['value'] == x0, f'got {ev[0]["data"]["value"]} want {x0}')
    check('touch scales y onto the tablet range',
          ev[1]['data']['value'] == y0, f'got {ev[1]["data"]["value"]} want {y0}')
    check('touch sends down then up on device sweetgpu',
          q.events[0][2]['data']['down'] is True
          and q.events[1][2]['data']['down'] is False
          and all(e[0]['type'] == 'abs' for e in q.events)
          and len(q.events) == 2)

    # 8-12: the framebuffer fingerprint and lit fraction
    outdir = tempfile.mkdtemp()
    dark = M.Frames(StubQmp(pattern=b'\x00'), outdir, width=4, rows=80)
    fp1, lit1 = dark.grab()
    fp2, lit2 = dark.grab()
    check('a dark framebuffer is 0% lit', lit1 == 0.0, f'lit={lit1}')
    check('identical content hashes the same', fp1 == fp2, f'{fp1} vs {fp2}')
    lit = M.Frames(StubQmp(pattern=b'\xff'), outdir, width=4, rows=80)
    fp3, lit3 = lit.grab()
    check('a lit framebuffer is 100% lit', lit3 == 100.0, f'lit={lit3}')
    check('changed content hashes differently', fp3 != fp1)
    broken = M.Frames(StubQmp(fail_pmemsave=True), outdir, width=4, rows=80)
    check('a failed pmemsave returns no frame instead of a stale one',
          broken.grab() == (None, 0.0))

    # 13-14: save() merges and survives a corrupt metrics.json
    outdir = tempfile.mkdtemp()
    M.save(outdir, 'home_s', 12.5, 's')
    M.save(outdir, 'tap_ms', 9700.0, 'ms')
    data = json.load(open(os.path.join(outdir, 'metrics.json')))
    check('save() merges metrics across calls',
          data['home_s']['value'] == 12.5 and data['tap_ms']['value'] == 9700.0)
    with open(os.path.join(outdir, 'metrics.json'), 'w') as f:
        f.write('{not json')
    M.save(outdir, 'home_s', 9.0, 's')
    data = json.load(open(os.path.join(outdir, 'metrics.json')))
    check('save() resets a corrupt metrics.json instead of crashing',
          data == {'home_s': {'value': 9.0, 'unit': 's', 'at': data['home_s']['at']}})

    # 15-16: report prints the table, and fails with no metrics
    outdir = tempfile.mkdtemp()
    try:
        M.cmd_report(ns(outdir=outdir), None, None)
        check('report with no metrics exits instead of printing an empty table', False)
    except SystemExit:
        check('report with no metrics exits instead of printing an empty table', True)
    M.save(outdir, 'home_s', 12.5, 's')
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        M.cmd_report(ns(outdir=outdir), None, None)
    check('report prints the saved metric as a table row',
          '| home_s | 12.50 s |' in buf.getvalue(), buf.getvalue().strip().splitlines()[-1])

    # 17-18: watch finds content, and times out on a dark screen
    outdir = tempfile.mkdtemp()
    M.cmd_watch(ns(outdir=outdir, timeout=5, threshold=12.0, poll=0.001),
                None, ScriptedFrames([(1, 0.0), (2, 60.0)]))
    data = json.load(open(os.path.join(outdir, 'metrics.json')))
    check('watch records home_s when the screen gets content',
          'home_s' in data and data['home_s']['value'] >= 0)
    outdir = tempfile.mkdtemp()
    try:
        M.cmd_watch(ns(outdir=outdir, timeout=0.05, threshold=12.0, poll=0.001),
                    None, StillFrames())
        check('watch times out on a screen that never lights up', False)
    except TimeoutError:
        check('watch times out on a screen that never lights up', True)

    # 19-20: tap-latency measures the change, and fails when nothing changes
    outdir = tempfile.mkdtemp()
    M.cmd_tap(ns(outdir=outdir, x=562, y=400, panel_w=1125, timeout=5, poll=0.001),
              StubQmp(), ScriptedFrames([(1, 0.0), (2, 60.0)]))
    data = json.load(open(os.path.join(outdir, 'metrics.json')))
    check('tap-latency records tap_ms when the screen changes after the tap',
          'tap_ms' in data and data['tap_ms']['value'] >= 0)
    try:
        M.cmd_tap(ns(outdir=tempfile.mkdtemp(), x=562, y=400, panel_w=1125,
                    timeout=0.05, poll=0.001), StubQmp(), StillFrames())
        check('tap-latency fails when the tap changes nothing', False)
    except TimeoutError:
        check('tap-latency fails when the tap changes nothing', True)

    # 21-22: scroll-fps counts visual frames, and fails on a still screen
    outdir = tempfile.mkdtemp()
    M.cmd_scroll(ns(outdir=outdir, x0=562, y0=1800, x1=562, y1=600,
                    panel_w=1125, timeout=5, poll=0.001),
                 StubQmp(), CountingFrames())
    data = json.load(open(os.path.join(outdir, 'metrics.json')))
    check('scroll-fps records a frame rate while the screen moves',
          'scroll_fps' in data and data['scroll_fps']['value'] > 0)
    try:
        M.cmd_scroll(ns(outdir=tempfile.mkdtemp(), x0=562, y0=1800, x1=562, y1=600,
                       panel_w=1125, timeout=5, poll=0.001),
                     StubQmp(), StillFrames())
        check('scroll-fps fails when the swipe changes nothing', False)
    except SystemExit:
        check('scroll-fps fails when the swipe changes nothing', True)

    # 23: --help exits 0 before any QMP connection is attempted
    r = subprocess.run([sys.executable, TOOL, '--help'],
                       encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60)
    check('--help exits 0 without a guest', r.returncode == 0)

    # 24: CLI end to end — `watch` against a fake QMP server over TCP
    fake = FakeQmpServer()
    fake.start()
    outdir = tempfile.mkdtemp()
    try:
        r = subprocess.run([sys.executable, TOOL, '--mon', f'tcp:127.0.0.1:{fake.port}',
                            '--outdir', outdir, '--poll', '0.01', '--timeout', '5',
                            'watch'], encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60)
        data = json.load(open(os.path.join(outdir, 'metrics.json'))) if r.returncode == 0 else {}
        check('CLI watch against a fake QMP server records home_s',
              r.returncode == 0 and 'home_s' in data,
              f'rc={r.returncode} {r.stderr.strip()[:80]}')
    finally:
        fake.close()

    for action, coords in [('scroll-fps', ['1', '2', '3', '4']),
                           ('tap-latency', ['1', '2'])]:
        check_stalled_monitor(action, coords, 'capture')
    check_stalled_monitor('watch', [], 'greeting')
    check_tap_timing()
    check_tap_baseline()
    check_slow_scroll()
    check_scroll_release()
    check_scroll_captures()
    check_slow_lookup()

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


def check_slow_lookup():
    release = threading.Event()

    def resolve(*args, **kwargs):
        release.wait(5)
        return []

    try:
        with patch.object(socket, 'getaddrinfo', resolve):
            start = time.monotonic()
            try:
                M.connect(('tcp', 'test.invalid', 1), start + 0.1)
                timed_out = False
            except TimeoutError:
                timed_out = True
            check('a stalled hostname lookup respects the connection budget',
                  timed_out and time.monotonic() - start < 2)
    finally:
        release.set()


def check_stalled_monitor(action, coords, stall):
    # Keep the connection open until the client closes it. A stalled capture
    # must still allow a best-effort button-up without waiting for its reply.
    with socket.socket() as server, tempfile.TemporaryDirectory() as outdir:
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        server.settimeout(5)
        buttons = []
        closed = threading.Event()

        def serve():
            conn, _ = server.accept()
            with conn, conn.makefile('rb') as stream:
                conn.settimeout(5)
                if stall != 'greeting':
                    conn.sendall(b'{"QMP":{}}\n')
                for line in stream:
                    msg = json.loads(line)
                    if msg['execute'] == 'pmemsave':
                        conn.sendall(b'{"partial":')
                        continue
                    if msg['execute'] == 'input-send-event':
                        down = msg['arguments']['events'][-1]['data']['down']
                        buttons.append(down)
                        if not down:
                            continue
                    conn.sendall(b'{"return":{}}\n')
                closed.set()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        port = server.getsockname()[1]
        args = [TOOL, '--mon', f'tcp:127.0.0.1:{port}', '--outdir', outdir,
                '--timeout', '0.25', action, *coords]
        start = time.monotonic()
        with patch.object(sys, 'argv', args):
            try:
                M.main()
                error = ''
            except SystemExit as exc:
                error = str(exc)
        elapsed = time.monotonic() - start
        thread.join(timeout=2)
        check(f'{action} times out on stalled {stall} and closes the socket',
              'timed out' in error and elapsed < 2 and closed.is_set()
              and not os.path.exists(os.path.join(outdir, 'metrics.json')),
              f'{elapsed:.3f}s {error}')
        if stall == 'capture':
            expected = [True, False] if action == 'scroll-fps' else []
            check(f'{action} leaves no touch held after stalled capture', buttons == expected)


def check_tap_timing():
    # Simulate time spent inside grabs as well as time between polls.
    for label, baseline, response, changed, expected_ms in (
            ('baseline excluded from latency', 5, 0.010, True, 10),
            ('late changed frame rejected', 5, 125, True, None),
            ('expired baseline prevents input', 130, 0, True, None),
            ('unchanged screen stops at deadline', 10, 10, False, None)):
        now = 0.0
        grabs = 0
        q = StubQmp()

        def advance(seconds):
            nonlocal now
            now += seconds

        def grab():
            nonlocal grabs
            advance(baseline if grabs == 0 else response)
            grabs += 1
            return (int(changed and grabs > 1), 50.0)

        with tempfile.TemporaryDirectory() as outdir, patch.object(M.time, 'monotonic', lambda: now), \
                patch.object(M.time, 'sleep', advance), patch.object(M, 'Frames') as frames:
            frames.return_value.grab.side_effect = grab
            timed_out = False
            try:
                M.cmd_tap(ns(outdir=outdir, x=1, y=2, panel_w=1125, timeout=120),
                          q, frames.return_value)
            except TimeoutError:
                timed_out = True
            path = os.path.join(outdir, 'metrics.json')
            if expected_ms is None:
                ok = timed_out and not os.path.exists(path) and now <= 130
            else:
                with open(path) as metrics:
                    value = json.load(metrics)['tap_ms']['value']
                ok = not timed_out and abs(value - expected_ms) < 0.001
            buttons = [events[-1]['data']['down'] for events in q.events]
            check('tap-latency: ' + label, ok and buttons == ([] if baseline >= 120 else [True, False]))


def check_tap_baseline():
    for reject_baseline in (True, False):
        q = StubQmp(pattern=b'\x00', fail_pmemsave=reject_baseline)
        now = 0.0
        captures = 0
        reply = q.cmd

        def capture(execute, **args):
            nonlocal now, captures
            if execute == 'pmemsave':
                now += 0.010
                captures += 1
                q.fail_pmemsave = reject_baseline and captures == 1
                if not reject_baseline and q.events:
                    q.pattern = b'\xff'
            return reply(execute, **args)

        with tempfile.TemporaryDirectory() as outdir, patch.object(M.time, 'monotonic', lambda: now), \
                patch.object(q, 'cmd', capture):
            frames = M.Frames(q, outdir, width=8, rows=8)
            error = None
            try:
                M.cmd_tap(ns(outdir=outdir, x=1, y=2, panel_w=8, poll=0.08, timeout=120),
                          q, frames)
            except SystemExit as exc:
                error = str(exc)
            path = os.path.join(outdir, 'metrics.json')
            value = None
            if os.path.exists(path):
                with open(path) as metrics:
                    value = json.load(metrics)['tap_ms']['value']
            buttons = [events[-1]['data']['down'] for events in q.events]
            if reject_baseline:
                check('tap-latency aborts without input or a metric after a rejected baseline',
                      error == 'tap-latency could not capture a pre-tap frame'
                      and not buttons and value is None and captures == 1,
                      f'{error=}, {buttons=}, tap_ms={value}')
            else:
                check('tap-latency measures a changed frame from input after a valid baseline',
                      error is None and buttons == [True, False] and captures == 2
                      and value is not None and abs(value - 10) < 0.001)


def check_scroll_captures():
    # One baseline and twenty move captures. None rejects that pmemsave.
    for label, pixels, expected in (
            ('stationary across a failed capture', [0, None] + [0] * 19, None),
            ('first valid capture establishes the baseline', [None, 0] + [1] * 19, None),
            ('changes across a gap retain elapsed time', [0, 1, None] + [2] * 18, 6.25),
            ('each valid move changes', range(21), 12.5)):
        q = StubQmp()
        captures = iter(pixels)
        clock = 0.0

        def advance(seconds):
            nonlocal clock
            clock += seconds

        with tempfile.TemporaryDirectory() as outdir, patch.object(M.time, 'monotonic', lambda: clock), \
                patch.object(M.time, 'sleep', advance):
            frames = M.Frames(q, outdir, width=8, rows=8)
            grab = frames.grab

            def capture():
                pixel = next(captures)
                q.fail_pmemsave = pixel is None
                if pixel is not None:
                    q.pattern = bytes([pixel])
                return grab()

            error = None
            with patch.object(frames, 'grab', capture):
                try:
                    M.cmd_scroll(ns(outdir=outdir, x0=1, y0=2, x1=3, y1=4,
                                    panel_w=8, poll=0.08, timeout=120), q, frames)
                except SystemExit as exc:
                    error = str(exc)
            path = os.path.join(outdir, 'metrics.json')
            if expected is None:
                ok = error == 'the screen did not change during the swipe' and not os.path.exists(path)
            else:
                fps = None
                if os.path.exists(path):
                    with open(path) as metrics:
                        fps = json.load(metrics)['scroll_fps']['value']
                ok = error is None and fps is not None and abs(fps - expected) < 0.001
            check('scroll-fps: ' + label, ok and not list(captures)
                  and q.events[-1][-1]['data']['down'] is False)


def check_scroll_release():
    for outcome in ('accepted', 'rejected', 'timeout'):
        clock = 0.0
        buttons = []

        def advance(seconds):
            nonlocal clock
            clock += seconds

        def input_reply(execute, events, device):
            assert execute == 'input-send-event' and device == 'sweetgpu'
            buttons.append(events[-1]['data']['down'])
            if not buttons[-1]:
                if outcome == 'timeout':
                    raise TimeoutError
                if outcome == 'rejected':
                    return {'error': {'class': 'GenericError', 'desc': 'release rejected'}}
            return {'return': {}}

        with tempfile.TemporaryDirectory() as outdir, patch.object(M, 'Qmp') as connect, \
                patch.object(M, 'Frames', return_value=CountingFrames()), \
                patch.object(M.time, 'monotonic', lambda: clock), patch.object(M.time, 'sleep', advance), \
                patch.object(sys, 'argv', [TOOL, '--mon', 'tcp:localhost:42', '--outdir', outdir,
                                          '--poll', '0.08', 'scroll-fps', '1', '2', '3', '4']):
            q = connect.return_value
            q.cmd.side_effect = input_reply
            error = None
            try:
                M.main()
            except SystemExit as exc:
                error = str(exc)
            path = os.path.join(outdir, 'metrics.json')
            if outcome == 'accepted':
                with open(path) as metrics:
                    fps = json.load(metrics)['scroll_fps']['value']
                ok = error is None and abs(fps - 12.5) < 0.001 and not q.release_touch.called
            else:
                diagnostic = 'release rejected' if outcome == 'rejected' else 'timed out'
                ok = diagnostic in (error or '') and not os.path.exists(path) and q.release_touch.call_count == 1
            check('scroll-fps button-up ' + outcome,
                  ok and buttons == [True] * 21 + [False] and q.close.call_count == 1)


def check_slow_scroll():
    clock = 0.0
    frames = CountingFrames()

    def advance(seconds):
        nonlocal clock
        clock += seconds

    def grab():
        advance(10)
        return frames.grab()

    with tempfile.TemporaryDirectory() as outdir, patch.object(M.time, 'monotonic', lambda: clock), \
            patch.object(M.time, 'sleep', advance):
        with patch.object(M, 'Frames') as make_frames, patch.object(M, 'Qmp') as make_qmp, \
                patch.object(sys, 'argv', [TOOL, '--mon', 'tcp:localhost:42',
                             '--outdir', outdir, '--timeout', '120', 'scroll-fps',
                             '562', '1800', '562', '600']):
            make_frames.return_value.grab.side_effect = grab
            try:
                M.main()
                error = ''
            except SystemExit as exc:
                error = str(exc)
            check('slow changing captures cannot publish a successful late scroll metric',
                  'timed out' in error and frames.n == 12 and clock < 121
                  and make_qmp.return_value.close.call_count == 1
                  and not os.path.exists(os.path.join(outdir, 'metrics.json')))


class FakeQmpServer(threading.Thread):
    """Minimal QMP: greeting, capabilities, pmemsave writing a lit frame."""

    def __init__(self):
        super().__init__(daemon=True)
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]

    def run(self):
        try:
            conn, _ = self.srv.accept()
        except OSError:
            return
        f = conn.makefile('rw')
        f.write(json.dumps({'QMP': {'version': {}, 'capabilities': []}}) + '\n')
        f.flush()
        while True:
            line = f.readline()
            if not line:
                return
            msg = json.loads(line)
            ex = msg.get('execute')
            if ex == 'qmp_capabilities':
                f.write(json.dumps({'return': {}}) + '\n')
            elif ex == 'pmemsave':
                args = msg['arguments']
                with open(args['filename'], 'wb') as out:
                    out.write(b'\xff' * args['size'])
                f.write(json.dumps({'return': {}}) + '\n')
            else:
                f.write(json.dumps({'return': {}}) + '\n')
            f.flush()

    def close(self):
        self.srv.close()


if __name__ == '__main__':
    sys.exit(main())
