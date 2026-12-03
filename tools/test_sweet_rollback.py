#!/usr/bin/env python3
"""Tests for tools/sweet-rollback.py (W7, PLAN-V2 section 6, R9).

sweet-rollback.py rolls a run dir's qcow2 overlay back to an internal
snapshot while QEMU is stopped, via `qemu-img snapshot -a` - the
recovery path when the VM is wedged or dead and sweet-snap.py cannot
help (it needs a running QEMU). Until now it had no committed suite
at all: it only ever ran on the author's host, once against a stubbed
qemu-img and once from the runner prototype's Snapshots panel. These
checks pin the rules that matter:

  * the snapshot list: the two-line header is skipped, a short
    malformed line is ignored, name / size / date / clock are read
    from the right columns, and the newest snapshot is the last row;
  * the dry-run / --force contract: a dry run prints the plan and
    never calls `snapshot -a`; --force calls it exactly once, with
    the name and the overlay, and reports the overlay is back at
    that snapshot with the --loadvm hint;
  * --newest picks the last row; an unknown name exits 2 and lists
    what exists; no name and no --newest exits 1;
  * the QEMU-alive guard: a QMP endpoint in mon.txt that answers
    exits 4 before any qemu-img call, while a refused connection,
    a missing mon.txt, or an unparseable mon.txt all let the tool
    proceed (the qemu-img lock is the backstop there). The refused
    port lives on 127.0.0.2: a freed port on 127.0.0.1 can come back
    as the prober's own local port, and TCP then connects the socket
    to itself, which the probe reads as a live QEMU - and a port
    held bound on Windows is not refused at all, the connect times
    out instead;
  * the exit codes: 0 done or dry-run, 1 usage / missing overlay
    or qemu-img, 2 no snapshots or unknown name, 3 qemu-img
    failed (with the "image is locked" hint when the lock is the
    cause), 4 QEMU still running;
  * the qemu-img lookup order: explicit --qemu-img wins over
    QEMU_IMG, which wins over PATH; no qemu-img anywhere exits 1.

Run: python tools/test_sweet_rollback.py
Exit status is 0 when every check passes. No guest, no real QEMU -
a fake qemu-img (POSIX script + .bat, like the crash suite's fake
ipsw) and fake run dirs only, plus a fake QMP listener over TCP
loopback, so it runs on Windows too.
"""
import ast
import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-rollback.py')

FAKE_QEMU_IMG_PY = '''\
#!/usr/bin/env python3
"""Fake qemu-img: records argv, answers `snapshot -l` with two
snapshots plus a malformed line, and `snapshot -a` with success
unless FAKE_QEMU_IMG_MODE says otherwise.
"""
import os
import sys

log = os.environ.get('FAKE_QEMU_IMG_LOG')
if log:
    with open(log, 'a') as f:
        f.write(repr(sys.argv[1:]) + '\\n')
mode = os.environ.get('FAKE_QEMU_IMG_MODE', 'ok')
args = sys.argv[1:]
if args[:2] == ['snapshot', '-l']:
    if mode == 'list-fail':
        print('qemu-img: failed to open the image', file=sys.stderr)
        sys.exit(1)
    print('Snapshot list:')
    print('ID        TAG                 VM SIZE      DATE       VM CLOCK')
    if mode == 'empty':
        sys.exit(0)
    print('1         boot                1.2G 2026-12-01 10:00:00 00:05:12.345')
    print('2         resume1             1.4G 2026-12-02 08:30:00 00:12:44.001')
    print('garbage line')
    sys.exit(0)
if args[:2] == ['snapshot', '-a']:
    if mode == 'apply-fail':
        print('qemu-img: snapshot apply failed', file=sys.stderr)
        sys.exit(1)
    if mode == 'apply-fail-lock':
        print('qemu-img: Failed to get shared write lock', file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
print('qemu-img: unknown command', file=sys.stderr)
sys.exit(1)
'''

