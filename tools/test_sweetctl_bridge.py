#!/usr/bin/env python3
"""Test sweetctl.py bridge framing against a fake framed bridge server.

The bridge is TCP loopback only (issue #6): the fake servers bind
127.0.0.1 on a free port and sweetctl gets tcp:host:port, the same
wire a Windows box uses — no Unix socket anywhere in this file, so
the suite runs on Windows instead of crashing on AF_UNIX.

Covers GUEST-BRIDGE.md checklist item 2 (length-prefixed frames):
  1. ping round-trip returns the version, exit 0
  2. launch pings first, then launches, exit 0
  3. install of a small file: one chunk, bytes reassemble, exit 0
  4. install of a 150 KiB file: 3 chunks, per-chunk sha256 verified, exit 0
  5. install of a directory: zipped, valid zip with the dir's files, exit 0
  6. no listener: exit 2 (bridge not installed yet)
  7. old JSON-line server (no length prefix): exit 2 (framing mismatch)
  8. helper error on launch: exit 1
  9. helper error on a chunk ack: install exits 1
 10. file-put small file: one chunk, bytes reassembled, sha256 verified,
     guest destination printed (Downloads for .txt), exit 0
 11. file-put 150 KiB file: 3 chunk frames, per-chunk progress on stderr,
     bytes reassembled, exit 0
 12. file-put photo.jpg: destination is /var/mobile/Media (Photos), exit 0
 13. file-put --name: the override name travels, not the basename
 14. file-put missing file / directory / bad --name: exit 1, nothing sent
 15. file-put helper chunk error / wrong whole-file sha256 in the final
     ack: exit 1
 16. no AF_UNIX in sweetctl.py (issue #6 acceptance 4, enforced here)
 17. --bridge with a non-tcp value is refused, exit 2
 18. file-put against the REAL sweetbridge.c host-test build: a .txt lands
     in Media/Downloads and a .jpg in Media, both byte-identical
     (skipped on Windows: the runner's MinGW gcc exists but
     sweetbridge.c needs POSIX headers — sys/socket.h, arpa/inet.h —
     so the host-test build cannot compile there; the Linux CI run
     still builds and exercises it)
 19. clip-set: text reaches the fake bridge, exit 0, pinged first
 20. clip-set unicode + empty text round-trip
 21. clip-get prints the pasteboard text; --out writes it to a file
 22. clip-get on an empty pasteboard prints nothing, exit 0
 23. helper error on clip-set / clip-get: exit 1
 24. clip-set / clip-get with no listener: exit 2
 25. the suite's own verdict lines print on a cp1252 console:
     check() escapes non-ASCII in its evidence, so the unicode
     clip-set check no longer aborts the run the way it did on
     Windows (issue #9); the file-put success line in sweetctl.py
     is ASCII-only too (the U+2026 it ended with came back as byte
     0x85 under cp1252, which the suite's UTF-8 decode choked on)
Run: python3 test_sweetctl_bridge.py
"""
import hashlib, json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, time, zipfile
import sweetctl

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
SWEETCTL = os.path.join(HERE, 'sweetctl.py')

FAILURES = []


def _ascii(line):
    # A verdict line can carry non-ASCII — the clip-set unicode check
    # prints repr('مرحبا 🌍') — and on Windows this suite's own stdout
    # is cp1252, which cannot encode it: printing the raw line aborted
    # the whole run at that check (issue #9). Escape non-ASCII so every
    # verdict prints, on any code page, with the evidence still readable
    # as \u0645\u0631\u062d\u0628\u0627.
    return line.encode('ascii', 'backslashreplace').decode('ascii')


def _host_test_buildable(platform, gcc):
    """Can sweetbridge.c compile as a host-test binary on this host?

    Windows has a gcc (MinGW, via Git) so "gcc exists" is not enough:
    the host-test build needs POSIX headers — sys/socket.h,
    arpa/inet.h, unistd.h — which MinGW does not provide, so run
    47001695020 failed the whole bridge suite on that one check even
    though every protocol check passed. No gcc at all is the same
    answer on any platform.
    """
    return platform != 'win32' and gcc is not None


