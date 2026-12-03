#!/usr/bin/env python3
"""Tests for tools/_ringprobe.py (W7 kernel ring dump, the probe half).

sweetlog-extract.py reconstructs the ring after the run, but _ringprobe.py
is what pulls the ring out of the live guest over QMP in the first place —
and until now it had no suite at all: its own PROGRESS line credited the
sweetlog-extract suite, which never touches this file. These checks pin
the behaviour that matters:

  * counts: execSB / crashSB / displayOn / hid from a scripted ring, an
    all-NUL ring, trailing NUL padding, and non-UTF-8 bytes;
  * the QMP exchange: greeting consumed, qmp_capabilities first, pmemsave
    with the ring address 0xb1c525f8, size 0x200000, into OUT/ring-mon.bin;
  * loud failure: no args / wrong arg count prints usage and exits 2
    instead of an IndexError traceback; a refused connection, a server
    that closes at once, a pmemsave error, or a missing out dir prints
    PROBE-FAIL and exits 1 — and a pmemsave error never reports a stale
    ring-mon.bin left over from an earlier run as fresh counts.

15 checks, plus one for the pmemsave filename being built with
os.path.join instead of string concatenation (issue #9: on Windows
`out + '/ring-mon.bin'` sends a mixed-separator path, so the file the
test expects is not the file QEMU writes).
loopback, so the suite runs on Windows too (issue #2).

Run: python tools/test_sweet_ringprobe.py
"""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, '_ringprobe.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def run_cli(args):
    return subprocess.run([sys.executable, TOOL] + args,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)


class FakeQmp(threading.Thread):
    """A minimal QMP server: greeting, qmp_capabilities, pmemsave."""

    def __init__(self, ring=b'', error_pmemsave=False, close_at_once=False):
        super().__init__(daemon=True)
        self.ring = ring
        self.error_pmemsave = error_pmemsave
        self.close_at_once = close_at_once
        self.commands = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(1)
        self.sock.settimeout(30)
        self.port = self.sock.getsockname()[1]

    @property
    def endpoint(self):
        return f'127.0.0.1:{self.port}'

    def run(self):
        try:
            conn, _ = self.sock.accept()
        except socket.timeout:
            return
        try:
            f = conn.makefile('rwb')
            if self.close_at_once:
                conn.close()
                return
            f.write(b'{"QMP": {"version": {"qemu": {"micro": 0, "minor": 0, "major": 11},'
                    b' "package": "fake"}, "capabilities": []}}\n')
            f.flush()
            while True:
                line = f.readline()
                if not line:
                    break
                try:
                    cmd = json.loads(line)
                except ValueError:
                    break
                self.commands.append(cmd)
                if cmd.get('execute') == 'pmemsave':
                    if self.error_pmemsave:
                        f.write(b'{"error": {"class": "GenericError",'
                                b' "desc": "no guest"}}\n')
                    else:
                        try:
                            with open(cmd['arguments']['filename'], 'wb') as fh:
                                fh.write(self.ring)
                        except OSError:
                            # e.g. a missing out dir: the probe itself
                            # must report it, not the fake server.
                            pass
                        f.write(b'{"return": {}}\n')
                else:
                    f.write(b'{"return": {}}\n')
                f.flush()
        finally:
            conn.close()
            self.sock.close()


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


RING = (b'booting\n'
        b'\nexec SpringBoard\n'
        b'display on\n'
        b'SWEET HID: touch\n'
        b'\nexec SpringBoard\n'
        b'CRASH SpringBoard\n'
        b'display on\n'
        b'display on\n')

COUNTS = re.compile(r'^(\d\d:\d\d:\d\d) execSB=(\d+) crashSB=(\d+) '
                    r'displayOn=(\d+) hid=(\d+)\s*$')