FAKE_QEMU_IMG_BAT = '@python "%~dp0qemu-img.py" %*\r\n'

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    line = (f'{"PASS" if ok else "FAIL"} - {name}'
            + (f'  [{detail}]' if detail else ''))
    # A detail can hold the U+FFFD the decoder emits for invalid UTF-8,
    # and on Windows this suite's own stdout is cp1252, which cannot
    # encode it (issue #15). Escape non-ASCII so every verdict prints.
    print(line.encode('ascii', 'backslashreplace').decode('ascii'))


class FakeQemuImg:
    """A temp dir holding the fake qemu-img (POSIX script + .bat)."""

    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.log = os.path.join(self.dir, 'calls.log')
        py = os.path.join(self.dir, 'qemu-img.py')
        with open(py, 'w') as f:
            f.write(FAKE_QEMU_IMG_PY)
        with open(os.path.join(self.dir, 'qemu-img.bat'), 'w', newline='') as f:
            f.write(FAKE_QEMU_IMG_BAT)
        posix = os.path.join(self.dir, 'qemu-img')
        shutil.copy(py, posix)
        os.chmod(posix, 0o755)
        self.path = (os.path.join(self.dir, 'qemu-img.bat')
                     if os.name == 'nt' else posix)
        self.env = dict(os.environ)
        self.env['FAKE_QEMU_IMG_LOG'] = self.log
        self.env.pop('QEMU_IMG', None)

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [ast.literal_eval(line) for line in f if line.strip()]

    def reset(self, mode='ok'):
        if os.path.exists(self.log):
            os.remove(self.log)
        self.env['FAKE_QEMU_IMG_MODE'] = mode


