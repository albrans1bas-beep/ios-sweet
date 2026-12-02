#!/usr/bin/env python3
"""One command for a running SWEET guest: `sweetctl` (W8 toolchain bridge).

  sweetctl.py [--mon tcp:127.0.0.1:PORT] [--outdir DIR] [--bridge SOCK]
              status | pause | resume | shutdown
              snapshot-save NAME | snapshot-load NAME | snapshot-list
              snapshot-delete NAME
              shot [--out FILE] [--fail-on-blank]
              tap X Y | swipe X0 Y0 X1 Y1 | long-press X Y | back
              type TEXT | key NAME [NAME ...]
              logs --rundir DIR --out FILE
              reset [--rundir DIR] [--force]
              settings <sweet-settings.py args...>
              launch BUNDLE_ID
              install APP_PATH

Rung 1 of the W8 bridge: this is the host-side entry point. Everything
except `launch` / `install` is a thin passthrough to the tool that
already does the job (sweet-runner, sweet-shot, sweet-input,
sweet-keys, sweet-log-bundle, sweet-reset, sweet-settings), so there is
exactly one command to remember and one `--mon`/`--outdir` to pass.
The child exit code is propagated, so `sweetctl` is safe in CI gates.

`launch` / `install` speak the guest bridge: one JSON object per line
over the virtio-console socket (default OUTDIR/bridge.sock, override
with --bridge), e.g. {"cmd": "launch", "bundle_id": "com.apple.Preferences"}
and the guest helper answers {"ok": true} or {"ok": false, "error": ...}.
The guest-side helper does not exist yet (W8 rung 2), so until it does
both commands exit 2 with a plain message instead of pretending to
work. `install` still stages the file under OUTDIR/stage/ first, so the
payload is ready when the bridge lands.

Without --mon the QMP endpoint is read from OUTDIR/mon.txt (default
D:\\ios\\run\\out), the same convention every sibling tool uses.
`reset` is a dry run unless --force is given (sweet-reset.py's rule).

Exit codes: 0 ok; 1 usage error or a delegated tool failed (its code is
propagated when it is not 0); 2 guest bridge unavailable (launch/install).
"""
import argparse, json, os, shutil, socket, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUTDIR = r'D:\ios\run\out'


def run_tool(name, argv):
    """Run a sibling tool in tools/ and propagate its exit code."""
    path = os.path.join(HERE, name)
    if not os.path.exists(path):
        print(f'sweetctl: sibling tool missing: {name}', file=sys.stderr)
        return 1
    r = subprocess.run([sys.executable, path] + argv)
    return r.returncode


def bridge_call(sock_path, request, timeout=10.0):
    """One JSON-line request/response over the guest bridge socket.

    Returns the decoded response dict, or None when the bridge is not
    there (socket missing / connection refused / timeout).
    """
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(sock_path)
        try:
            s.sendall((json.dumps(request) + '\n').encode())
            buf = b''
            while b'\n' not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
            if not buf:
                return None
            return json.loads(buf.decode().splitlines()[0])
        finally:
            s.close()
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def bridge_or_die(a):
    """Resolve the bridge socket path, or exit 2 with the rung-2 note."""
    sock = a.bridge or os.path.join(a.outdir, 'bridge.sock')
    if not os.path.exists(sock):
        print(f'guest bridge not installed yet: no socket at {sock}',
              file=sys.stderr)
        print('W8 rung 2 (guest-side helper + virtio-console channel) is '
              'still open; launch/install cannot reach the guest until then.',
              file=sys.stderr)
        return None
    return sock


