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
    proceed (the qemu-img lock is the backstop there). A connect
    that times out is ambiguous on its own: on Windows a closed
    loopback port reports TimeoutError, not ConnectionRefusedError,
    so a stopped QEMU looks exactly like a wedged one (issue #85).
    The tool asks the OS whether anything is LISTENING on the port
    before deciding - nothing there means QEMU is gone, LISTENING
    means wedged, and an answer the OS cannot give fails closed.
    The refused port lives on 127.0.0.1 below the dynamic range
    (18200+): the prober's socket gets its local port from the OS,
    so a target inside that range can come back as the local port
    and TCP then connects the socket to itself, which the probe
    reads as a live QEMU. The fixture verifies the refusal itself
    before the tool ever sees the port, and accepts a candidate
    that times out when the OS says nothing is LISTENING on it -
    that is the same closed-port behaviour the tool disambiguates,
    so the fixture verifies what the tool depends on. The verified
    listening answer travels with the port: the check reuses it
    instead of asking the OS twice, because run 47236957455 showed
    the probe answering False once and None minutes later for the
    same port. Three fixtures failed before this one, each in a
    different way:
    bind-then-close on 127.0.0.1 (self-connect), holding the port
    bound (the connect times out on Windows), and 127.0.0.2 (not
    a loopback the Windows runner answers - the connect times out
    there too, run 47201959784);
  * the exit codes: 0 done or dry-run, 1 usage / missing overlay
    or qemu-img, 2 no snapshots or unknown name, 3 qemu-img
    failed (with the "image is locked" hint when the lock is the
    cause), 4 QEMU still running;
  * the qemu-img lookup order: explicit --qemu-img wins over
    QEMU_IMG, which wins over PATH; SWEET_QEMU_IMG_DIRS overrides
    the Windows install-directory fallback, and an empty string
    disables it, so "no qemu-img anywhere" is provable on a host
    that has QEMU installed (issue #85); no qemu-img anywhere
    exits 1.

Run: python tools/test_sweet_rollback.py
Exit status is 0 when every check passes. No guest, no real QEMU -
a fake qemu-img (POSIX script + .bat, like the crash suite's fake
ipsw) and fake run dirs only, plus a fake QMP listener over TCP
loopback, so it runs on Windows too.
"""
import ast
import contextlib
import importlib.util
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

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


_tool_module = None


def load_tool_module():
    """Import the tool in-process (no side effects past its imports),
    so checks can call qemu_running / find_qemu_img / port_listening
    directly and monkeypatch what the probe sees."""
    global _tool_module
    if _tool_module is None:
        spec = importlib.util.spec_from_file_location(
            'sweet_rollback_tool', TOOL)
        _tool_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_tool_module)
    return _tool_module


def tool_port_listening(port):
    """The tool's own answer for a port on 127.0.0.1, or None when the
    tool cannot be loaded or the OS cannot tell."""
    try:
        return load_tool_module().port_listening('127.0.0.1', port)
    except Exception:
        return None


# The dynamic (ephemeral) port range starts at 49152 on Windows by
# default, and no lower on Linux; the OS never assigns a port below
# it as a socket's local port. Candidates here sit well below it.
REFUSED_PORT_START = 18200
REFUSED_PORT_TRIES = 20


def refused_port():
    """Return (port, detail, listening) for a port on 127.0.0.1 that a
    connect refuses fast, or (None, detail, None) when no candidate
    verifies.

    `listening` is the OS answer this fixture already verified, for
    the caller to reuse instead of asking again: False when the
    candidate was accepted on a timeout (the OS said nothing is
    LISTENING on it), None when it was refused fast (no probe was
    taken, and the refused branch needs none). Asking twice is the
    failure run 47236957455 showed: the probe answered False inside
    refused_port(), which accepted port 18200, and None minutes
    later inside check 26, which failed it on that answer. Same
    port, same machine, two different answers - the check must use
    the one verified answer, not a second verdict from a subprocess
    that can wobble.

    Each candidate is bound first to prove nothing listens on it,
    then closed, then verified with a connect the way the tool's
    probe will see it: it must raise ConnectionRefusedError, not
    connect and not time out. A candidate that connects (something
    grabbed it, or the socket connected to itself) or times out is
    skipped, not used. The verify step is the backstop for the
    range assumption - if a machine's stack ever assigns one of
    these ports as a local port, or refuses to refuse it, no
    candidate verifies and the check fails loudly instead of
    handing the tool a port that lies about QEMU being alive.
    """
    last = 'no candidate tried'
    for port in range(REFUSED_PORT_START,
                     REFUSED_PORT_START + REFUSED_PORT_TRIES):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(('127.0.0.1', port))
        except OSError as e:
            last = 'port %d in use (%s)' % (port, e)
            probe.close()
            continue
        probe.close()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(2)
        t0 = time.monotonic()
        try:
            s.connect(('127.0.0.1', port))
            last = ('port %d connected instead of refusing '
                    '(something grabbed it)' % port)
        except ConnectionRefusedError:
            elapsed = time.monotonic() - t0
            try:
                local = s.getsockname()[1]
            except OSError:
                local = -1
            return port, ('port=%d refused in %.3fs local=%d'
                          % (port, elapsed, local)), None
        except socket.timeout:
            # Windows reports a closed loopback port as a timeout,
            # not a refusal (issue #85): a candidate that times out
            # is still usable when the OS says nothing is LISTENING
            # on it - the tool's probe sees the same timeout and
            # disambiguates the same way, so the fixture verifies
            # what the tool depends on. Anything else is skipped.
            # The probe itself can wobble (one None between two
            # False answers, run 47236957455), so a None gets one
            # retry after a short pause before the candidate is
            # skipped - a single failed netstat must not burn a
            # port the OS has already said is empty.
            listening = tool_port_listening(port)
            if listening is None:
                time.sleep(0.5)
                listening = tool_port_listening(port)
            if listening is False:
                return port, ('port=%d timed out, nothing LISTENING '
                              '(Windows closed-port behaviour)' % port), False
            last = 'port %d timed out instead of refusing' % port
        except OSError as e:
            last = 'port %d: %s' % (port, e)
        finally:
            s.close()
    return None, ('no verified refused port in %d..%d (last: %s)'
                  % (REFUSED_PORT_START,
                     REFUSED_PORT_START + REFUSED_PORT_TRIES - 1, last)), None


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
        # The refused port lives on 127.0.0.1 below the dynamic
        # range (refused_port() picks it and verifies the refusal
        # before the tool ever sees it). Three fixtures failed
        # before this one, each in a different way. Bind-then-close
        # on 127.0.0.1 frees the port, and Windows hands it back as
        # the prober's own local port, so TCP connects the socket to
        # itself (three sweeps in a row, rc=4). Holding the port
        # bound instead is not a refusal on Windows at all: the
        # connect timed out past the probe's 2 s in three of the
        # last four Windows executions (runs at 4d791746 and
        # 47196291824, both jobs), after passing once at e6638a7b.
        # Putting the port on 127.0.0.2 failed the same way in run
        # 47201959784 - both the check and its own pin timed out,
        # so 127.0.0.2 is not a loopback this Windows runner
        # answers at all. A port below the dynamic range cannot be
        # the prober's local port (the OS only assigns locals from
        # that range), and an unbound port on 127.0.0.1 is refused
        # fast, so the two properties the check needs are structural
        # now instead of one address away from the hazard.
        closed_port, port_detail, _ = refused_port()
        if closed_port is None:
            check('refused QMP connection lets the rollback proceed',
                  False, port_detail)
        else:
            rundir_dead = make_rundir({
                'rootfs-overlay.qcow2': b'qcow2\n',
                'mon.txt': 'tcp:127.0.0.1:%d\n' % closed_port})
            rc, out, err, calls = run_tool(
                fake, ['--rundir', rundir_dead, '--qemu-img', fake.path,
                       'rollback', 'boot'])
            check('refused QMP connection lets the rollback proceed',
                  rc == 0 and 'dry-run' in out
                  and calls == [['snapshot', '-l',
                                 overlay_path(rundir_dead)]],
                  f'rc={rc} out={out.strip()!r} err={err.strip()!r} '
                  f'calls={calls} [{port_detail}]')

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
        #
        # SWEET_QEMU_IMG_DIRS='' disables the install-directory
        # fallback (issue #85): without it the check empties PATH
        # but the resolver still probes C:/Program Files/QEMU, so
        # on a host that has QEMU installed the tool proceeds to
        # the snapshot branch and the check sees rc=2, not 1.
        env = dict(fake.env)
        env.pop('QEMU_IMG', None)
        env['PATH'] = tempfile.mkdtemp()  # empty dir: nothing to find
        env['SWEET_QEMU_IMG_DIRS'] = ''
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
        # the refused-connection fixture puts its port below the
        # dynamic range, where the OS can never assign it as a local
        # port in the first place.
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
        # level: a port below the dynamic range on 127.0.0.1 is refused
        # fast, and the socket that probes it is never assigned that
        # port as its local port, so no self-connect is possible. On a
        # stack that reports a closed loopback port as a timeout
        # instead of a refusal (issue #85), the same property holds
        # when the OS says nothing is LISTENING on the port - that is
        # the disambiguation the tool itself performs. The previous
        # pin said the same port on 127.0.0.2 is refused - that is
        # false on the Windows runner, where the connect times out
        # instead (run 47201959784), so the pin now says what the
        # fixture actually depends on.
        #
        # The listening answer here is the one refused_port()
        # already verified, not a fresh probe: run 47236957455
        # failed this check with listening=None after refused_port()
        # had accepted the same port on listening=False minutes
        # earlier. The probe is a subprocess that can wobble, so
        # asking it twice asks two different questions.
        low_port, low_detail, low_listening = refused_port()
        refused = False
        timed_out = False
        local_port = None
        elapsed = None
        detail = low_detail
        if low_port is not None:
            s3 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s3.settimeout(2)
            t0 = time.monotonic()
            try:
                s3.connect(('127.0.0.1', low_port))
                detail = 'connected instead of refusing'
            except ConnectionRefusedError:
                refused = True
            except socket.timeout:
                timed_out = True
            except OSError as e:
                detail = 'connect failed: %s' % e
            finally:
                elapsed = time.monotonic() - t0
                try:
                    local_port = s3.getsockname()[1]
                except OSError:
                    local_port = -1
                s3.close()
        listening = low_listening if timed_out else None
        check('a port below the dynamic range is refused fast (or times '
              'out with nothing LISTENING), never self-connected',
              low_port is not None and local_port is not None
              and local_port != low_port
              and ((refused and elapsed is not None and elapsed < 1.0)
                   or (timed_out and listening is False)),
              f'port={low_port} local={local_port} '
              f'elapsed={elapsed} listening={listening} {detail}')

        # 27. the timeout disambiguation (issue #85), pinned
        # in-process: a stopped QEMU whose closed port raises
        # TimeoutError - the way Windows reports it - must read as
        # gone when the OS says nothing is LISTENING, and must still
        # fail closed when something is listening or the OS cannot
        # tell. The tool's socket module is swapped for a stand-in
        # whose create_connection always times out; only the
        # port_listening answer varies.
        tool = load_tool_module()
        # #87: the OS table, not netstat's text. A closed port must read as
        # not-listening and a listening one as listening, from the kernel -
        # the text parse matched the literal "LISTENING", which is localized on
        # some Windows installs and made the answer None on the runner while it
        # was False here. Both shapes are pinned below; the closed port is a
        # port nothing was ever bound to, so the check does not depend on a
        # race with another process.
        _probe_listen = socket.socket()
        _probe_listen.bind(('127.0.0.1', 0))
        _live_port = _probe_listen.getsockname()[1]
        _probe_listen.listen(1)
        try:
            _live = tool_port_listening(_live_port)
        finally:
            _probe_listen.close()
        _dead = socket.socket()
        _dead.bind(('127.0.0.1', 0))
        _dead_port = _dead.getsockname()[1]
        _dead.close()
        _closing = tool_port_listening(_dead_port)
        check('the OS says a listening port is listening, and a closed one is not',
              _live is True and _closing is False,
              f'live={_live} closed={_closing}')

        rundir_timeout = make_rundir({
            'rootfs-overlay.qcow2': b'qcow2\n',
            'mon.txt': 'tcp:127.0.0.1:18200\n'})

        class TimeoutSocketModule:
            """Stand-in for the tool's socket module: every connect
            times out, the way a closed loopback port behaves on
            Windows."""
            AF_INET = socket.AF_INET
            SOCK_STREAM = socket.SOCK_STREAM
            AF_UNIX = getattr(socket, 'AF_UNIX', None)
            timeout = socket.timeout

            @staticmethod
            def create_connection(address, timeout=None, *args, **kwargs):
                raise socket.timeout('timed out')

            @staticmethod
            def socket(*args, **kwargs):
                return socket.socket(*args, **kwargs)

        real_tool_socket = tool.socket
        real_port_listening = getattr(tool, 'port_listening', None)

        def timeout_name(answer, want):
            return ('timeout with %s LISTENING reads QEMU as %s'
                    % ('nothing' if answer is False else
                       'something' if answer is True else 'unknown',
                       'gone' if want is False else 'running'))

        try:
            if real_port_listening is None:
                # A tool without the disambiguation cannot pass any
                # of these - report that as failed checks, not a
                # traceback, so the suite still gives a verdict.
                for answer, want in ((False, False), (True, True),
                                     (None, True)):
                    check(timeout_name(answer, want), False,
                          'tool has no port_listening')
            else:
                tool.socket = TimeoutSocketModule
                for answer, want in ((False, False), (True, True),
                                     (None, True)):
                    tool.port_listening = (
                        lambda a: (lambda host, port: a))(answer)
                    buf = io.StringIO()
                    with contextlib.redirect_stderr(buf):
                        got = tool.qemu_running(rundir_timeout)
                    said = 'answers too slowly' in buf.getvalue()
                    check(timeout_name(answer, want),
                          got is want and said == want,
                          f'listening={answer} got={got} message={said}')
        finally:
            tool.socket = real_tool_socket
            if real_port_listening is not None:
                tool.port_listening = real_port_listening

        # 28. the resolver override (issue #85): SWEET_QEMU_IMG_DIRS
        # replaces the Windows install-directory list, and an empty
        # string disables it. Pinned in-process with os.name as 'nt'
        # and a fake install tree under a temp cwd (C:/... is a
        # relative path on POSIX, so the same code runs here).
        tool = load_tool_module()
        fake_root = tempfile.mkdtemp()
        # issue #87: os.path.join(fake_root, 'C:/...') discards fake_root on
        # Windows, because a drive-absolute second part wins. The check then
        # wrote to the *real* C:/Program Files/QEMU/qemu-img.exe - a
        # PermissionError on a non-admin host (measured: three identical
        # aborts, 'Permission denied: C:/Program Files/QEMU/qemu-img.exe') and
        # a truncated QEMU install on an admin one, which the Windows runner
        # is. Anchor the fake tree explicitly: the drive letter becomes a plain
        # directory name under fake_root, so no path can escape it.
        def fake_path(rel):
            parts = [p for p in rel.replace(chr(58), chr(47)).split(chr(47)) if p]
            path = os.path.join(fake_root, *parts)
            if not os.path.abspath(path).startswith(os.path.abspath(fake_root) + os.sep):
                raise AssertionError('fixture escaped its tempdir: %r' % path)
            return path

        made = []
        for rel in ('C:/Program Files/QEMU/qemu-img.exe',
                    'D:/custom/qemu-img.exe'):
            path = fake_path(rel)
            made.append(path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as f:
                f.write('fake')
        check('every fixture file lands under the suite\'s own tempdir (issue #87)',
              all(os.path.abspath(p).startswith(os.path.abspath(fake_root) + os.sep)
                  for p in made) and len(made) == 2,
              str(made[:1]))
        saved_name = os.name
        saved_sep = os.pathsep
        saved_path = os.environ.get('PATH')
        saved_qemu_img = os.environ.pop('QEMU_IMG', None)
        saved_override = os.environ.pop('SWEET_QEMU_IMG_DIRS', None)
        saved_cwd = os.getcwd()
        try:
            os.name = 'nt'
            # The override is pathsep-separated, and on Windows the
            # separator is ';' - without this, 'D:/custom' splits on
            # the drive colon, which is a POSIX-only artefact of the
            # simulation, not the tool.
            os.pathsep = ';'
            os.environ['PATH'] = tempfile.mkdtemp()
            os.chdir(fake_root)
            # #87: the override is how a check states where the install tree is.
            # The old shape created files at the *literal* C:/Program Files and
            # D:/custom paths and expected the resolver to hand those back, which
            # only worked because os.path.join had already dropped fake_root.
            custom_dir = os.path.join(fake_root, 'D', 'custom')
            os.environ.pop('SWEET_QEMU_IMG_DIRS', None)
            got_default = tool.find_qemu_img()
            os.environ['SWEET_QEMU_IMG_DIRS'] = ''
            got_empty = tool.find_qemu_img()
            os.environ['SWEET_QEMU_IMG_DIRS'] = custom_dir
            got_custom = tool.find_qemu_img()
        finally:
            os.chdir(saved_cwd)
            os.name = saved_name
            os.pathsep = saved_sep
            if saved_path is None:
                os.environ.pop('PATH', None)
            else:
                os.environ['PATH'] = saved_path
            if saved_qemu_img is None:
                os.environ.pop('QEMU_IMG', None)
            else:
                os.environ['QEMU_IMG'] = saved_qemu_img
            if saved_override is None:
                os.environ.pop('SWEET_QEMU_IMG_DIRS', None)
            else:
                os.environ['SWEET_QEMU_IMG_DIRS'] = saved_override
        # The literal install directories are a claim about the list, not about
        # the filesystem: assert them in the source rather than by creating
        # files at those paths (which is what #87 was).
        tool_src = open(tool.__file__, encoding='utf-8', errors='replace').read()
        check('the Windows install directories are the three documented ones',
              # Presence, not a count: the same literal appears in the
              # comment that explains the list, and a count would grade prose.
              tool_src.count('C:/Program Files/QEMU') >= 1
              and tool_src.count('C:/Program Files/qemu') >= 1
              and tool_src.count('C:/Program Files (x86)/QEMU') >= 1
              and 'SWEET_QEMU_IMG_DIRS' in tool_src,
              'literals=%d/%d/%d' % (tool_src.count('C:/Program Files/QEMU'),
                                     tool_src.count('C:/Program Files/qemu'),
                                     tool_src.count('C:/Program Files (x86)/QEMU')))
        check('SWEET_QEMU_IMG_DIRS empty disables the fallback',
              got_empty == 'qemu-img.exe',
              f'got={got_empty!r}')
        check('SWEET_QEMU_IMG_DIRS names the directories to probe',
              got_custom == os.path.join(custom_dir, 'qemu-img.exe'),
              f'got={got_custom!r}')
        # got_default deliberately has no expectation: without an override the
        # resolver probes the host's real install, so pinning it here would be
        # grading the machine and would flip between runners (the #85 shape).

        # 29. the fixture accepts what the tool depends on (issue
        # #85): refused_port() returns a candidate that times out
        # when the OS says nothing is LISTENING on it. Pinned by
        # making every connect time out (a stand-in socket whose
        # connect raises socket.timeout) while the tool's
        # port_listening answers False.
        tool = load_tool_module()
        real_socket_cls = socket.socket
        real_port_listening = getattr(tool, 'port_listening', None)

        class TimeoutSocket:
            """A socket that binds for real but times out on connect,
            the way a closed loopback port behaves on Windows."""
            def __init__(self, *args, **kwargs):
                self._real = real_socket_cls(*args, **kwargs)
            def bind(self, address):
                return self._real.bind(address)
            def connect(self, address):
                raise socket.timeout('timed out')
            def close(self):
                return self._real.close()
            def getsockname(self):
                return self._real.getsockname()
            def settimeout(self, timeout):
                return self._real.settimeout(timeout)

        try:
            socket.socket = TimeoutSocket
            tool.port_listening = lambda host, port: False
            port29, detail29, listening29 = refused_port()
        finally:
            socket.socket = real_socket_cls
            if real_port_listening is not None:
                tool.port_listening = real_port_listening
            elif hasattr(tool, 'port_listening'):
                del tool.port_listening
        check('refused_port accepts a port that times out with nothing '
              'LISTENING',
              port29 is not None and 18200 <= port29 < 18220
              and 'nothing LISTENING' in detail29
              and listening29 is False,
              f'port={port29} detail={detail29} '
              f'listening={listening29}')

        # 34. the verified answer survives the probe going stale
        # (issue #85, run 47236957455): refused_port() hands check 26
        # the listening answer it verified, so the check must not
        # re-ask. Pinned by making every connect time out while the
        # probe answers False once and then None - the exact wobble
        # that failed check 26. The returned answer must stay
        # False even after a fresh probe says it cannot tell.
        tool = load_tool_module()
        real_socket_cls = socket.socket
        real_port_listening = getattr(tool, 'port_listening', None)
        probe_calls = []

        def flaky_port_listening(host, port):
            probe_calls.append(port)
            return False if len(probe_calls) == 1 else None

        try:
            socket.socket = TimeoutSocket
            tool.port_listening = flaky_port_listening
            port34, detail34, listening34 = refused_port()
            stale = tool_port_listening(port34) if port34 else 'n/a'
        finally:
            socket.socket = real_socket_cls
            if real_port_listening is not None:
                tool.port_listening = real_port_listening
            elif hasattr(tool, 'port_listening'):
                del tool.port_listening
        check('refused_port hands back a listening answer that survives '
              'the probe going stale',
              port34 is not None and listening34 is False
              and stale is None,
              f'port={port34} detail={detail34} '
              f'listening={listening34} stale={stale}')
    finally:
        fake.cleanup()

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
