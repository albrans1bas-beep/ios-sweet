#!/usr/bin/env python3
"""Tests for tools/qemu-sweet.py (the launcher: builds the QEMU command line).

The launcher is on the CI gate's critical path (rootfs.yml runs it with
--bridge in the QEMU smoke test), so the exact QEMU arguments it emits are
worth pinning. No real QEMU is needed: a fake `qemu-system-aarch64` on PATH
records its argv and exits at once, and the launcher reports the early exit
instead of hanging.

The regression that motivated this suite: the TCP-only bridge change (issue
#6) wrote `-chardev tcp,id=sweetbridge,...`, and QEMU has no `tcp` chardev
backend — rootfs run 46870937857 died in the smoke test with
"'tcp' is not a valid char driver name". The TCP listener is a `socket`
chardev; only the endpoint sweetctl connects to (`tcp:127.0.0.1:PORT` in
bridge.txt) is spelled `tcp:`.

The fake QEMU is written as a Python script; on Windows a sibling
`qemu-system-aarch64.cmd` invokes the interpreter, because the launcher's
native CreateProcess cannot start a shebang script (WinError 193) — the
same harness limitation test_qemu_settings.py probes for (issue #9). The
wrapper keeps the script's name, so the recorded argv[0] still ends in
qemu-system-aarch64 and every check reads the same on both hosts. The
stub half (checks 2-14, 17, 22, 23) is probed first and skipped with a
SKIP line only where neither form can start; the build_image check and
the rotate_log stub checks run everywhere. The probe is pinned by two
checks of its own, so a probe that cannot fail cannot ship.

Checks:
 1. build_image accepts a minimal fake SWEETXNU payload;
 2. --bridge emits `-chardev socket,id=sweetbridge,host=127.0.0.1,port=...,server=on,wait=off`;
 3. no -chardev value in the recorded argv starts with `tcp,` (the exact
    QEMU refusal from run 46870937857);
 4. bridge.txt holds `tcp:127.0.0.1:PORT` and the port matches the chardev;
 5. the virtserialport device names chardev=sweetbridge, org.sweet.bridge;
 6. without --bridge there is no sweetbridge chardev/device and no bridge.txt;
 7. the monitor is a unix: QMP socket on POSIX and a TCP loopback socket on
    Windows; either way mon.txt holds the canonical endpoint, not the QMP
    argument with ,server,nowait glued on;
 8. --tb-size 4096 on x86-64 becomes `-accel tcg,tb-size=2048` (QEMU 11.1.3
    clamps the code-gen buffer to 2 GiB; docs/TCG-TUNING.md section 3);
 9. --tb-size 1024 stays 1024;
 10. the launcher reports the fake QEMU's early exit in result.json instead
     of hanging (exit code 1, status qemu_exited).
 11. without --net the launcher says the guest has no network device
     (issue #5) and result.json records network: none;
 12. with --net the usb-net device is attached, no notice is printed, and
     result.json records network: usb-net;
 13. a usb-net attached through --extra-args counts as a NIC too — the
     escape hatch is how the binding test itself is run, so it must not
     print a notice that is not true.
 14. the default run records log_max_mb 64 and log_rotations 0 in
     result.json; --max-log 0 records 0;
 15. a negative cap is refused (exit 2);
 16. rotate_log() moves a too-big qemu.log to qemu.log.1 through a
     stubbed QMP session, in logfile order, folding what QEMU wrote to
     the temp file in the switch window into the rotated log;
 17. rotate_log() returns False and leaves the log alone when QMP
     errors or refuses the connection — a failed rotation never raises;
 18. end to end: a fake QEMU that stays up, serves QMP on the monitor
     socket and grows qemu.log past 1 MB is rotated once by the launcher
     loop under --max-log 1 (result.json says so, qemu.log.1 holds the
     old bytes).
 19. rotate_log() succeeds through an outdir with a space in it, sending
     HMP-quoted logfile paths (issue #12);
 20. rotate_log() returns False and leaves the log alone when QEMU's
     monitor rejects logfile with a diagnostic inside a successful QMP
     reply (issue #12) — the old code reported success, deleted
     qemu.log, and let QEMU keep writing to qemu.log.1.
 21. a previous run's retained qemu.log.rot survives a failed QMP
     connection and a successful later rotation (issue #18) — the old
     code deleted it before connecting, and the fix switches to a
     fresh qemu.log.rot.<pid>.<n> target per attempt instead.
 22. the startup diagnostic survives a CP1252 stdout when the version
     banner holds a CP1252 byte (issue #73) — the launch still reaches
     QEMU and writes result.json, and the banner lands backslash-escaped;
 23. the same diagnostic survives an ASCII stdout when the QEMU path
     holds an accented directory (issue #73) — the path lands
     backslash-escaped instead of aborting the launch.
 24. a monitor that greets QMP and then stops answering records
     status capture_failed, still writes result.json, and leaves no
     QEMU process holding the overlay (#141).

Run: python tools/test_sweet_qemu.py
"""
import importlib.util
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'qemu-sweet.py')
IS_WINDOWS = os.name == 'nt'

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_tool():
    spec = importlib.util.spec_from_file_location('qemu_sweet', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fake_payload():
    """A minimal SWEETXNU payload build_image() accepts (one segment)."""
    virt_base, entry_va = 0x1000000000, 0x1000001000
    adt_off, adt_size = 0x1000, 0x1000
    kernel_end, phys_base, mem_size = 0x1000100000, 0xB0000000, 0x100000000
    payload = bytearray(0x2000)
    struct.pack_into('<8sII', payload, 0, b'SWEETXNU', 1, 1)
    struct.pack_into('<7Q', payload, 0x10, virt_base, entry_va, adt_off,
                     adt_size, kernel_end, phys_base, mem_size)
    struct.pack_into('<4Q', payload, 0x2A8, virt_base, 0x2000, adt_off, adt_size)
    return bytes(payload)


FAKE_QEMU = '''#!/usr/bin/env python3
"""Record argv as JSON, exit at once (the launcher must cope)."""
import json, os, sys
log = os.environ['FAKE_QEMU_ARGV_LOG']
with open(log, 'a') as fh:
    fh.write(json.dumps(sys.argv) + '\\n')
sys.exit(0)
'''


class FakeQemu:
    """A qemu-system-aarch64 on PATH that records its argv and exits."""

    def __init__(self, tmp):
        self.bindir = os.path.join(tmp, 'bin')
        os.makedirs(self.bindir, exist_ok=True)
        self.log = os.path.join(tmp, 'argv.jsonl')
        self.script = os.path.join(self.bindir, 'qemu-system-aarch64')
        self._install(FAKE_QEMU)
        self.env = dict(os.environ)
        # The fake must win over a real installation on the developer's
        # host: QEMU_SYSTEM_AARCH64 bypasses PATH in find_qemu().
        self.env.pop('QEMU_SYSTEM_AARCH64', None)
        self.env['PATH'] = self.bindir + os.pathsep + self.env.get('PATH', '')
        self.env['FAKE_QEMU_ARGV_LOG'] = self.log

    def _install(self, source):
        """Write the fake's source and make it runnable on this host.

        Windows cannot start a shebang script through CreateProcess, so a
        .cmd wrapper calls the interpreter on the same script. `self.exe`
        is what find_qemu() discovers through PATH.
        """
        with open(self.script, 'w', encoding='utf-8') as fh:
            fh.write(source)
        if IS_WINDOWS:
            wrapper = self.script + '.cmd'
            # Keep the batch file ASCII-only: cmd.exe parses it in the OEM
            # code page, so a literal accented path would arrive mangled.
            # %~dp0 expands the wrapper's own directory at run time, after
            # the code page has done its work, so an accented outdir (the
            # issue #73 check) still reaches the interpreter intact.
            with open(wrapper, 'w', encoding='ascii', newline='') as fh:
                fh.write(f'@echo off\r\n"{sys.executable}" '
                         f'"%~dp0qemu-system-aarch64" %*\r\n')
            self.exe = wrapper
        else:
            os.chmod(self.script, 0o755)
            self.exe = self.script

    def argv(self):
        with open(self.log) as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        return json.loads(lines[-1]) if lines else []

    def chardevs(self, argv):
        out = []
        for i, a in enumerate(argv):
            if a == '-chardev' and i + 1 < len(argv):
                out.append(argv[i + 1])
        return out


def _probe_runs(exe, env):
    """True when the program at exe starts and exits 0 here.

    The probe is how the stub half decides whether to run. The fake is
    a Python script plus, on Windows, a .cmd wrapper; if neither form
    can start here, probing once keeps the suite from dying on the
    missing argv.jsonl for a harness limitation. stdin is closed: a
    bare interpreter with no script would otherwise wait on it.
    """
    try:
        r = subprocess.run([exe], encoding='utf-8', errors='replace',
                           stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, env=env, timeout=10)
    except OSError:
        return False
    return r.returncode == 0


def run_launcher(tmp, fake, extra, outname='out', secs='1'):
    payload = os.path.join(tmp, 'payload.bin')
    with open(payload, 'wb') as fh:
        fh.write(fake_payload())
    outdir = os.path.join(tmp, outname)
    r = subprocess.run([sys.executable, TOOL, payload, outdir, '--secs', secs] + extra,
                       encoding='utf-8', errors='replace', capture_output=True, text=True, env=fake.env, timeout=120)
    return r, outdir


def run_launcher_encoded(tmp, fake, outname, encoding):
    """Run the launcher with stdout/stderr to files under a restricted
    stdout encoding (issue #73: PYTHONIOENCODING=cp1252 or ascii).

    Capturing through the parent would decode the child's bytes as
    UTF-8, so the streams go to files, exactly like the issue's
    reproduction. Returns (returncode, outdir, stdout bytes).
    """
    payload = os.path.join(tmp, 'payload.bin')
    with open(payload, 'wb') as fh:
        fh.write(fake_payload())
    outdir = os.path.join(tmp, outname)
    env = dict(fake.env)
    env['PYTHONIOENCODING'] = encoding
    env.pop('QEMU_SYSTEM_AARCH64', None)
    stdout_path = os.path.join(tmp, outname + '.stdout')
    stderr_path = os.path.join(tmp, outname + '.stderr')
    with open(stdout_path, 'wb') as so, open(stderr_path, 'wb') as se:
        r = subprocess.run([sys.executable, TOOL, payload, outdir,
                            '--secs', '1'],
                           stdout=so, stderr=se, env=env, timeout=120)
    with open(stdout_path, 'rb') as fh:
        stdout_bytes = fh.read()
    return r.returncode, outdir, stdout_bytes


FAKE_QEMU_VERSIONED = '''#!/usr/bin/env python3
"""Like FAKE_QEMU, but answers --version with a CP1252 banner byte.

The launcher decodes that byte with errors='replace' (U+FFFD), which a
CP1252 stdout then rejects — issue #73: the diagnostic print aborted
the launch before QEMU was ever invoked.
"""
import json, os, sys
if '--version' in sys.argv:
    sys.stdout.buffer.write(b'QEMU emulator version 11.1.0 (caf\\xe9 build)\\n')
    sys.exit(0)
log = os.environ['FAKE_QEMU_ARGV_LOG']
with open(log, 'a') as fh:
    fh.write(json.dumps(sys.argv) + '\\n')
sys.exit(0)
'''


class FakeQemuVersioned(FakeQemu):
    """A qemu-system-aarch64 with a non-ASCII version banner (issue #73)."""

    def __init__(self, tmp):
        super().__init__(tmp)
        self._install(FAKE_QEMU_VERSIONED)


FAKE_QEMU_SLEEPING = '''#!/usr/bin/env python3
"""Stay up, serve QMP on the monitor socket, grow qemu.log past 1 MB.

The launcher only rotates a log it can see growing while QEMU runs, so
this fake (unlike FAKE_QEMU) has to live through --secs: it parses -D
and -qmp out of its argv, writes 1.1 MB to the log path at startup, then
answers QMP until killed. human-monitor-command replies are recorded
in FAKE_QEMU_CMDS_LOG; pmemsave writes size zero bytes to the file.
"""
import json, os, socket, sys, time

argv = sys.argv[1:]
log_path = argv[argv.index('-D') + 1]
qmp_arg = argv[argv.index('-qmp') + 1]
cmds_log = os.environ['FAKE_QEMU_CMDS_LOG']
with open(log_path, 'wb') as fh:
    fh.write(b'Taking exception 5 [IRQ] on CPU 0\\n' * 40000)  # ~1.1 MB
if qmp_arg.startswith('unix:'):
    # POSIX: unix:/path,server,nowait.
    sock_path = qmp_arg[len('unix:'):].split(',server,nowait')[0]
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock_path)
else:
    # Windows: tcp:127.0.0.1:PORT,server,nowait -- be QEMU's server.
    hostport = qmp_arg[len('tcp:'):].split(',')[0]
    host, port = hostport.rsplit(':', 1)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, int(port)))
srv.listen(5)
srv.settimeout(0.5)
# Safety net: a fake that outlives a crashed launcher also holds the
# launcher's inherited stdout/stderr pipes, which hangs the test's
# capture forever. QEMU is killed long before this in a healthy run.
deadline = time.time() + 60
while time.time() < deadline:
    try:
        conn, _ = srv.accept()
    except socket.timeout:
        continue
    f = conn.makefile('rw')
    f.write(json.dumps({'QMP': {'version': {'qemu': {'major': 11,
              'minor': 1, 'micro': 0}, 'package': 'fake'},
              'capabilities': []}}) + '\\n')
    f.flush()
    for line in f:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get('execute') == 'qmp_capabilities':
            f.write(json.dumps({'return': {}}) + '\\n')
        elif msg.get('execute') in ('stop', 'query-status'):
            with open(cmds_log, 'a') as fh:
                fh.write(msg['execute'] + '\\n')
            value = {} if msg['execute'] == 'stop' else {'running': False, 'status': 'paused'}
            f.write(json.dumps({'return': value}) + '\\n')
        elif msg.get('execute') == 'human-monitor-command':
            cmd = msg.get('arguments', {}).get('command-line', '')
            with open(cmds_log, 'a') as fh:
                fh.write(cmd + '\\n')
            if cmd.startswith('logfile '):
                # Model QEMU creating the new log file on a switch:
                # rotate_log() only renames qemu.log after the target
                # exists (issue #12), and the path arrives HMP-quoted.
                target = cmd[len('logfile '):]
                if target.startswith('"') and target.endswith('"'):
                    target = target[1:-1].replace('\\\\"', '"')
                    target = target.replace('\\\\\\\\', '\\\\')
                open(target, 'ab').close()
            f.write(json.dumps({'return': ''}) + '\\n')
        elif msg.get('execute') == 'pmemsave':
            args = msg.get('arguments', {})
            with open(args['filename'], 'wb') as fh:
                fh.write(b'\\0' * args['size'])
            f.write(json.dumps({'return': {}}) + '\\n')
        else:
            f.write(json.dumps({'return': {}}) + '\\n')
        f.flush()
    conn.close()
'''


class FakeQemuSleeping(FakeQemu):
    """A qemu-system-aarch64 that stays up and serves QMP (see above)."""

    def __init__(self, tmp):
        super().__init__(tmp)
        self.cmds = os.path.join(tmp, 'cmds.log')
        self._install(FAKE_QEMU_SLEEPING)
        self.env['FAKE_QEMU_CMDS_LOG'] = self.cmds

    def commands(self):
        try:
            with open(self.cmds) as fh:
                return [ln for ln in fh.read().splitlines() if ln.strip()]
        except OSError:
            return []


FAKE_QEMU_SILENT_QMP = '''#!/usr/bin/env python3
"""Stay up, greet QMP, then never answer a command (#141).

The launcher's final stop/dump waits on the monitor; before the fix a
timeout there skipped p.kill()/p.wait() and result.json, leaving QEMU
running and the overlay locked for the next job.
"""
import json, socket, sys, time

# The launcher's QMP capture waits 20 s, then kills its child. On Windows
# the child is a .cmd wrapper (python is a grandchild), so closing the
# inherited pipes here lets the test's subprocess.run see EOF instead of
# blocking until this fake's own deadline.
sys.stdout.close()
sys.stderr.close()

argv = sys.argv[1:]
qmp_arg = argv[argv.index('-qmp') + 1]
if qmp_arg.startswith('unix:'):
    sock_path = qmp_arg[len('unix:'):].split(',server,nowait')[0]
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock_path)
else:
    hostport = qmp_arg[len('tcp:'):].split(',')[0]
    host, port = hostport.rsplit(':', 1)
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, int(port)))
srv.listen(5)
srv.settimeout(0.5)
conns = []
deadline = time.time() + 45
while time.time() < deadline:
    try:
        conn, _ = srv.accept()
    except socket.timeout:
        continue
    f = conn.makefile('rw')
    f.write(json.dumps({'QMP': {'version': {'qemu': {'major': 11,
              'minor': 1, 'micro': 0}, 'package': 'fake'},
              'capabilities': []}}) + '\\n')
    f.flush()
    conns.append(conn)  # keep it open and stay silent
'''


class FakeQemuSilentQmp(FakeQemu):
    """Greets QMP, then never answers: the monitor wedge behind #141."""

    def __init__(self, tmp):
        super().__init__(tmp)
        self._install(FAKE_QEMU_SILENT_QMP)


def hmp_logfile_target(cmd):
    """The path a `logfile` HMP command names, unquoting it (issue #12).

    rotate_log() quotes the path for HMP; this is the fixture side of
    that contract — a stub modelling QEMU has to read the quoted form
    back. Returns None when the command is not a logfile switch.
    """
    if not cmd.startswith('logfile '):
        return None
    target = cmd[len('logfile '):]
    if target.startswith('"') and target.endswith('"'):
        target = target[1:-1].replace('\\"', '"').replace('\\\\', '\\')
    return target


def _hmp_quote(path):
    """Quote a path the way HMP needs it (issue #12), for the checks.

    This mirrors qemu-sweet.py's _hmp_quote instead of importing it:
    the suite pins the quoting contract, so a regression in the tool
    must fail here rather than move the expectation with it. Inside
    double quotes HMP treats backslash as an escape, so every Windows
    separator is doubled — which is why the old checks compared the
    raw logdir (single backslashes, forward-slash join) and failed on
    Windows while the rotation itself succeeded.
    """
    return '"' + path.replace('\\', '\\\\').replace('"', '\\"') + '"'


class StubSession:
    """A qmp_session stand-in: records logfile commands, answers ''.

    `hmp_text` models QEMU's monitor answering a logfile switch with a
    diagnostic in the normal `return` field instead of a top-level
    `error` (issue #12: the HMP parser rejecting a path with spaces).
    """

    def __init__(self, fail_first=False, refuse=False, hmp_text=None):
        self.commands = []
        self.fail_first = fail_first
        self.refuse = refuse
        self.hmp_text = hmp_text

    def __call__(self, mon):
        if self.refuse:
            raise ConnectionRefusedError('fake QMP server is down')

        class Sock:
            def close(self):
                pass

        def call(execute, **args):
            cmd = args.get('command-line', '')
            self.commands.append(cmd)
            if self.fail_first:
                return {'error': {'class': 'GenericError', 'desc': 'nope'}}
            if self.hmp_text is not None:
                return {'return': self.hmp_text}
            target = hmp_logfile_target(cmd)
            if target is not None:
                # QEMU creates the file a logfile switch names; the
                # launcher only renames qemu.log once that target exists
                # (issue #12), so the stub has to model the creation —
                # including the fresh qemu.log on the switch back.
                with open(target, 'ab') as fh:
                    if 'qemu.log.rot' in target:
                        # QEMU writes a line to the temp file in the
                        # switch window (the temp is a fresh
                        # qemu.log.rot.<pid>.<n> per attempt, issue #18)
                        fh.write(b'window\n')
            return {'return': ''}

        return Sock(), call


def check_final_capture(mode):
    mod = load_tool()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        payload = out / 'payload.bin'
        payload.write_bytes(fake_payload())
        periodic = out / 'fb-120s.png'
        periodic.write_bytes(b'periodic evidence')

        if mode in ('exited', 'rejected-reused', 'success'):
            (out / 'fb.raw').write_bytes(bytes([0, 0, 255, 255]) * 64)
            (out / 'fb.png').write_bytes(b'old image')
            (out / 'fb.txt').write_text('old screen')
            (out / 'regs.txt').write_text('old registers')

        sock = Mock()

        def session(mon):
            if mode == 'timeout':
                raise TimeoutError('monitor greeting timed out')

            def call(command, **args):
                if command == 'stop':
                    return {'return': {}}
                if command == 'query-status':
                    return {'return': {'running': False, 'status': 'paused'}}
                if command == 'pmemsave':
                    if mode.startswith('rejected'):
                        return {'error': {'class': 'GenericError', 'desc': 'synthetic capture rejection'}}
                    Path(args['filename']).write_bytes(bytes(args['size']))
                    return {'return': {}}
                return {'return': 'register dump' if args['command-line'] == 'info registers' else ''}

            return sock, call

        child = Mock()
        child.returncode = 7 if mode == 'exited' else None
        child.poll.return_value = child.returncode
        processing = []
        read_bytes = Path.read_bytes
        write_png = mod.write_png

        def read_frame(path):
            if path == out / 'fb.raw':
                processing.append(('read', sock.close.called, child.wait.called))
            return read_bytes(path)

        def encode_frame(*args):
            processing.append(('encode', sock.close.called, child.wait.called))
            return write_png(*args)

        args = [TOOL, str(payload), tmp, '--secs', '0', '--panel', '8x8']
        with patch.object(sys, 'argv', args), \
                patch.object(mod, 'find_qemu', return_value='fake-qemu'), \
                patch.object(mod.subprocess, 'run', return_value=Mock(stdout='fake QEMU')), \
                patch.object(mod.subprocess, 'Popen', return_value=child), \
                patch.object(Path, 'read_bytes', read_frame), \
                patch.object(mod, 'write_png', encode_frame), \
                patch.object(mod, 'qmp_session', side_effect=session) as monitor:
            rc = mod.main()

        record = json.loads((out / 'result.json').read_text())
        check(f'{mode}: temporary RAM removed and periodic frame preserved',
              not (out / 'ram.bin').exists() and periodic.read_bytes() == b'periodic evidence')
        if mode == 'exited':
            retained = [name for name in ('fb.raw', 'fb.png', 'fb.txt', 'regs.txt')
                        if (out / name).exists()]
            check('early exit clears previous final framebuffer and registers',
                  not retained, f'retained={retained!r}')
            check('early exit retains return code and skips final capture',
                  rc == 1 and record['status'] == 'qemu_exited' and record['qemu_returncode'] == 7
                  and not monitor.called and not child.kill.called)
        else:
            check(f'{mode}: child killed and reaped after final capture attempt',
                  [c[0] for c in child.method_calls][-2:] == ['kill', 'wait'] and monitor.called)
            if mode == 'timeout':
                check('QMP timeout returns a failed run record without final frame',
                      rc == 1 and record['status'] == 'capture_failed'
                      and 'greeting timed out' in record['error']
                      and not (out / 'fb.png').exists())
            elif mode.startswith('rejected'):
                check(f'{mode}: rejected framebuffer fails with the monitor diagnostic',
                      rc == 1 and record['status'] == 'capture_failed'
                      and 'synthetic capture rejection' in record['error'])
                check(f'{mode}: no final framebuffer artifacts survive',
                      all(not (out / name).exists() for name in ('fb.raw', 'fb.png', 'fb.txt')))
            else:
                check('final monitor closed and child reaped before reading or encoding the frame',
                      processing == [('read', True, True), ('encode', True, True)],
                      f'observed={processing!r}')
                expected = out / 'expected-black.png'
                mod.write_png(expected, bytes(8 * 8 * 4))
                check('ordinary capture saves the fresh frame and registers',
                      rc is None and record['status'] == 'not_decoded'
                      and (out / 'fb.png').read_bytes() == expected.read_bytes()
                      and not (out / 'fb.txt').exists() and (out / 'regs.txt').read_text() == 'register dump')


def check_symbol_capture(ring_mode, total_mode, pause='paused'):
    mod = load_tool()
    label = f'symbol capture ({ring_mode} ring, {total_mode} counter, {pause})'
    current = {'sweet_log_ring': b'new log!'.ljust(64, b'\0'),
               'sweet_log_total': struct.pack('<Q', 8)}
    modes = dict(zip(current, (ring_mode, total_mode)))
    base = 0x1000000000
    symbols = {'_iso_font': base, '_sweet_log_ring': base + 128,
               '_sweet_log_total': base + 256}
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        payload = out / 'payload.bin'
        payload.write_bytes(fake_payload())
        args = [TOOL, str(payload), tmp, '--secs', '0', '--panel', '8x8',
                '--kernel', 'synthetic']
        for name, data in current.items():
            args += ['--dump-symbol', f'{name}:{len(data)}']
            old = b'old log'.ljust(64, b'\0') if name == 'sweet_log_ring' else struct.pack('<Q', 7)
            (out / f'{name}.bin').write_bytes(old)
            (out / f'{name}-120s.bin').write_bytes(b'periodic')

        commands = []
        periodic = out / 'fb-120s.png'
        periodic.write_bytes(b'periodic frame')

        def call(command, **kwargs):
            commands.append(command)
            if command == 'stop':
                if pause == 'rejected':
                    return {'error': {'desc': 'stop rejected'}}
                return {'return': {}}
            if command == 'query-status':
                if pause == 'unknown':
                    return {'return': {}}
                return {'return': {'running': pause == 'running', 'status': pause}}
            if command != 'pmemsave':
                return {'return': ''}
            path = Path(kwargs['filename'])
            if path.stem in current:
                mode, data = modes[path.stem], current[path.stem]
                if mode == 'rejected':
                    # Even a full-sized file cannot override a QMP error.
                    path.write_bytes(data)
                    return {'error': {'desc': 'rejected symbol'}}
                if mode != 'missing':
                    path.write_bytes(data[:-1] if mode == 'short' else data)
            else:
                path.write_bytes(bytes(kwargs['size']))
            return {'return': {}}

        child = Mock()
        child.poll.return_value = None
        with patch.object(sys, 'argv', args), \
                patch.object(mod, 'find_qemu', return_value='fake-qemu'), \
                patch.object(mod.shutil, 'which', return_value=None), \
                patch.object(mod, 'macho_symbols', return_value=symbols), \
                patch.object(mod.subprocess, 'run', return_value=Mock(stdout='fake QEMU')), \
                patch.object(mod.subprocess, 'Popen', return_value=child), \
                patch.object(mod, 'qmp_session', return_value=(Mock(), call)):
            rc = mod.main()
        record = json.loads((out / 'result.json').read_text())
        extracted = subprocess.run([sys.executable, os.path.join(HERE, 'sweetlog-extract.py'),
                                    str(out / 'sweet_log_ring.bin'), str(out / 'sweet_log_total.bin')],
                                   capture_output=True)
        if pause != 'paused':
            expected = ['stop'] if pause == 'rejected' else ['stop', 'query-status']
            final_files = ['fb.png', 'regs.txt', 'fb.txt', 'fb.raw',
                           'sweet_log_ring.bin', 'sweet_log_total.bin']
            check(label, rc == 1 and record['status'] == 'capture_failed'
                  and commands == expected and extracted.returncode == 2
                  and all(not (out / name).exists() for name in final_files))
        elif ring_mode == total_mode == 'ok':
            check(label, rc is None and record['status'] == 'blank_screen'
                  and extracted.returncode == 0 and extracted.stdout == b'new log!'
                  and all((out / f'{name}.bin').read_bytes() == data
                          for name, data in current.items()))
        else:
            check(label, rc == 1 and record['status'] == 'capture_failed'
                  and extracted.returncode == 2 and not extracted.stdout
                  and all(not (out / f'{name}.bin').exists() for name in current))
        check(f'{label}: independent evidence retained and child reaped',
              (out / 'fb.png').is_file() == (pause == 'paused')
              and periodic.read_bytes() == b'periodic frame'
              and all((out / f'{name}-120s.bin').read_bytes() == b'periodic' for name in current)
              and [c[0] for c in child.method_calls][-2:] == ['kill', 'wait'])


def main():
    mod = load_tool()

    for mode in ('success', 'rejected-reused', 'rejected-clean', 'timeout', 'exited'):
        check_final_capture(mode)

    for pause in ('rejected', 'running', 'unknown'):
        check_symbol_capture('ok', 'ok', pause)

    for modes in [('ok', 'ok'), ('rejected', 'ok'), ('ok', 'rejected'),
                  ('rejected', 'rejected'), ('missing', 'ok'), ('ok', 'missing'),
                  ('short', 'ok'), ('ok', 'short')]:
        check_symbol_capture(*modes)

    # 1: the fixture itself is a payload build_image() accepts
    # (entry_pa is a physical address: entry_va + phys_base - virt_base)
    try:
        phys_base, img, ba_pa, entry_pa, virt_base = mod.build_image(fake_payload())
        ok = (phys_base == 0xB0000000 and entry_pa == 0xB0001000
              and ba_pa == 0xB0104000 and len(img) == 0x108000)
        detail = (f'phys_base={phys_base:#x} entry_pa={entry_pa:#x} '
                  f'ba_pa={ba_pa:#x} img={len(img)} bytes')
    except Exception as e:  # noqa: BLE001 - the check is the point
        ok, detail = False, f'{type(e).__name__}: {e}'
    check('build_image accepts a minimal fake SWEETXNU payload', ok, detail)

    with tempfile.TemporaryDirectory() as tmp:
        fake = FakeQemu(tmp)
        # The probe must bite both ways: a program that starts is
        # runnable and a missing one is not (the Windows case, where
        # the shebang fake cannot start at all).
        check('probe: an executable program is detected as runnable',
              _probe_runs(sys.executable, dict(os.environ)))
        check('probe: a missing program is detected as unrunnable',
              not _probe_runs(os.path.join(HERE, 'no-such-program'),
                              dict(os.environ)))
        qemu_runs = _probe_runs(fake.exe, fake.env)
        # The probe runs the fake once with no arguments, which leaves
        # a one-line recording behind; clear it so the first real run
        # reads only its own argv.
        if os.path.exists(fake.log):
            os.unlink(fake.log)
        if not qemu_runs:
            print('SKIP - bridge/chardev/tb-size/net/log-cap checks: the '
                  'fake QEMU cannot start on this host')
        else:
            r, outdir = run_launcher(tmp, fake, ['--bridge'])
            argv = fake.argv()
            chardevs = fake.chardevs(argv)
            bridge = [c for c in chardevs if 'id=sweetbridge' in c]

            # 2: the regression — the bridge chardev must be a socket chardev
            ok = (len(bridge) == 1 and bridge[0].startswith('socket,id=sweetbridge,')
                  and 'host=127.0.0.1,' in bridge[0]
                  and ',server=on,wait=off' in bridge[0])
            check('--bridge emits a socket chardev, not a tcp one', ok,
                  bridge[0] if bridge else f'chardevs={chardevs!r} rc={r.returncode}')

            # 3: nothing in the argv may repeat the run-46870937857 refusal
            bad = [c for c in chardevs if c.startswith('tcp,')]
            check('no -chardev value starts with tcp, (QEMU has no tcp backend)',
                  not bad, f'bad={bad!r}')

            # 4: bridge.txt holds the tcp: endpoint on the chardev's port
            endpoint = ''
            try:
                endpoint = open(os.path.join(outdir, 'bridge.txt')).read().strip()
            except OSError as e:
                endpoint = f'<missing: {e}>'
            port = ''
            if bridge:
                for part in bridge[0].split(','):
                    if part.startswith('port='):
                        port = part[5:]
            check('bridge.txt endpoint matches the chardev port',
                  endpoint == f'tcp:127.0.0.1:{port}' and bool(port),
                  f'endpoint={endpoint!r} port={port!r}')

            # 5: the virtserialport device hangs off that chardev
            devices = [argv[i + 1] for i, a in enumerate(argv)
                       if a == '-device' and i + 1 < len(argv)]
            ok = any(d.startswith('virtserialport,chardev=sweetbridge,')
                     and 'name=org.sweet.bridge' in d for d in devices)
            check('virtserialport uses chardev=sweetbridge, name=org.sweet.bridge',
                  ok, f'devices={devices!r}')

            # 6: without --bridge, nothing sweetbridge-shaped appears
            # (its own outdir: the bridged run's bridge.txt must not leak in)
            r2, outdir2 = run_launcher(tmp, fake, [], 'out-nobridge')
            argv2 = fake.argv()
            check('without --bridge there is no sweetbridge chardev or device',
                  not any('sweetbridge' in a for a in argv2),
                  f'argv2 has {sum("sweetbridge" in a for a in argv2)} matches')
            check('without --bridge there is no bridge.txt',
                  not os.path.exists(os.path.join(outdir2, 'bridge.txt')))

            # 7: the monitor is a unix: QMP socket on POSIX and a TCP
            # loopback socket on Windows (no usable AF_UNIX in those QEMU
            # builds); either way mon.txt holds the canonical endpoint,
            # not the QEMU chardev argument with ,server,nowait glued on.
            qmp = [argv[i + 1] for i, a in enumerate(argv)
                   if a == '-qmp' and i + 1 < len(argv)]
            mon_txt = ''
            try:
                mon_txt = open(os.path.join(outdir, 'mon.txt')).read().strip()
            except OSError:
                pass
            if IS_WINDOWS:
                suffix = ',server,nowait'
                ok = (len(qmp) == 1 and qmp[0].startswith('tcp:127.0.0.1:')
                      and qmp[0].endswith(suffix)
                      and mon_txt == qmp[0][:-len(suffix)])
                label = ('monitor is a TCP loopback QMP socket on Windows; '
                         'mon.txt holds the canonical endpoint')
            else:
                ok = (len(qmp) == 1
                      and qmp[0] == f'unix:{outdir}/mon.sock,server,nowait'
                      and mon_txt == f'unix:{outdir}/mon.sock')
                label = ('monitor is a unix QMP socket; mon.txt holds the '
                         'bare path')
            check(label, ok, f'qmp={qmp!r} mon.txt={mon_txt!r}')

            # 8 + 9: tb-size is clamped to 2048 on x86-64, honoured below it
            r3, _ = run_launcher(tmp, fake, ['--tb-size', '4096'], 'out-tb4096')
            argv3 = fake.argv()
            accel = [argv3[i + 1] for i, a in enumerate(argv3)
                     if a == '-accel' and i + 1 < len(argv3)]
            check('--tb-size 4096 becomes tcg,tb-size=2048 on x86-64',
                  accel == ['tcg,tb-size=2048'], f'accel={accel!r}')
            r4, _ = run_launcher(tmp, fake, ['--tb-size', '1024'], 'out-tb1024')
            argv4 = fake.argv()
            accel4 = [argv4[i + 1] for i, a in enumerate(argv4)
                      if a == '-accel' and i + 1 < len(argv4)]
            check('--tb-size 1024 stays 1024', accel4 == ['tcg,tb-size=1024'],
                  f'accel={accel4!r}')

            # 10: the early exit is reported, not hung on
            result = {}
            try:
                result = json.load(open(os.path.join(outdir, 'result.json')))
            except (OSError, ValueError):
                pass
            check('fake QEMU exit is reported as qemu_exited (exit code 1)',
                  r.returncode == 1 and result.get('status') == 'qemu_exited'
                  and result.get('qemu_returncode') == 0,
                  f'rc={r.returncode} result={result!r}')

            # 11: without --net the launcher says the guest has no NIC
            # (issue #5: a blank Safari page must not read like a render bug)
            result2 = {}
            try:
                result2 = json.load(open(os.path.join(outdir2, 'result.json')))
            except (OSError, ValueError):
                pass
            check('without --net the launcher says the guest has no network device',
                  'guest has no network device (see docs/VIRTIO-NET.md)' in r2.stderr
                  and result2.get('network') == 'none',
                  f'network={result2.get("network")!r}')

            # 12: with --net the device is attached and nothing is said
            r5, outdir5 = run_launcher(tmp, fake, ['--net'], 'out-net')
            argv5 = fake.argv()
            devices5 = [argv5[i + 1] for i, a in enumerate(argv5)
                        if a == '-device' and i + 1 < len(argv5)]
            result5 = {}
            try:
                result5 = json.load(open(os.path.join(outdir5, 'result.json')))
            except (OSError, ValueError):
                pass
            check('with --net the usb-net device is attached and no notice is printed',
                  any(d.startswith('usb-net,netdev=net0') for d in devices5)
                  and 'guest has no network device' not in r5.stderr
                  and result5.get('network') == 'usb-net',
                  f'devices={devices5!r} network={result5.get("network")!r}')

            # 13: a usb-net through --extra-args counts as a NIC too
            r6, outdir6 = run_launcher(
                tmp, fake,
                ['--extra-args',
                 '-device qemu-xhci,id=xhci2 -netdev user,id=n1 '
                 '-device usb-net,netdev=n1,bus=xhci.2'],
                'out-extra-net')
            result6 = {}
            try:
                result6 = json.load(open(os.path.join(outdir6, 'result.json')))
            except (OSError, ValueError):
                pass
            check('a usb-net attached through --extra-args counts as a NIC',
                  'guest has no network device' not in r6.stderr
                  and result6.get('network') == 'usb-net',
                  f'network={result6.get("network")!r}')

            # 14: the log cap is recorded; the default is 64 MB, 0 disables it,
            # and a negative cap is refused (issue #7)
            check('default run records log_max_mb 64 and log_rotations 0',
                  result.get('log_max_mb') == 64
                  and result.get('log_rotations') == 0,
                  f'result={result!r}')
            r7, outdir7 = run_launcher(tmp, fake, ['--max-log', '0'], 'out-nolog')
            result7 = {}
            try:
                result7 = json.load(open(os.path.join(outdir7, 'result.json')))
            except (OSError, ValueError):
                pass
            check('--max-log 0 records log_max_mb 0 and never rotates',
                  result7.get('log_max_mb') == 0
                  and result7.get('log_rotations') == 0,
                  f'result7={result7!r}')
            r8, _ = run_launcher(tmp, fake, ['--max-log', '-1'], 'out-neglog')
            check('--max-log -1 is refused (exit 2)',
                  r8.returncode == 2 and '--max-log needs MB >= 0' in r8.stderr,
                  f'rc={r8.returncode}')

        # 15: rotate_log() through a stubbed QMP session — the real helper,
        # no guest, no socket
        logdir = os.path.join(tmp, 'rotate-unit')
        os.makedirs(logdir)
        with open(os.path.join(logdir, 'qemu.log'), 'wb') as fh:
            fh.write(b'old log\n')
        stub = StubSession()
        ok = mod.rotate_log('unused-mon', logdir, session_fn=stub)
        rotated = b''
        try:
            rotated = open(os.path.join(logdir, 'qemu.log.1'), 'rb').read()
        except OSError:
            pass
        # The paths are compared unquoted (what QEMU was told to switch
        # to) and the raw commands against the quoted form: the old
        # check compared the raw logdir, which never matches the
        # HMP-escaped command on a host whose paths hold backslashes.
        targets = [hmp_logfile_target(c) for c in stub.commands]
        check('rotate_log moves qemu.log to qemu.log.1 in logfile order, '
              'folding the switch-window line in',
              ok and rotated == b'old log\nwindow\n'
              and open(os.path.join(logdir, 'qemu.log'), 'rb').read() == b''
              and not os.path.exists(os.path.join(logdir, 'qemu.log.rot'))
              and not [f for f in os.listdir(logdir)
                       if f.startswith('qemu.log.rot')]
              and len(stub.commands) == 2
              and targets[0] is not None
              and os.path.dirname(targets[0]) == logdir
              and os.path.basename(targets[0]).startswith('qemu.log.rot.')
              and targets[1] == os.path.join(logdir, 'qemu.log')
              and stub.commands[0] == 'logfile ' + _hmp_quote(targets[0])
              and stub.commands[1] == 'logfile ' + _hmp_quote(targets[1]),
              f'rotated={rotated!r} commands={stub.commands!r}')

        # 16: rotate_log() never raises and never touches the log when
        # QMP fails — a failed rotation is the old behaviour, not a crash
        logdir2 = os.path.join(tmp, 'rotate-fail')
        os.makedirs(logdir2)
        with open(os.path.join(logdir2, 'qemu.log'), 'wb') as fh:
            fh.write(b'stays\n')
        stub_fail = StubSession(fail_first=True)
        ok_fail = mod.rotate_log('unused-mon', logdir2, session_fn=stub_fail)
        stub_down = StubSession(refuse=True)
        ok_down = mod.rotate_log('unused-mon', logdir2, session_fn=stub_down)
        kept = open(os.path.join(logdir2, 'qemu.log'), 'rb').read()
        check('rotate_log returns False and leaves the log alone on a QMP '
              'error and on a refused connection',
              ok_fail is False and ok_down is False and kept == b'stays\n'
              and not os.path.exists(os.path.join(logdir2, 'qemu.log.1')),
              f'fail={ok_fail} down={ok_down} kept={kept!r}')

        if not qemu_runs:
            print('SKIP - live log-rotation check: the fake QEMU cannot '
                  'start on this host')
        else:
            # 17: end to end — a live fake QEMU growing qemu.log past 1 MB is
            # rotated once by the launcher loop under --max-log 1
            sleepy = FakeQemuSleeping(tmp)
            r9, outdir9 = run_launcher(tmp, sleepy, ['--max-log', '1'],
                                       'out-rotate', secs='6')
            result9 = {}
            try:
                result9 = json.load(open(os.path.join(outdir9, 'result.json')))
            except (OSError, ValueError):
                pass
            rotated9 = os.path.join(outdir9, 'qemu.log.1')
            rotated9_size = (os.path.getsize(rotated9)
                             if os.path.exists(rotated9) else -1)
            cmds9 = sleepy.commands()
            targets9 = [hmp_logfile_target(c) for c in cmds9]
            check('live run rotates qemu.log once past 1 MB (logfile, move, '
                  'logfile) and records it',
                  r9.returncode == 0 and result9.get('log_rotations') == 1
                  and result9.get('log_max_mb') == 1
                  and rotated9_size > 1024 * 1024
                  and len(cmds9) == 5
                  and targets9[0] is not None
                  and os.path.dirname(targets9[0]) == outdir9
                  and os.path.basename(targets9[0]).startswith(
                      'qemu.log.rot.')
                  and targets9[1] == os.path.join(outdir9, 'qemu.log')
                  and cmds9[0] == 'logfile ' + _hmp_quote(targets9[0])
                  and cmds9[1] == 'logfile ' + _hmp_quote(targets9[1])
                  and cmds9[2:] == ['stop', 'query-status', 'info registers'],
                  f'rc={r9.returncode} result9={result9!r} '
                  f'rotated9={rotated9_size} cmds={cmds9!r}')

        # 18: rotate_log() through an outdir with a space in it — the
        # exact shape from issue #12. The paths go out HMP-quoted, the
        # stub models QEMU switching files, and the rotation succeeds.
        logdir3 = os.path.join(tmp, 'rotate with space')
        os.makedirs(logdir3)
        with open(os.path.join(logdir3, 'qemu.log'), 'wb') as fh:
            fh.write(b'spaced\n')
        stub_space = StubSession()
        ok_space = mod.rotate_log('unused-mon', logdir3,
                                  session_fn=stub_space)
        rotated3 = b''
        try:
            rotated3 = open(os.path.join(logdir3, 'qemu.log.1'),
                            'rb').read()
        except OSError:
            pass
        targets3 = [hmp_logfile_target(c) for c in stub_space.commands]
        check('rotate_log succeeds through a space in the outdir, '
              'sending HMP-quoted logfile paths',
              ok_space and rotated3 == b'spaced\nwindow\n'
              and open(os.path.join(logdir3, 'qemu.log'),
                       'rb').read() == b''
              and len(stub_space.commands) == 2
              and targets3[0] is not None
              and os.path.dirname(targets3[0]) == logdir3
              and os.path.basename(targets3[0]).startswith('qemu.log.rot.')
              and targets3[1] == os.path.join(logdir3, 'qemu.log')
              and stub_space.commands[0] == (
                  'logfile ' + _hmp_quote(targets3[0]))
              and stub_space.commands[1] == (
                  'logfile ' + _hmp_quote(targets3[1])),
              f'ok={ok_space} rotated={rotated3!r} '
              f'commands={stub_space.commands!r}')

        # 19: rotate_log() refuses a monitor diagnostic returned in a
        # successful QMP envelope (issue #12) — the old code returned
        # True here, deleted qemu.log, and let QEMU keep writing to
        # qemu.log.1 while the launch loop watched a missing file.
        logdir4 = os.path.join(tmp, 'rotate with space too')
        os.makedirs(logdir4)
        with open(os.path.join(logdir4, 'qemu.log'), 'wb') as fh:
            fh.write(b'stays\n')
        stub_hmp = StubSession(
            hmp_text='logfile: extraneous characters at the end of '
                     'line\r\n')
        ok_hmp = mod.rotate_log('unused-mon', logdir4, session_fn=stub_hmp)
        kept4 = open(os.path.join(logdir4, 'qemu.log'), 'rb').read()
        targets_hmp = [hmp_logfile_target(c) for c in stub_hmp.commands]
        check('rotate_log returns False and leaves the log alone when '
              'the monitor rejects logfile inside a successful QMP reply',
              ok_hmp is False and kept4 == b'stays\n'
              and not os.path.exists(os.path.join(logdir4, 'qemu.log.1'))
              and len(stub_hmp.commands) == 1
              and targets_hmp[0] is not None
              and os.path.dirname(targets_hmp[0]) == logdir4
              and os.path.basename(targets_hmp[0]).startswith(
                  'qemu.log.rot.')
              and stub_hmp.commands[0] == (
                  'logfile ' + _hmp_quote(targets_hmp[0])),
              f'ok={ok_hmp} kept={kept4!r} '
              f'commands={stub_hmp.commands!r}')

        # 21: a previous run's retained rotation tail survives a failed
        # monitor connection and a successful later rotation (issue
        # #18) — the exact repro: a reused outdir holding qemu.log and
        # a qemu.log.rot the previous run left behind when its switch
        # back failed.
        logdir5 = os.path.join(tmp, 'rotate-reuse')
        os.makedirs(logdir5)
        with open(os.path.join(logdir5, 'qemu.log'), 'wb') as fh:
            fh.write(b'current run\n')
        with open(os.path.join(logdir5, 'qemu.log.rot'), 'wb') as fh:
            fh.write(b'previous tail\n')

        def session_down(mon):
            raise TimeoutError('fake QMP connect timed out')

        def read_or_deleted(path):
            try:
                return open(path, 'rb').read()
            except OSError:
                return b'<deleted>'

        ok_down5 = mod.rotate_log('unused-mon', logdir5,
                                  session_fn=session_down)
        kept5 = read_or_deleted(os.path.join(logdir5, 'qemu.log.rot'))
        kept_log5 = read_or_deleted(os.path.join(logdir5, 'qemu.log'))
        stub5 = StubSession()
        ok5 = mod.rotate_log('unused-mon', logdir5, session_fn=stub5)
        tail5 = read_or_deleted(os.path.join(logdir5, 'qemu.log.rot'))
        rotated5 = read_or_deleted(os.path.join(logdir5, 'qemu.log.1'))
        if rotated5 == b'<deleted>':
            rotated5 = b''
        targets5 = [hmp_logfile_target(c) for c in stub5.commands]
        check('a retained qemu.log.rot survives a failed QMP connection '
              'and a later successful rotation (issue #18)',
              ok_down5 is False and kept5 == b'previous tail\n'
              and kept_log5 == b'current run\n'
              and ok5 and tail5 == b'previous tail\n'
              and rotated5 == b'current run\nwindow\n'
              and len(stub5.commands) == 2
              and targets5[0] is not None
              and targets5[0] != os.path.join(logdir5, 'qemu.log.rot')
              and os.path.dirname(targets5[0]) == logdir5
              and os.path.basename(targets5[0]).startswith('qemu.log.rot.')
              and targets5[1] == os.path.join(logdir5, 'qemu.log')
              and stub5.commands[0] == (
                  'logfile ' + _hmp_quote(targets5[0]))
              and stub5.commands[1] == (
                  'logfile ' + _hmp_quote(targets5[1])),
              f'down={ok_down5} kept={kept5!r} ok={ok5} tail={tail5!r} '
              f'rotated={rotated5!r} commands={stub5.commands!r}')

        if not qemu_runs:
            print('SKIP - CP1252/accented-path diagnostic checks: the '
                  'fake QEMU cannot start on this host')
        else:
            # 22: the startup diagnostic survives a CP1252 stdout when the
            # version banner holds a CP1252 byte (issue #73) — the old code
            # died with UnicodeEncodeError on the U+FFFD the launcher's
            # errors='replace' decode left behind, before QEMU was invoked.
            fake_ver = FakeQemuVersioned(tmp)
            rc22, outdir22, stdout22 = run_launcher_encoded(
                tmp, fake_ver, 'out-cp1252', 'cp1252')
            argv22 = fake_ver.argv()
            result22 = {}
            try:
                result22 = json.load(open(os.path.join(outdir22,
                                                       'result.json')))
            except (OSError, ValueError):
                pass
            check('CP1252 stdout + CP1252 version banner still reaches QEMU '
                  'and writes result.json, banner backslash-escaped',
                  rc22 == 1 and result22.get('status') == 'qemu_exited'
                  and len(argv22) > 1 and argv22[0].endswith(
                      'qemu-system-aarch64')
                  and b'\\ufffd' in stdout22,
                  f'rc={rc22} result={result22!r} argv={argv22!r} '
                  f'stdout={stdout22[-160:]!r}')

            # 23: the same diagnostic survives an ASCII stdout when the
            # QEMU path holds an accented directory (issue #73) — the path
            # lands backslash-escaped instead of aborting the launch.
            accented = os.path.join(tmp, 'caf\u00e9')
            os.makedirs(accented, exist_ok=True)
            fake_acc = FakeQemu(accented)
            rc23, outdir23, stdout23 = run_launcher_encoded(
                tmp, fake_acc, 'out-ascii', 'ascii')
            argv23 = fake_acc.argv()
            result23 = {}
            try:
                result23 = json.load(open(os.path.join(outdir23,
                                                       'result.json')))
            except (OSError, ValueError):
                pass
            check('ASCII stdout + accented QEMU path still reaches QEMU and '
                  'writes result.json, path backslash-escaped',
                  rc23 == 1 and result23.get('status') == 'qemu_exited'
                  and len(argv23) > 1
                  and b'\\xe9' in stdout23,
                  f'rc={rc23} result={result23!r} argv={argv23!r} '
                  f'stdout={stdout23[-160:]!r}')

            # 24: a monitor that greets QMP then wedges must not skip the
            # kill/reap or the run record (issue #141). The final capture
            # waits 20 s for a reply, records capture_failed, and the fake
            # is gone when the launcher returns.
            silent = FakeQemuSilentQmp(tmp)
            rc24, outdir24 = run_launcher(tmp, silent, [], 'out-silent-qmp',
                                          secs='1')
            result24 = {}
            try:
                result24 = json.load(open(os.path.join(outdir24,
                                                       'result.json')))
            except (OSError, ValueError):
                pass
            ep24 = ''
            try:
                ep24 = open(os.path.join(outdir24, 'mon.txt')).read().strip()
            except OSError:
                pass
            alive = True
            try:
                if ep24.startswith('tcp:'):
                    host, port = ep24[4:].rsplit(':', 1)
                    c = socket.create_connection((host, int(port)), timeout=1)
                else:
                    c = socket.socket(socket.AF_UNIX)
                    c.settimeout(1)
                    c.connect(ep24[5:])
                c.close()
            except OSError:
                alive = False
            check('a wedged QMP monitor records capture_failed, writes '
                  'result.json and leaves no QEMU running (issue #141)',
                  rc24.returncode == 1
                  and result24.get('status') == 'capture_failed'
                  and 'final capture failed' in rc24.stderr
                  and (IS_WINDOWS or not alive),
                  f'rc={rc24.returncode} result={result24!r} alive={alive} '
                  f'ep={ep24!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
