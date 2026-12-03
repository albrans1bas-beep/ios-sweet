#!/usr/bin/env python3
"""Test sweetctl.py: the CLI dispatch + endpoint + helpers half.

The bridge wire itself (framing, ping/launch/install/clip/file-put
against a fake framed bridge and the real sweetbridge.c host-test
build) is pinned by tools/test_sweetctl_bridge.py. This suite pins
everything around it, so a refactor of the entry point cannot silently
send a command to the wrong tool or the wrong guest:

  1. parse_bridge_endpoint: tcp:host:port only (issue #6), every
     malformed spelling refused
  2. resolve_bridge_endpoint: --bridge wins, else OUTDIR/bridge.txt,
     missing or empty means no bridge
  3. guest_dest_dir: photos/video to /var/mobile/Media, the rest to
     /var/mobile/Media/Downloads
  4. sha256_file / zip_dir: the helpers install and file-put trust
  5. split_frame / send_frame / recv_frame: a binary payload full of
     braces, quotes and backslashes never breaks the header split
  6. bridge_call: no listener, a bad endpoint and a garbage frame all
     answer None instead of raising
  7. run_tool: a missing sibling tool exits 1 with one line
  8. dispatch: every passthrough command (status/pause/resume/
     shutdown, snapshot-*, shot, tap/swipe/long-press/back, type/key,
     logs, reset, settings) reaches the right sibling tool with the
     right argv, --mon is forwarded, and a failing sibling's exit
     code is propagated
  9. bridge commands with no bridge: ping / launch / clip-set /
     file-put exit 2; install still stages the payload under
     OUTDIR/stage first, so it is ready when the bridge lands

Everything runs against fake siblings and a TCP loopback bridge (issue
#6) in a temp dir — no guest, no QEMU, no Unix socket — so the suite
runs on Windows too.
Run: python3 test_sweetctl.py
"""
import hashlib, json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, types, zipfile
import sweetctl

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
SWEETCTL = os.path.join(HERE, 'sweetctl.py')

FAILURES = []


def check(name, cond, extra=''):
    print(('PASS' if cond else 'FAIL'), name, extra)
    if not cond:
        FAILURES.append(name)


FAKE_SIBLING = '''\
import json, os, sys
log = os.environ["SWEET_FAKE_LOG"]
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
sys.exit(int(os.environ.get("SWEET_FAKE_EXIT", "0")))
'''

SIBLINGS = ('sweet-runner.py', 'sweet-shot.py', 'sweet-input.py',
            'sweet-keys.py', 'sweet-log-bundle.py', 'sweet-reset.py',
            'sweet-settings.py')


def make_tools_dir(tmp):
    """A tools/ dir with a copy of sweetctl.py and fake siblings that
    record their argv and exit with $SWEET_FAKE_EXIT."""
    d = os.path.join(tmp, 'tools')
    os.mkdir(d)
    shutil.copy(SWEETCTL, os.path.join(d, 'sweetctl.py'))
    for name in SIBLINGS:
        with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
            f.write(FAKE_SIBLING)
    return os.path.join(d, 'sweetctl.py')


def run_ctl(ctl, tmp, *args, mon=None, bridge=None, env_extra=None):
    cmd = [sys.executable, ctl, '--outdir', tmp]
    if mon:
        cmd += ['--mon', mon]
    if bridge:
        cmd += ['--bridge', bridge]
    cmd += list(args)
    env = dict(os.environ)
    env['SWEET_FAKE_LOG'] = os.path.join(tmp, 'fake.log')
    env['SWEET_FAKE_EXIT'] = '0'
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=30, env=env)