def check(name, cond, extra=''):
    line = ('PASS' if cond else 'FAIL') + ' ' + name
    if extra:
        line += ' ' + extra
    print(_ascii(line))
    if not cond:
        FAILURES.append(name)


def read_frame(conn):
    raw = b''
    while len(raw) < 4:
        chunk = conn.recv(4 - len(raw))
        if not chunk:
            return None
        raw += chunk
    (n,) = struct.unpack('>I', raw)
    if n == 0 or n > 64 * 1024 * 1024:
        return None
    body = b''
    while len(body) < n:
        chunk = conn.recv(n - len(body))
        if not chunk:
            return None
        body += chunk
    return sweetctl.split_frame(body)


def send_frame(conn, header, payload=b''):
    body = json.dumps(header).encode() + payload
    conn.sendall(struct.pack('>I', len(body)) + body)


class FakeBridge(threading.Thread):
    """A framed bridge server. mode: 'ok' | 'launch-error' | 'chunk-error'
    | 'bad-final-sha' | 'clip-error'."""

    def __init__(self, mode='ok'):
        super().__init__(daemon=True)
        self.mode = mode
        self.commands = []          # cmds seen, in order
        self.received = b''         # reassembled install payload
        self.install_name = None
        self.fileput_received = b''  # reassembled file-put payload
        self.fileput_name = None
        self.fileput_path = None
        self.clipboard = ''         # guest pasteboard text
        self.stop = False
        # TCP loopback on a free port (issue #6): the same wire a
        # Windows box uses. Bound here so the endpoint is known
        # before the thread starts.
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.bind(('127.0.0.1', 0))
        self.port = self._srv.getsockname()[1]
        self.endpoint = f'tcp:127.0.0.1:{self.port}'

    def run(self):
        srv = self._srv
        srv.listen(5)
        srv.settimeout(0.5)
        while not self.stop:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(5.0)
                try:
                    while True:
                        frame = read_frame(conn)
                        if frame is None:
                            break
                        header, payload = frame
                        cmd = header.get('cmd')
                        self.commands.append(cmd)
                        if cmd == 'ping':
                            send_frame(conn, {'ok': True, 'version': '1'})
                        elif cmd == 'launch':
                            if self.mode == 'launch-error':
                                send_frame(conn, {'ok': False,
                                                  'error': 'no such app'})
                            else:
                                send_frame(conn, {'ok': True})
                        elif cmd == 'install':
                            if self.mode == 'chunk-error' and header['seq'] == 0:
                                send_frame(conn, {'ok': False,
                                                  'error': 'disk full'})
                                continue
                            expect = hashlib.sha256(payload).hexdigest()
                            if expect != header.get('sha256'):
                                send_frame(conn, {'ok': False,
                                                  'error': 'chunk checksum mismatch'})
                                continue
                            self.install_name = header.get('name')
                            self.received += payload
                            if header['seq'] < header['chunks'] - 1:
                                send_frame(conn, {'ok': True,
                                                  'seq': header['seq']})
                            else:
                                send_frame(conn, {'ok': True})
                        elif cmd == 'clip-set':
                            if self.mode == 'clip-error':
                                send_frame(conn, {'ok': False,
                                                  'error': 'pasteboard locked'})
                            else:
                                self.clipboard = header.get('text', '')
                                send_frame(conn, {'ok': True})
                        elif cmd == 'clip-get':
                            if self.mode == 'clip-error':
                                send_frame(conn, {'ok': False,
                                                  'error': 'pasteboard locked'})
                            else:
                                send_frame(conn, {'ok': True,
                                                  'text': self.clipboard})
                        elif cmd == 'file-put':
                            if self.mode == 'chunk-error' and header['seq'] == 0:
                                send_frame(conn, {'ok': False,
                                                  'error': 'disk full'})
                                continue
                            expect = hashlib.sha256(payload).hexdigest()
                            if expect != header.get('sha256'):
                                send_frame(conn, {'ok': False,
                                                  'error': 'chunk checksum mismatch'})
                                continue
                            self.fileput_path = header.get('path')
                            self.fileput_name = header.get('path')
                            self.fileput_received += payload
                            if header['seq'] < header['chunks'] - 1:
                                send_frame(conn, {'ok': True,
                                                  'seq': header['seq']})
                            else:
                                whole = hashlib.sha256(
                                    self.fileput_received).hexdigest()
                                if self.mode == 'bad-final-sha':
                                    whole = '0' * 64
                                send_frame(conn, {'ok': True,
                                                  'sha256': whole})
                        else:
                            send_frame(conn, {'ok': False,
                                              'error': f'unknown cmd {cmd}'})
                except (OSError, ValueError):
                    pass
        srv.close()