def main():
    ap = argparse.ArgumentParser(description='SWEET guest control (W8)')
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=DEFAULT_OUTDIR,
                    help='where mon.txt lives (default: %(default)s)')
    ap.add_argument('--bridge',
                    help='guest bridge socket (default: OUTDIR/bridge.sock)')
    sub = ap.add_subparsers(dest='cmd', required=True)

    for name in ('status', 'pause', 'resume', 'shutdown', 'snapshot-list'):
        sub.add_parser(name)
    for name in ('snapshot-save', 'snapshot-load', 'snapshot-delete'):
        p = sub.add_parser(name)
        p.add_argument('name')

    sh = sub.add_parser('shot')
    sh.add_argument('--out', help='PNG path (default: OUTDIR/fb-<timestamp>.png)')
    sh.add_argument('--fail-on-blank', action='store_true')

    tp = sub.add_parser('tap')
    tp.add_argument('x', type=int)
    tp.add_argument('y', type=int)
    sw = sub.add_parser('swipe')
    for n in ('x0', 'y0', 'x1', 'y1'):
        sw.add_argument(n, type=int)
    lp = sub.add_parser('long-press')
    lp.add_argument('x', type=int)
    lp.add_argument('y', type=int)
    lp.add_argument('--hold', type=float, default=0.8)
    sub.add_parser('back')

    ty = sub.add_parser('type')
    ty.add_argument('text')
    ky = sub.add_parser('key')
    ky.add_argument('keys', nargs='+')

    lg = sub.add_parser('logs')
    lg.add_argument('--rundir', required=True)
    lg.add_argument('--out', required=True)

    rs = sub.add_parser('reset')
    rs.add_argument('--rundir', required=True)
    rs.add_argument('--force', action='store_true',
                    help='actually delete; without it, dry-run only')

    st = sub.add_parser('settings')
    st.add_argument('args', nargs=argparse.REMAINDER,
                    help='passed straight to sweet-settings.py')

    ln = sub.add_parser('launch')
    ln.add_argument('bundle_id', help='e.g. com.apple.Preferences')
    ins = sub.add_parser('install')
    ins.add_argument('path', help='app bundle or file to stage for the guest')

    a = ap.parse_args()
    mon = ['--mon', a.mon] if a.mon else []
    outdir = ['--outdir', a.outdir]

    if a.cmd in ('status', 'pause', 'resume', 'shutdown', 'snapshot-list'):
        return run_tool('sweet-runner.py', mon + outdir + [a.cmd])
    if a.cmd in ('snapshot-save', 'snapshot-load', 'snapshot-delete'):
        return run_tool('sweet-runner.py', mon + outdir + [a.cmd, a.name])
    if a.cmd == 'shot':
        argv = mon + outdir + ['--fail-on-blank'] if a.fail_on_blank else mon + outdir
        if a.out:
            argv += ['--out', a.out]
        return run_tool('sweet-shot.py', argv)
    if a.cmd == 'tap':
        return run_tool('sweet-input.py', mon + outdir +
                        ['tap', str(a.x), str(a.y)])
    if a.cmd == 'swipe':
        return run_tool('sweet-input.py', mon + outdir +
                        ['swipe'] + [str(getattr(a, n)) for n in ('x0', 'y0', 'x1', 'y1')])
    if a.cmd == 'long-press':
        return run_tool('sweet-input.py', mon + outdir +
                        ['long-press', str(a.x), str(a.y), '--hold', str(a.hold)])
    if a.cmd == 'back':
        return run_tool('sweet-input.py', mon + outdir + ['back'])
    if a.cmd == 'type':
        return run_tool('sweet-keys.py', mon + outdir + ['--type', a.text])
    if a.cmd == 'key':
        return run_tool('sweet-keys.py', mon + outdir + a.keys)
    if a.cmd == 'logs':
        return run_tool('sweet-log-bundle.py',
                        ['--rundir', a.rundir, '--out', a.out])
    if a.cmd == 'reset':
        argv = ['--rundir', a.rundir]
        if a.force:
            argv.append('--force')
        return run_tool('sweet-reset.py', argv)
    if a.cmd == 'settings':
        return run_tool('sweet-settings.py', a.args)

    if a.cmd == 'launch':
        sock = bridge_or_die(a)
        if sock is None:
            return 2
        resp = bridge_call(sock, {'cmd': 'launch', 'bundle_id': a.bundle_id})
        if resp is None:
            print('guest bridge did not answer', file=sys.stderr)
            return 2
        if not resp.get('ok'):
            print(f"launch failed: {resp.get('error', 'unknown error')}",
                  file=sys.stderr)
            return 1
        print(f"launched {a.bundle_id}")
        return 0

    if a.cmd == 'install':
        if not os.path.exists(a.path):
            print(f'install: no such file: {a.path}', file=sys.stderr)
            return 1
        stage = os.path.join(a.outdir, 'stage')
        os.makedirs(stage, exist_ok=True)
        staged = os.path.join(stage, os.path.basename(a.path))
        if os.path.isdir(a.path):
            if os.path.exists(staged):
                shutil.rmtree(staged)
            shutil.copytree(a.path, staged)
        else:
            shutil.copy2(a.path, staged)
        print(f'staged for install: {staged}')
        sock = bridge_or_die(a)
        if sock is None:
            return 2
        resp = bridge_call(sock, {'cmd': 'install', 'path': staged})
        if resp is None:
            print('guest bridge did not answer', file=sys.stderr)
            return 2
        if not resp.get('ok'):
            print(f"install failed: {resp.get('error', 'unknown error')}",
                  file=sys.stderr)
            return 1
        print(f"installed {os.path.basename(a.path)}")
        return 0

    ap.error(f'unknown command {a.cmd!r}')  # unreachable (required=True)
    return 1


if __name__ == '__main__':
    sys.exit(main())