class FakeQmp:
    """A listening TCP socket, the way a live QEMU answers mon.txt."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while not self.stop.is_set():
            try:
                self.sock.settimeout(0.2)
                conn, _ = self.sock.accept()
                conn.close()
            except socket.timeout:
                continue
            except OSError:
                return

    def endpoint(self):
        return 'tcp:127.0.0.1:%d' % self.port

    def close(self):
        self.stop.set()
        self.sock.close()
        self.thread.join(timeout=2)


def make_rundir(files):
    """Build a fake run dir: {name: bytes} (a str value is written as-is)."""
    tmp = tempfile.mkdtemp()
    for name, data in files.items():
        with open(os.path.join(tmp, name), 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode())
    return tmp


def overlay_path(rundir):
    return os.path.join(rundir, 'rootfs-overlay.qcow2')


def run_tool(fake, argv, mode='ok', env_extra=None):
    """Run the tool; return (rc, stdout, stderr, qemu-img calls)."""
    fake.reset(mode)
    env = dict(fake.env)
    if env_extra:
        env.update(env_extra)
    r = subprocess.run([sys.executable, TOOL, *argv],
                       encoding='utf-8', errors='replace', capture_output=True, text=True, env=env)
    return r.returncode, r.stdout, r.stderr, fake.calls()


def main():
    fake = FakeQemuImg()
    try:
        # 1. list prints both snapshots with name / size / date / clock
        rundir = make_rundir({'rootfs-overlay.qcow2': b'qcow2\n'})
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path, 'list'])
        check('list prints both snapshots with size, date and clock',
              rc == 0 and 'boot' in out and 'resume1' in out
              and '1.2G' in out and '2026-12-01 10:00:00' in out
              and '00:12:44.001' in out
              and calls == [['snapshot', '-l', overlay_path(rundir)]],
              f'rc={rc} out={out.strip()!r} calls={calls}')

        # 2. the malformed line is skipped, not shown as a snapshot
        check('list skips the malformed short line',
              'garbage' not in out,
              f'out={out.strip()!r}')

        # 3. list with no snapshots exits 2
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path, 'list'],
            mode='empty')
        check('list with no snapshots exits 2',
              rc == 2 and 'holds no snapshots' in out,
              f'rc={rc} out={out.strip()!r}')

        # 4. a failed snapshot -l exits 3
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path, 'list'],
            mode='list-fail')
        check('a failed snapshot -l exits 3',
              rc == 3 and 'snapshot -l failed' in err,
              f'rc={rc} err={err.strip()!r}')

        # 5. --overlay takes the file directly, no rundir needed
        rc, out, err, calls = run_tool(
            fake, ['--overlay', overlay_path(rundir),
                   '--qemu-img', fake.path, 'list'])
        check('--overlay lists snapshots without a rundir',
              rc == 0 and 'boot' in out and 'resume1' in out,
              f'rc={rc} out={out.strip()!r}')

        # 6. a missing overlay exits 1 and names it
        empty = make_rundir({})
        rc, out, err, calls = run_tool(
            fake, ['--rundir', empty, '--qemu-img', fake.path, 'list'])
        check('missing overlay exits 1 naming the overlay',
              rc == 1 and 'overlay not found' in err
              and 'rootfs-overlay.qcow2' in err,
              f'rc={rc} err={err.strip()!r}')

        # 7. a missing rundir exits 1 and names it
        missing = os.path.join(tempfile.mkdtemp(), 'no-such-dir')
        rc, out, err, calls = run_tool(
            fake, ['--rundir', missing, '--qemu-img', fake.path, 'list'])
        check('missing rundir exits 1 naming the rundir',
              rc == 1 and 'rundir not found' in err and 'no-such-dir' in err,
              f'rc={rc} err={err.strip()!r}')

        # 8. rollback dry-run prints the plan and never calls -a
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', 'boot'])
        check('rollback dry-run prints the plan and never applies it',
              rc == 0 and "roll %s back to snapshot 'boot'"
              % overlay_path(rundir) in out
              and 'guest writes after' in out
              and 'dry-run: pass --force to apply it' in out
              and calls == [['snapshot', '-l', overlay_path(rundir)]],
              f'rc={rc} out={out.strip()!r} calls={calls}')

        # 9. rollback --force calls snapshot -a exactly once
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', 'boot', '--force'])
        check('rollback --force applies snapshot -a with name and overlay',
              rc == 0 and calls == [['snapshot', '-l', overlay_path(rundir)],
                                    ['snapshot', '-a', 'boot',
                                     overlay_path(rundir)]]
              and "is back at 'boot'" in out
              and '--loadvm boot' in out,
              f'rc={rc} out={out.strip()!r} calls={calls}')

        # 10. --newest picks the last row, not the first
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', '--newest', '--force'])
        check('--newest rolls back to the last snapshot',
              rc == 0 and calls[-1] == ['snapshot', '-a', 'resume1',
                                        overlay_path(rundir)]
              and "is back at 'resume1'" in out,
              f'rc={rc} out={out.strip()!r} calls={calls}')

        # 11. an unknown name exits 2, lists what exists, never applies
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', 'nope', '--force'])
        check('unknown snapshot exits 2 listing what exists, no apply',
              rc == 2 and "no snapshot 'nope'" in err
              and 'boot' in err and 'resume1' in err
              and calls == [['snapshot', '-l', overlay_path(rundir)]],
              f'rc={rc} err={err.strip()!r} calls={calls}')

        # 12. no name and no --newest exits 1
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', '--force'])
        check('rollback with no name and no --newest exits 1',
              rc == 1 and 'give a snapshot name or --newest' in err
              and calls == [['snapshot', '-l', overlay_path(rundir)]],
              f'rc={rc} err={err.strip()!r} calls={calls}')

        # 13. a live QMP endpoint exits 4 before any qemu-img call
        qmp = FakeQmp()
        try:
            rundir_live = make_rundir({
                'rootfs-overlay.qcow2': b'qcow2\n',
                'mon.txt': qmp.endpoint() + '\n'})
            rc, out, err, calls = run_tool(
                fake, ['--rundir', rundir_live, '--qemu-img', fake.path,
                       'rollback', 'boot', '--force'])
            check('QEMU answering the QMP endpoint exits 4, no qemu-img call',
                  rc == 4 and 'still running' in err and calls == [],
                  f'rc={rc} err={err.strip()!r} calls={calls}')
        finally:
            qmp.close()

        # 14. a refused QMP connection means QEMU is gone: proceed
        #
        # The refused port lives on 127.0.0.2, a different loopback
        # address from the 127.0.0.1 the prober's socket binds to.
        # Two fixtures failed before this one, each in a different
        # way. Bind-then-close on 127.0.0.1 frees the port, and
        # Windows hands it back as the prober's own local port, so
        # TCP connects the socket to itself (three sweeps in a row,
        # rc=4). Holding the port bound instead is not a refusal on
        # Windows at all: the connect timed out past the probe's
        # 2 s in three of the last four Windows executions (runs at
        # 4d791746 and 47196291824, both jobs), after passing once
        # at e6638a7b. A port that is unbound on 127.0.0.2 can only
        # be refused, and the address difference means the prober
        # can never self-connect even if the ephemeral allocator
        # hands it the same port number.
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(('127.0.0.2', 0))
        closed_port = probe.getsockname()[1]
        probe.close()
        rundir_dead = make_rundir({
            'rootfs-overlay.qcow2': b'qcow2\n',
            'mon.txt': 'tcp:127.0.0.2:%d\n' % closed_port})
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir_dead, '--qemu-img', fake.path,
                   'rollback', 'boot'])
        check('refused QMP connection lets the rollback proceed',
              rc == 0 and 'dry-run' in out
              and calls == [['snapshot', '-l', overlay_path(rundir_dead)]],
              f'rc={rc} out={out.strip()!r} err={err.strip()!r} calls={calls}')

        # 15. no mon.txt at all lets the rollback proceed
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', 'boot'])
        check('missing mon.txt lets the rollback proceed',
              rc == 0 and 'dry-run' in out,
              f'rc={rc} out={out.strip()!r}')

        # 16. an unparseable mon.txt warns and lets the rollback proceed
        rundir_bad = make_rundir({
            'rootfs-overlay.qcow2': b'qcow2\n',
            'mon.txt': 'not-an-endpoint\n'})
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir_bad, '--qemu-img', fake.path,
                   'rollback', 'boot'])
        check('unparseable mon.txt warns and lets the rollback proceed',
              rc == 0 and 'QMP probe inconclusive' in err
              and 'dry-run' in out,
              f'rc={rc} err={err.strip()!r} out={out.strip()!r}')

        # 17. a failed snapshot -a exits 3
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', 'boot', '--force'], mode='apply-fail')
        check('a failed snapshot -a exits 3',
              rc == 3 and 'snapshot -a failed' in err,
              f'rc={rc} err={err.strip()!r}')

        # 18. a lock failure names the lock as the likely cause
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', 'boot', '--force'], mode='apply-fail-lock')
        check('a lock failure hints the image is locked',
              rc == 3 and 'image is locked' in err
              and 'QEMU may still be running' in err,
              f'rc={rc} err={err.strip()!r}')

        # 19. QEMU_IMG is honoured when no --qemu-img is given
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, 'list'],
            env_extra={'QEMU_IMG': fake.path})
        check('QEMU_IMG is honoured without --qemu-img',
              rc == 0 and 'boot' in out
              and calls == [['snapshot', '-l', overlay_path(rundir)]],
              f'rc={rc} out={out.strip()!r} calls={calls}')

        # 20. explicit --qemu-img wins over QEMU_IMG
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path, 'list'],
            env_extra={'QEMU_IMG': '/nonexistent/qemu-img'})
        check('explicit --qemu-img wins over QEMU_IMG',
              rc == 0 and 'boot' in out,
              f'rc={rc} out={out.strip()!r}')

        # 21. no qemu-img anywhere exits 1
        env = dict(fake.env)
        env.pop('QEMU_IMG', None)
        env['PATH'] = tempfile.mkdtemp()  # empty dir: nothing to find
        fake.reset('ok')
        r = subprocess.run([sys.executable, TOOL, '--rundir', rundir, 'list'],
                           encoding='utf-8', errors='replace', capture_output=True, text=True, env=env)
        check('no qemu-img on PATH exits 1',
              r.returncode == 1 and 'qemu-img not found on PATH' in r.stderr,
              f'rc={r.returncode} err={r.stderr.strip()!r}')

        # 22. an explicit qemu-img that cannot run exits 1
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', '/nonexistent/qemu-img',
                   'list'])
        check('a qemu-img that cannot run exits 1',
              rc == 1 and 'cannot run /nonexistent/qemu-img' in err,
              f'rc={rc} err={err.strip()!r}')

        # 23. rollback --force with no snapshots exits 2, never applies
        rc, out, err, calls = run_tool(
            fake, ['--rundir', rundir, '--qemu-img', fake.path,
                   'rollback', '--newest', '--force'], mode='empty')
        check('rollback with no snapshots exits 2, no apply',
              rc == 2 and 'holds no snapshots' in out
              and calls == [['snapshot', '-l', overlay_path(rundir)]],
              f'rc={rc} out={out.strip()!r} calls={calls}')

        # 24. --help exits 0
        r = subprocess.run([sys.executable, TOOL, '--help'],
                           encoding='utf-8', errors='replace', capture_output=True, text=True)
        check('--help exits 0', r.returncode == 0 and 'rundir' in r.stdout,
              f'rc={r.returncode}')

        # 25. the hazard check 14 guards against, pinned at the socket
        # level: a socket whose local port is the port it connects to
        # connects to itself and reads its own bytes back. That is why
        # the refused-connection fixture puts its port on 127.0.0.2,
        # a different loopback address from the prober's own.
        held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        held.bind(('127.0.0.1', 0))
        self_port = held.getsockname()[1]
        held.close()
        echoed = None
        detail = ''
        for _ in range(3):
            s2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s2.bind(('127.0.0.1', self_port))
            except OSError as e:
                detail = f'could not hold port {self_port}: {e}'
                s2.close()
                held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                held.bind(('127.0.0.1', 0))
                self_port = held.getsockname()[1]
                held.close()
                continue
            s2.settimeout(2)
            try:
                s2.connect(('127.0.0.1', self_port))
                s2.send(b'ping')
                echoed = s2.recv(16)
            except OSError as e:
                detail = f'connect/send/recv failed: {e}'
            finally:
                s2.close()
            break
        check('a socket connecting to its own local port answers itself',
              echoed == b'ping',
              f'port={self_port} echoed={echoed!r} {detail}')

        # 26. the property check 14 now relies on, pinned at the socket
        # level: the same port number on a different loopback address
        # is a different endpoint, so a socket bound to 127.0.0.1:P
        # that connects to 127.0.0.2:P is refused instead of answering
        # itself - even with the port number equal, the addresses
        # differ, so no self-connect is possible.
        held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        held.bind(('127.0.0.2', 0))
        other_port = held.getsockname()[1]
        held.close()
        refused = False
        detail = ''
        for _ in range(3):
            s3 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s3.bind(('127.0.0.1', other_port))
            except OSError as e:
                detail = f'could not hold port {other_port}: {e}'
                s3.close()
                held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                held.bind(('127.0.0.2', 0))
                other_port = held.getsockname()[1]
                held.close()
                continue
            s3.settimeout(2)
            try:
                s3.connect(('127.0.0.2', other_port))
            except ConnectionRefusedError:
                refused = True
            except OSError as e:
                detail = f'connect failed: {e}'
            finally:
                s3.close()
            break
        check('same port on another loopback address is refused, not self-connected',
              refused,
              f'port={other_port} {detail}')
    finally:
        fake.cleanup()

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