def main():
    # 1. counts from a scripted ring, exit 0, ring-mon.bin written.
    with tempfile.TemporaryDirectory() as tmp:
        srv = FakeQmp(ring=RING)
        srv.start()
        r = run_cli([srv.endpoint, tmp])
        srv.join(timeout=10)
        m = COUNTS.match(r.stdout)
        check('counts from a scripted ring',
              r.returncode == 0 and m is not None
              and (m.group(2), m.group(3), m.group(4), m.group(5)) == ('2', '1', '3', '1')
              and os.path.isfile(os.path.join(tmp, 'ring-mon.bin')),
              r.stdout.strip())
        # 2-3. the QMP exchange: capabilities first, pmemsave args exact.
        check('qmp_capabilities sent before pmemsave',
              len(srv.commands) >= 2
              and srv.commands[0].get('execute') == 'qmp_capabilities'
              and srv.commands[1].get('execute') == 'pmemsave',
              str([c.get('execute') for c in srv.commands]))
        args = srv.commands[1].get('arguments', {}) if len(srv.commands) >= 2 else {}
        check('pmemsave address, size and filename',
              args.get('val') == 0xb1c525f8 and args.get('size') == 0x200000
              and args.get('filename') == os.path.join(tmp, 'ring-mon.bin'),
              str(args))

    # 4. an all-NUL ring counts zero everywhere.
    with tempfile.TemporaryDirectory() as tmp:
        srv = FakeQmp(ring=b'\0' * 4096)
        srv.start()
        r = run_cli([srv.endpoint, tmp])
        srv.join(timeout=10)
        m = COUNTS.match(r.stdout)
        check('all-NUL ring counts zero',
              r.returncode == 0 and m is not None
              and (m.group(2), m.group(3), m.group(4), m.group(5)) == ('0', '0', '0', '0'),
              r.stdout.strip())

    # 5. trailing NUL padding is stripped before counting.
    with tempfile.TemporaryDirectory() as tmp:
        srv = FakeQmp(ring=RING + b'\0' * 512)
        srv.start()
        r = run_cli([srv.endpoint, tmp])
        srv.join(timeout=10)
        m = COUNTS.match(r.stdout)
        check('trailing NUL padding stripped',
              r.returncode == 0 and m is not None
              and (m.group(2), m.group(3), m.group(4), m.group(5)) == ('2', '1', '3', '1'),
              r.stdout.strip())

    # 6. exec SpringBoard at offset 0 has no leading newline, so it is
    #    not counted — pinning the current behaviour, not fixing it.
    with tempfile.TemporaryDirectory() as tmp:
        srv = FakeQmp(ring=b'exec SpringBoard\n\nexec SpringBoard\n')
        srv.start()
        r = run_cli([srv.endpoint, tmp])
        srv.join(timeout=10)
        m = COUNTS.match(r.stdout)
        check('first-line exec SpringBoard without a newline is not counted',
              r.returncode == 0 and m is not None and m.group(2) == '1',
              r.stdout.strip())

    # 7. non-UTF-8 bytes decode with replacement, no crash.
    with tempfile.TemporaryDirectory() as tmp:
        srv = FakeQmp(ring=b'\xff\xfe\n\nexec SpringBoard\n\x80bad\n')
        srv.start()
        r = run_cli([srv.endpoint, tmp])
        srv.join(timeout=10)
        m = COUNTS.match(r.stdout)
        check('non-UTF-8 bytes do not crash the probe',
              r.returncode == 0 and m is not None and m.group(2) == '1',
              r.stdout.strip() + ' / ' + r.stderr.strip()[:80])

    # 8-10. no args / one arg / three args: usage, exit 2, no traceback.
    for n, args in ((8, []), (9, ['127.0.0.1:1']), (10, ['a', 'b', 'c'])):
        r = run_cli(args)
        check(f'usage with {len(args)} arg(s) exits 2',
              r.returncode == 2 and 'usage:' in r.stderr
              and 'Traceback' not in r.stderr,
              f'rc={r.returncode} stderr={r.stderr.strip()[:60]}')

    # 11. refused connection: PROBE-FAIL, exit 1.
    with tempfile.TemporaryDirectory() as tmp:
        r = run_cli([f'127.0.0.1:{free_port()}', tmp])
        check('refused connection is PROBE-FAIL, exit 1',
              r.returncode == 1 and 'PROBE-FAIL' in r.stdout
              and 'execSB=' not in r.stdout,
              f'rc={r.returncode} {r.stdout.strip()[:80]}')

    # 12. server closes at once (no greeting): PROBE-FAIL, exit 1.
    with tempfile.TemporaryDirectory() as tmp:
        srv = FakeQmp(close_at_once=True)
        srv.start()
        r = run_cli([srv.endpoint, tmp])
        srv.join(timeout=10)
        check('server closing at once is PROBE-FAIL, exit 1',
              r.returncode == 1 and 'PROBE-FAIL' in r.stdout,
              f'rc={r.returncode} {r.stdout.strip()[:80]}')

    # 13. pmemsave error: PROBE-FAIL, exit 1, and a stale ring-mon.bin
    #     from an earlier run is never reported as fresh counts.
    with tempfile.TemporaryDirectory() as tmp:
        stale = os.path.join(tmp, 'ring-mon.bin')
        with open(stale, 'wb') as fh:
            fh.write(b'\nexec SpringBoard\n' * 9)
        srv = FakeQmp(ring=RING, error_pmemsave=True)
        srv.start()
        r = run_cli([srv.endpoint, tmp])
        srv.join(timeout=10)
        check('pmemsave error is PROBE-FAIL, stale ring not reported',
              r.returncode == 1 and 'PROBE-FAIL' in r.stdout
              and 'execSB=' not in r.stdout,
              f'rc={r.returncode} {r.stdout.strip()[:80]}')

    # 14. missing out dir: PROBE-FAIL, exit 1.
    srv = FakeQmp(ring=RING)
    srv.start()
    r = run_cli([srv.endpoint, os.path.join(tempfile.gettempdir(),
                                            'sweet-ringprobe-missing-dir')])
    srv.join(timeout=10)
    check('missing out dir is PROBE-FAIL, exit 1',
          r.returncode == 1 and 'PROBE-FAIL' in r.stdout,
          f'rc={r.returncode} {r.stdout.strip()[:80]}')

    # 15. the counts line format is exactly HH:MM:SS plus the four counts.
    with tempfile.TemporaryDirectory() as tmp:
        srv = FakeQmp(ring=RING)
        srv.start()
        r = run_cli([srv.endpoint, tmp])
        srv.join(timeout=10)
        check('counts line format is HH:MM:SS plus four counts',
              COUNTS.match(r.stdout) is not None and r.stderr == '',
              repr(r.stdout.strip()))

    # 16. the pmemsave filename is built with os.path.join, not string
    #     concatenation: with a trailing separator on the out dir, the
    #     old `out + '/ring-mon.bin'` sends a doubled separator and the
    #     read-back opens a different spelling than the test expects.
    #     On Windows the same concatenation mixes separators outright.
    with tempfile.TemporaryDirectory() as tmp:
        out = tmp + os.sep
        srv = FakeQmp(ring=RING)
        srv.start()
        r = run_cli([srv.endpoint, out])
        srv.join(timeout=10)
        args = srv.commands[1].get('arguments', {}) if len(srv.commands) >= 2 else {}
        check('pmemsave filename uses os.path.join, trailing separator',
              r.returncode == 0
              and args.get('filename') == os.path.join(out, 'ring-mon.bin')
              and os.path.isfile(os.path.join(tmp, 'ring-mon.bin')),
              str(args.get('filename')))

    failed = [name for name, ok in results if not ok]
    print(f'\n{len(results) - len(failed)}/{len(results)} checks passed')
    if failed:
        print('FAILED: ' + ', '.join(failed))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