class JsonLineBridge(threading.Thread):
    """An old-style server: answers with a bare JSON line, no framing."""

    def __init__(self):
        super().__init__(daemon=True)
        self.stop = False
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.bind(('127.0.0.1', 0))
        self.port = self._srv.getsockname()[1]
        self.endpoint = f'tcp:127.0.0.1:{self.port}'

    def run(self):
        srv = self._srv
        srv.listen(5)
        srv.settimeout(0.5)
        while not self.stop:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            with conn:
                conn.sendall(b'{"ok": true, "version": "1"}\n')
        srv.close()


def run_ctl(tmp, *args, bridge=None):
    cmd = [sys.executable, SWEETCTL, '--outdir', tmp]
    if bridge:
        cmd += ['--bridge', bridge]
    cmd += list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)


def main():
    tmp = tempfile.mkdtemp(prefix='sweetctl-test-')
    try:
        fake = FakeBridge()
        fake.start()

        # Acceptance 4 (issue #6): no unix-socket reference left in the
        # product path — grep-able, enforced by the suite itself.
        with open(SWEETCTL, encoding='utf-8') as f:
            ctl_src = f.read()
        check('no AF_UNIX in sweetctl.py', 'AF_UNIX' not in ctl_src)
        check('sweetctl.py takes a tcp endpoint',
              'tcp:host:port' in ctl_src and 'bridge.txt' in ctl_src)

        # Verdict lines print on a cp1252 console too: the clip-set
        # unicode check prints repr('مرحبا 🌍') as its evidence, and
        # the raw print aborted the whole run at that check on Windows
        # (issue #9). Pins the escape, and fails on the old check()
        # which has no _ascii helper at all.
        check('verdict lines escape non-ASCII (cp1252 console)',
              _ascii('مرحبا 🌍').isascii()
              and '\\u0645' in _ascii('مرحبا')
              and '\\U0001f30d' in _ascii('🌍'),
              _ascii("clip 'مرحبا 🌍'"))

        r = run_ctl(tmp, 'ping', bridge=fake.endpoint)
        check('ping exit 0 + version', r.returncode == 0 and 'version 1' in r.stdout, r.stdout.strip())

        fake.commands.clear()
        r = run_ctl(tmp, 'launch', 'com.apple.Preferences',
                    bridge=fake.endpoint)
        check('launch exit 0', r.returncode == 0 and 'launched com.apple.Preferences' in r.stdout, r.stdout.strip())
        check('launch pinged first', fake.commands[:2] == ['ping', 'launch'], str(fake.commands))

        small = os.path.join(tmp, 'hello.txt')
        with open(small, 'wb') as f:
            f.write(b'hello sweet\n')
        fake.commands.clear()
        fake.received = b''
        r = run_ctl(tmp, 'install', small, bridge=fake.endpoint)
        check('install small file exit 0', r.returncode == 0, r.stdout.strip() + r.stderr.strip())
        check('install small file bytes reassembled', fake.received == b'hello sweet\n')
        check('install small file name', fake.install_name == 'hello.txt', str(fake.install_name))
        check('install pinged first', fake.commands[0] == 'ping', str(fake.commands))

        big = os.path.join(tmp, 'big.bin')
        big_data = os.urandom(150 * 1024)
        with open(big, 'wb') as f:
            f.write(big_data)
        fake.commands.clear()
        fake.received = b''
        r = run_ctl(tmp, 'install', big, bridge=fake.endpoint)
        check('install 150 KiB file exit 0', r.returncode == 0, r.stdout.strip() + r.stderr.strip())
        check('install 150 KiB bytes reassembled', fake.received == big_data)
        n_install_frames = [c for c in fake.commands if c == 'install']
        check('install 150 KiB sent 3 chunk frames', len(n_install_frames) == 3,
              f'got {len(n_install_frames)}')

        appdir = os.path.join(tmp, 'Foo.app')
        os.makedirs(os.path.join(appdir, 'Sub'))
        with open(os.path.join(appdir, 'Info.plist'), 'w') as f:
            f.write('<plist/>')
        with open(os.path.join(appdir, 'Sub', 'Foo'), 'w') as f:
            f.write('binary')
        fake.commands.clear()
        fake.received = b''
        r = run_ctl(tmp, 'install', appdir, bridge=fake.endpoint)
        check('install directory exit 0', r.returncode == 0, r.stdout.strip() + r.stderr.strip())
        check('install directory name is zip', fake.install_name == 'Foo.app.zip',
              str(fake.install_name))
        zpath = os.path.join(tmp, 'received.zip')
        with open(zpath, 'wb') as f:
            f.write(fake.received)
        with zipfile.ZipFile(zpath) as zf:
            names = sorted(zf.namelist())
        check('install directory zip contents', names == ['Info.plist', 'Sub/Foo'], str(names))
        fake.stop = True
        fake.join(timeout=2)

        # A free port with nothing listening on it: connection refused.
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(('127.0.0.1', 0))
        dead_port = probe.getsockname()[1]
        probe.close()
        r = run_ctl(tmp, 'ping', bridge=f'tcp:127.0.0.1:{dead_port}')
        check('no listener exit 2', r.returncode == 2, f'exit={r.returncode}')

        # No bridge.txt either: plain `ping` with no --bridge exits 2
        # with the rung-2 note instead of inventing a socket path.
        r = run_ctl(tmp, 'ping')
        check('no endpoint exit 2', r.returncode == 2
              and 'bridge.txt' in r.stderr, f'exit={r.returncode}')

        # A unix value is refused, not silently reinterpreted.
        r = run_ctl(tmp, 'ping', bridge='unix:/tmp/bridge.sock')
        check('unix --bridge refused, exit 2', r.returncode == 2
              and 'tcp:host:port' in r.stderr, f'exit={r.returncode}')

        old = JsonLineBridge()
        old.start()
        r = run_ctl(tmp, 'ping', bridge=old.endpoint)
        check('JSON-line server rejected, exit 2', r.returncode == 2, f'exit={r.returncode}')
        old.stop = True
        old.join(timeout=2)

        err = FakeBridge(mode='launch-error')
        err.start()
        r = run_ctl(tmp, 'launch', 'com.example.Nope', bridge=err.endpoint)
        check('helper launch error exit 1', r.returncode == 1 and 'no such app' in r.stderr,
              f'exit={r.returncode} err={r.stderr.strip()}')
        err.stop = True
        err.join(timeout=2)

        cerr = FakeBridge(mode='chunk-error')
        cerr.start()
        r = run_ctl(tmp, 'install', small, bridge=cerr.endpoint)
        check('helper chunk error exit 1', r.returncode == 1 and 'disk full' in r.stderr,
              f'exit={r.returncode} err={r.stderr.strip()}')
        cerr.stop = True
        cerr.join(timeout=2)

        # --- file-put (W5 drag-and-drop host side) ---
        fake2 = FakeBridge()
        fake2.start()
        fpsock = fake2.endpoint
        fake2.commands.clear()
        fake2.fileput_received = b''
        r = run_ctl(tmp, 'file-put', small, bridge=fpsock)
        check('file-put small file exit 0', r.returncode == 0,
              r.stdout.strip() + r.stderr.strip())
        check('file-put small file bytes reassembled',
              fake2.fileput_received == b'hello sweet\n')
        check('file-put small file name is basename',
              fake2.fileput_name == 'hello.txt', str(fake2.fileput_name))
        check('file-put pinged first', fake2.commands[0] == 'ping',
              str(fake2.commands))
        check('file-put small file destination is Downloads',
              '/var/mobile/Media/Downloads/hello.txt' in r.stdout, r.stdout.strip())
        check('file-put small file sha256 quoted',
              hashlib.sha256(b'hello sweet\n').hexdigest()[:12] in r.stdout,
              r.stdout.strip())

        fake2.commands.clear()
        fake2.fileput_received = b''
        r = run_ctl(tmp, 'file-put', big, bridge=fpsock)
        check('file-put 150 KiB exit 0', r.returncode == 0,
              r.stdout.strip() + r.stderr.strip())
        check('file-put 150 KiB bytes reassembled',
              fake2.fileput_received == big_data)
        n_fp_frames = [c for c in fake2.commands if c == 'file-put']
        check('file-put 150 KiB sent 3 chunk frames',
              len(n_fp_frames) == 3, f'got {len(n_fp_frames)}')
        check('file-put progress lines on stderr',
              'chunk 1/3' in r.stderr and 'chunk 2/3' in r.stderr,
              r.stderr.strip().splitlines()[-1] if r.stderr else '')

        photo = os.path.join(tmp, 'photo.jpg')
        photo_data = os.urandom(5000)
        with open(photo, 'wb') as f:
            f.write(photo_data)
        fake2.commands.clear()
        fake2.fileput_received = b''
        r = run_ctl(tmp, 'file-put', photo, bridge=fpsock)
        check('file-put photo exit 0', r.returncode == 0,
              r.stdout.strip() + r.stderr.strip())
        check('file-put photo bytes reassembled',
              fake2.fileput_received == photo_data)
        check('file-put photo destination is Media, not Downloads',
              '/var/mobile/Media/photo.jpg' in r.stdout
              and 'Downloads' not in r.stdout, r.stdout.strip())

        fake2.commands.clear()
        fake2.fileput_received = b''
        r = run_ctl(tmp, 'file-put', small, '--name', 'renamed.txt',
                    bridge=fpsock)
        check('file-put --name exit 0', r.returncode == 0,
              r.stdout.strip() + r.stderr.strip())
        check('file-put --name travels, not the basename',
              fake2.fileput_name == 'renamed.txt'
              and fake2.fileput_received == b'hello sweet\n',
              str(fake2.fileput_name))

        r = run_ctl(tmp, 'file-put', os.path.join(tmp, 'nope.txt'),
                    bridge=fpsock)
        check('file-put missing file exit 1', r.returncode == 1,
              f'exit={r.returncode}')
        r = run_ctl(tmp, 'file-put', tmp, bridge=fpsock)
        check('file-put directory exit 1', r.returncode == 1,
              f'exit={r.returncode} err={r.stderr.strip()}')
        r = run_ctl(tmp, 'file-put', small, '--name', '../evil.txt',
                    bridge=fpsock)
        check('file-put traversal --name exit 1', r.returncode == 1,
              f'exit={r.returncode} err={r.stderr.strip()}')
        r = run_ctl(tmp, 'file-put', small, '--name', 'sub/evil.txt',
                    bridge=fpsock)
        check('file-put slash --name exit 1', r.returncode == 1,
              f'exit={r.returncode}')

        ferr = FakeBridge(mode='chunk-error')
        ferr.start()
        r = run_ctl(tmp, 'file-put', small, bridge=ferr.endpoint)
        check('file-put helper chunk error exit 1',
              r.returncode == 1 and 'disk full' in r.stderr,
              f'exit={r.returncode} err={r.stderr.strip()}')
        ferr.stop = True
        ferr.join(timeout=2)

        bsha = FakeBridge(mode='bad-final-sha')
        bsha.start()
        r = run_ctl(tmp, 'file-put', small, bridge=bsha.endpoint)
        check('file-put wrong whole-file sha256 exit 1',
              r.returncode == 1 and 'sha256' in r.stderr,
              f'exit={r.returncode} err={r.stderr.strip()}')
        bsha.stop = True
        bsha.join(timeout=2)

        # --- clip-set / clip-get (W5 clipboard host side) ---
        fake2.commands.clear()
        r = run_ctl(tmp, 'clip-set', 'hello from host', bridge=fpsock)
        check('clip-set exit 0', r.returncode == 0 and 'clipboard set on guest' in r.stdout,
              r.stdout.strip() + r.stderr.strip())
        check('clip-set text reached the bridge',
              fake2.clipboard == 'hello from host', repr(fake2.clipboard))
        check('clip-set pinged first', fake2.commands[:2] == ['ping', 'clip-set'],
              str(fake2.commands))

        fake2.commands.clear()
        r = run_ctl(tmp, 'clip-set', 'مرحبا 🌍', bridge=fpsock)
        check('clip-set unicode exit 0', r.returncode == 0,
              r.stdout.strip() + r.stderr.strip())
        check('clip-set unicode round-trips',
              fake2.clipboard == 'مرحبا 🌍', repr(fake2.clipboard))

        r = run_ctl(tmp, 'clip-set', '', bridge=fpsock)
        check('clip-set empty text exit 0', r.returncode == 0,
              r.stdout.strip() + r.stderr.strip())
        check('clip-set empty text clears the pasteboard',
              fake2.clipboard == '', repr(fake2.clipboard))

        r = run_ctl(tmp, 'clip-set', 'paste me', bridge=fpsock)
        check('clip-set for clip-get exit 0', r.returncode == 0)
        fake2.commands.clear()
        r = run_ctl(tmp, 'clip-get', bridge=fpsock)
        check('clip-get exit 0 + prints text',
              r.returncode == 0 and r.stdout.strip() == 'paste me',
              f'exit={r.returncode} out={r.stdout.strip()!r}')
        check('clip-get pinged first', fake2.commands[:2] == ['ping', 'clip-get'],
              str(fake2.commands))

        out_txt = os.path.join(tmp, 'clipboard.txt')
        r = run_ctl(tmp, 'clip-get', '--out', out_txt, bridge=fpsock)
        check('clip-get --out exit 0', r.returncode == 0,
              r.stdout.strip() + r.stderr.strip())
        with open(out_txt, encoding='utf-8') as f:
            got = f.read()
        check('clip-get --out writes the text', got == 'paste me', repr(got))

        fresh = FakeBridge()
        fresh.start()
        r = run_ctl(tmp, 'clip-get', bridge=fresh.endpoint)
        check('clip-get empty pasteboard exit 0 + prints nothing',
              r.returncode == 0 and r.stdout.strip() == '',
              f'exit={r.returncode} out={r.stdout.strip()!r}')
        fresh.stop = True
        fresh.join(timeout=2)

        clerr = FakeBridge(mode='clip-error')
        clerr.start()
        r = run_ctl(tmp, 'clip-set', 'nope', bridge=clerr.endpoint)
        check('helper clip-set error exit 1',
              r.returncode == 1 and 'pasteboard locked' in r.stderr,
              f'exit={r.returncode} err={r.stderr.strip()}')
        r = run_ctl(tmp, 'clip-get', bridge=clerr.endpoint)
        check('helper clip-get error exit 1',
              r.returncode == 1 and 'pasteboard locked' in r.stderr,
              f'exit={r.returncode} err={r.stderr.strip()}')
        clerr.stop = True
        clerr.join(timeout=2)

        r = run_ctl(tmp, 'clip-set', 'nope', bridge=f'tcp:127.0.0.1:{dead_port}')
        check('clip-set no listener exit 2', r.returncode == 2,
              f'exit={r.returncode}')
        r = run_ctl(tmp, 'clip-get', bridge=f'tcp:127.0.0.1:{dead_port}')
        check('clip-get no listener exit 2', r.returncode == 2,
              f'exit={r.returncode}')

        fake2.stop = True
        fake2.join(timeout=2)

        # --- file-put against the REAL sweetbridge.c host-test build ---
        # Pins the skip decision: a Windows gcc is not enough, the
        # build needs POSIX headers, so win32 skips even with gcc
        # present; Linux with gcc builds, Linux without gcc skips.
        check('real-helper build skipped where it cannot compile',
              _host_test_buildable('win32', '/fake/gcc') is False
              and _host_test_buildable('linux', '/fake/gcc') is True
              and _host_test_buildable('linux', None) is False)
        sb_c = os.path.join(HERE, 'sweetbridge.c')
        sb_bin = os.path.join(tmp, 'sweetbridge-test')
        gcc = shutil.which('gcc')
        if not _host_test_buildable(sys.platform, gcc):
            if sys.platform == 'win32':
                print('SKIP real-helper file-put: host-test build needs '
                      'POSIX headers (sys/socket.h), not on Windows')
            else:
                print('SKIP real-helper file-put: no gcc on this host')
        else:
            build = subprocess.run(
                [gcc, '-DSWEETBRIDGE_HOST_TEST', '-Wall', '-Wextra', '-O2',
                 '-o', sb_bin, sb_c, '-lz'],
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
            check('sweetbridge.c host-test build compiles',
                  build.returncode == 0, build.stderr.strip()[-300:])
            if build.returncode == 0:
                root = os.path.join(tmp, 'sb-root')
                os.makedirs(root, exist_ok=True)
                # The host-test helper listens on TCP loopback now
                # (issue #6), same as the fake servers above.
                probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                probe.bind(('127.0.0.1', 0))
                sb_port = probe.getsockname()[1]
                probe.close()
                sb_endpoint = f'tcp:127.0.0.1:{sb_port}'
                env = dict(os.environ, SWEETBRIDGE_TEST_ROOT=root)
                srv = subprocess.Popen(
                    [sb_bin, sb_endpoint], env=env,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    for _ in range(50):
                        try:
                            with socket.create_connection(
                                    ('127.0.0.1', sb_port), timeout=0.2):
                                break
                        except OSError:
                            time.sleep(0.1)
                    r = run_ctl(tmp, 'file-put', small, bridge=sb_endpoint)
                    check('real helper file-put .txt exit 0',
                          r.returncode == 0, r.stdout.strip() + r.stderr.strip())
                    landed = os.path.join(
                        root, 'var', 'mobile', 'Media', 'Downloads',
                        'hello.txt')
                    check('real helper .txt lands in Media/Downloads',
                          os.path.exists(landed), landed)
                    if os.path.exists(landed):
                        with open(landed, 'rb') as f:
                            got = f.read()
                        check('real helper .txt byte-identical',
                              got == b'hello sweet\n')
                    r = run_ctl(tmp, 'file-put', photo, bridge=sb_endpoint)
                    check('real helper file-put .jpg exit 0',
                          r.returncode == 0, r.stdout.strip() + r.stderr.strip())
                    landed_jpg = os.path.join(
                        root, 'var', 'mobile', 'Media', 'photo.jpg')
                    check('real helper .jpg lands in Media (Photos)',
                          os.path.exists(landed_jpg), landed_jpg)
                    if os.path.exists(landed_jpg):
                        with open(landed_jpg, 'rb') as f:
                            got = f.read()
                        check('real helper .jpg byte-identical',
                              got == photo_data)
                finally:
                    srv.terminate()
                    srv.wait(timeout=5)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAILURES:
        print(f'{len(FAILURES)} FAILURES: {FAILURES}')
        return 1
    print('all bridge tests passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