def fake_argv(tmp):
    """Argv lists the fake siblings saw, in order."""
    log = os.path.join(tmp, 'fake.log')
    if not os.path.exists(log):
        return []
    with open(log, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def clear_fake_log(tmp):
    log = os.path.join(tmp, 'fake.log')
    if os.path.exists(log):
        os.remove(log)


class GarbageBridge(threading.Thread):
    """Listens on TCP loopback and answers with a frame whose body is
    not JSON — bridge_call must answer None, not raise."""

    def __init__(self):
        super().__init__(daemon=True)
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.bind(('127.0.0.1', 0))
        self.port = self._srv.getsockname()[1]
        self.endpoint = f'tcp:127.0.0.1:{self.port}'

    def run(self):
        self._srv.listen(1)
        self._srv.settimeout(5.0)
        try:
            conn, _ = self._srv.accept()
        except socket.timeout:
            return
        with conn:
            conn.settimeout(5.0)
            try:
                conn.recv(4096)
                conn.sendall(struct.pack('>I', 5) + b'xxxxx')
            except OSError:
                pass
        self._srv.close()


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main():
    tmp = tempfile.mkdtemp(prefix='sweetctl-cli-test-')
    try:
        # 1: endpoint parsing — TCP loopback only (issue #6).
        check('parse tcp:127.0.0.1:1234',
              sweetctl.parse_bridge_endpoint('tcp:127.0.0.1:1234')
              == ('127.0.0.1', 1234))
        check('parse tcp:localhost:1',
              sweetctl.parse_bridge_endpoint('tcp:localhost:1')
              == ('localhost', 1))
        for bad in ('unix:/tmp/bridge.sock', 'tcp:127.0.0.1',
                    'tcp::1234', 'tcp:127.0.0.1:0',
                    'tcp:127.0.0.1:65536', 'tcp:127.0.0.1:abc',
                    '', 'tcp:', None, 1234):
            try:
                sweetctl.parse_bridge_endpoint(bad)
                check(f'reject endpoint {bad!r}', False)
            except ValueError:
                check(f'reject endpoint {bad!r}', True)
            except Exception as e:  # noqa: BLE001 — must be ValueError
                check(f'reject endpoint {bad!r}', False, type(e).__name__)

        # 2: endpoint resolution — --bridge wins, else bridge.txt.
        a = types.SimpleNamespace(bridge='tcp:127.0.0.1:9999',
                                  outdir=tmp)
        check('resolve prefers --bridge',
              sweetctl.resolve_bridge_endpoint(a) == 'tcp:127.0.0.1:9999')
        with open(os.path.join(tmp, 'bridge.txt'), 'w',
                  encoding='utf-8') as f:
            f.write('tcp:127.0.0.1:1111\nsecond line ignored\n')
        a = types.SimpleNamespace(bridge=None, outdir=tmp)
        check('resolve reads bridge.txt first line',
              sweetctl.resolve_bridge_endpoint(a) == 'tcp:127.0.0.1:1111')
        empty = os.path.join(tmp, 'empty')
        os.mkdir(empty)
        with open(os.path.join(empty, 'bridge.txt'), 'w',
                  encoding='utf-8') as f:
            f.write('')
        a = types.SimpleNamespace(bridge=None, outdir=empty)
        check('resolve empty bridge.txt is None',
              sweetctl.resolve_bridge_endpoint(a) is None)
        missing = os.path.join(tmp, 'no-such-dir')
        a = types.SimpleNamespace(bridge=None, outdir=missing)
        check('resolve missing bridge.txt is None',
              sweetctl.resolve_bridge_endpoint(a) is None)

        # 3: guest destination mirrors sweetbridge.c.
        for name in ('photo.jpg', 'PIC.JPEG', 'shot.png', 'live.heic',
                     'live.heics', 'clip.mp4', 'clip.MOV'):
            check(f'dest {name} -> Media',
                  sweetctl.guest_dest_dir(name) == '/var/mobile/Media',
                  name)
        for name in ('notes.txt', 'app.zip', 'app.ipa', 'README', 'a.pdf'):
            check(f'dest {name} -> Downloads',
                  sweetctl.guest_dest_dir(name)
                  == '/var/mobile/Media/Downloads', name)

        # 4: sha256_file agrees with hashlib on a known vector.
        vec = os.path.join(tmp, 'vec.bin')
        with open(vec, 'wb') as f:
            f.write(b'abc')
        check('sha256_file of b"abc"',
              sweetctl.sha256_file(vec)
              == 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')

        # 5: zip_dir keeps relative paths, sorted, nested.
        src = os.path.join(tmp, 'srcdir')
        os.makedirs(os.path.join(src, 'sub'))
        with open(os.path.join(src, 'b.txt'), 'w') as f:
            f.write('b')
        with open(os.path.join(src, 'sub', 'a.txt'), 'w') as f:
            f.write('a')
        zpath = os.path.join(tmp, 'out.zip')
        sweetctl.zip_dir(src, zpath)
        names = zipfile.ZipFile(zpath).namelist()
        check('zip_dir relative sorted names',
              names == ['b.txt', 'sub/a.txt'], str(names))
        check('zip_dir contents intact',
              zipfile.ZipFile(zpath).read('sub/a.txt') == b'a')

        # 6: frame split — binary payload full of braces/quotes.
        payload = b'\x00}{"\\\\' + b'{"ok": true}' + b'}'
        body = b'{"cmd": "ping"}' + payload
        split = sweetctl.split_frame(body)
        check('split_frame keeps brace-laden payload',
              split is not None and split[0] == {'cmd': 'ping'}
              and split[1] == payload)
        body = b'{"a": "}{"}' + b'PAYLOAD'
        split = sweetctl.split_frame(body)
        check('split_frame respects braces inside strings',
              split is not None and split[0] == {'a': '}{'}
              and split[1] == b'PAYLOAD')
        for bad_body in (b'', b'not json', b'{"a": 1', b'[1, 2]'):
            check(f'split_frame rejects {bad_body[:12]!r}',
                  sweetctl.split_frame(bad_body) is None)

        # 7: send/recv round-trip over TCP loopback.
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(('127.0.0.1', 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        cli = socket.create_connection(('127.0.0.1', port), timeout=5)
        conn, _ = srv.accept()
        try:
            sweetctl.send_frame(cli, {'cmd': 'echo'}, payload)
            got = sweetctl.recv_frame(conn)
            check('frame round-trip header + payload',
                  got is not None and got[0] == {'cmd': 'echo'}
                  and got[1] == payload)
            conn.sendall(struct.pack('>I', 0))
            check('recv_frame rejects zero length',
                  sweetctl.recv_frame(cli) is None)
        finally:
            cli.close()
            conn.close()
            srv.close()

        # 8: bridge_call answers None, never raises, on a dead bridge.
        check('bridge_call no listener is None',
              sweetctl.bridge_call(f'tcp:127.0.0.1:{free_port()}',
                                   {'cmd': 'ping'}) is None)
        check('bridge_call bad endpoint is None',
              sweetctl.bridge_call('unix:/tmp/x', {'cmd': 'ping'}) is None)
        garbage = GarbageBridge()
        garbage.start()
        check('bridge_call garbage frame is None',
              sweetctl.bridge_call(garbage.endpoint,
                                   {'cmd': 'ping'}) is None)
        garbage.join(timeout=10)

        # 9: a missing sibling tool fails with one line, exit 1.
        check('run_tool missing sibling is 1',
              sweetctl.run_tool('no-such-tool.py', []) == 1)

        # 10: dispatch — every passthrough command reaches the right
        # sibling with the right argv.
        ctl = make_tools_dir(tmp)
        outdir = ['--outdir', tmp]
        cases = [
            (['status'], 'sweet-runner.py', outdir + ['status']),
            (['pause'], 'sweet-runner.py', outdir + ['pause']),
            (['resume'], 'sweet-runner.py', outdir + ['resume']),
            (['shutdown'], 'sweet-runner.py', outdir + ['shutdown']),
            (['snapshot-list'], 'sweet-runner.py',
             outdir + ['snapshot-list']),
            (['snapshot-save', 'before'], 'sweet-runner.py',
             outdir + ['snapshot-save', 'before']),
            (['snapshot-load', 'before'], 'sweet-runner.py',
             outdir + ['snapshot-load', 'before']),
            (['snapshot-delete', 'before'], 'sweet-runner.py',
             outdir + ['snapshot-delete', 'before']),
            (['shot'], 'sweet-shot.py', outdir),
            (['shot', '--out', 'fb.png'], 'sweet-shot.py',
             outdir + ['--out', 'fb.png']),
            (['shot', '--fail-on-blank'], 'sweet-shot.py',
             outdir + ['--fail-on-blank']),
            (['tap', '100', '200'], 'sweet-input.py',
             outdir + ['tap', '100', '200']),
            (['swipe', '0', '0', '10', '20'], 'sweet-input.py',
             outdir + ['swipe', '0', '0', '10', '20']),
            (['long-press', '5', '6'], 'sweet-input.py',
             outdir + ['long-press', '5', '6', '--hold', '0.8']),
            (['long-press', '5', '6', '--hold', '2'], 'sweet-input.py',
             outdir + ['long-press', '5', '6', '--hold', '2.0']),
            (['back'], 'sweet-input.py', outdir + ['back']),
            (['type', 'hello'], 'sweet-keys.py',
             outdir + ['--type', 'hello']),
            (['key', 'home', 'volume-up'], 'sweet-keys.py',
             outdir + ['home', 'volume-up']),
            (['logs', '--rundir', 'R', '--out', 'O.zip'],
             'sweet-log-bundle.py', ['--rundir', 'R', '--out', 'O.zip']),
            (['reset', '--rundir', 'R'], 'sweet-reset.py',
             ['--rundir', 'R']),
            (['reset', '--rundir', 'R', '--force'], 'sweet-reset.py',
             ['--rundir', 'R', '--force']),
            (['settings', 'get', 'ram'], 'sweet-settings.py',
             ['get', 'ram']),
        ]
        for argv, _sibling, want in cases:
            clear_fake_log(tmp)
            r = run_ctl(ctl, tmp, *argv)
            seen = fake_argv(tmp)
            check(f"dispatch {' '.join(argv)}",
                  r.returncode == 0 and seen == [want],
                  f'rc={r.returncode} seen={seen} want={[want]}')

        # --mon is forwarded to the sibling.
        clear_fake_log(tmp)
        r = run_ctl(ctl, tmp, 'status', mon='tcp:127.0.0.1:59999')
        seen = fake_argv(tmp)
        check('--mon forwarded to sibling',
              r.returncode == 0
              and seen == [['--mon', 'tcp:127.0.0.1:59999', '--outdir',
                            tmp, 'status']],
              str(seen))

        # A failing sibling's exit code is propagated.
        clear_fake_log(tmp)
        r = run_ctl(ctl, tmp, 'status', env_extra={'SWEET_FAKE_EXIT': '3'})
        check('sibling exit 3 propagates', r.returncode == 3,
              f'rc={r.returncode}')

        # --help exits 0.
        r = run_ctl(ctl, tmp, '--help')
        check('--help exits 0', r.returncode == 0, f'rc={r.returncode}')

        # 11: bridge commands with no bridge exit 2.
        nobridge = os.path.join(tmp, 'nobridge')
        os.mkdir(nobridge)
        ctl2 = make_tools_dir(nobridge)
        for argv in (['ping'], ['launch', 'com.apple.Preferences'],
                     ['clip-set', 'hi'], ['clip-get']):
            r = run_ctl(ctl2, nobridge, *argv)
            check(f"{' '.join(argv)} with no bridge exits 2",
                  r.returncode == 2, f'rc={r.returncode}')
        r = run_ctl(ctl2, nobridge, 'ping',
                    bridge=f'tcp:127.0.0.1:{free_port()}')
        check('ping with no listener exits 2', r.returncode == 2,
              f'rc={r.returncode}')
        small = os.path.join(nobridge, 'hello.txt')
        with open(small, 'wb') as f:
            f.write(b'hello sweet\n')
        r = run_ctl(ctl2, nobridge, 'file-put', small)
        check('file-put with no bridge exits 2', r.returncode == 2,
              f'rc={r.returncode}')

        # install still stages the payload under OUTDIR/stage first.
        r = run_ctl(ctl2, nobridge, 'install', small)
        staged = os.path.join(nobridge, 'stage', 'hello.txt')
        check('install with no bridge exits 2', r.returncode == 2,
              f'rc={r.returncode}')
        check('install staged the file anyway',
              os.path.isfile(staged)
              and open(staged, 'rb').read() == b'hello sweet\n')
        appdir = os.path.join(nobridge, 'Foo.app')
        os.makedirs(appdir)
        with open(os.path.join(appdir, 'Info.plist'), 'w') as f:
            f.write('plist')
        r = run_ctl(ctl2, nobridge, 'install', appdir)
        zipped = os.path.join(nobridge, 'stage', 'Foo.app.zip')
        check('install of a dir stages a zip, exits 2',
              r.returncode == 2 and os.path.isfile(zipped)
              and 'Info.plist' in zipfile.ZipFile(zipped).namelist(),
              f'rc={r.returncode}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAILURES:
        print(f'{len(FAILURES)} FAILURES: {FAILURES}')
        return 1
    print('all sweetctl CLI tests passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
