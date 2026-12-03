#!/usr/bin/env python3
"""One command for a running SWEET guest: `sweetctl` (W8 toolchain bridge).

  sweetctl.py [--mon tcp:127.0.0.1:PORT] [--outdir DIR]
              [--bridge tcp:127.0.0.1:PORT]
              status | pause | resume | shutdown
              snapshot-save NAME | snapshot-load NAME | snapshot-list
              snapshot-delete NAME
              shot [--out FILE] [--fail-on-blank]
              tap X Y | swipe X0 Y0 X1 Y1 | long-press X Y | back
              type TEXT | key NAME [NAME ...]
              logs --rundir DIR --out FILE
              reset [--rundir DIR] [--force]
              settings <sweet-settings.py args...>
              ping
              launch BUNDLE_ID
              install APP_PATH
              clip-set TEXT | clip-get [--out FILE]
              file-put FILE [--name NAME]

Rung 1 of the W8 bridge: this is the host-side entry point. Everything
except `ping` / `launch` / `install` / `clip-set` / `clip-get` /
`file-put` is a thin passthrough to the tool that already does the job (sweet-runner,
sweet-shot, sweet-input, sweet-keys, sweet-log-bundle, sweet-reset,
sweet-settings), so there is exactly one command to remember and one
`--mon`/`--outdir` to pass. The child exit code is propagated, so
`sweetctl` is safe in CI gates.

`ping` / `launch` / `install` / `clip-set` / `clip-get` / `file-put`
speak the guest bridge over a TCP loopback endpoint — the launcher
(`qemu-sweet.py --bridge`) writes it to OUTDIR/bridge.txt next to
`mon.txt`, or pass it with `--bridge tcp:127.0.0.1:PORT`. One transport
everywhere (issue #6): TCP loopback only, no unix socket anywhere in
this path — Windows has no Unix-domain sockets, and a second transport is a second
thing that can go untested. The endpoint is the host end of the
virtio-console chardev QEMU listens on; the framing is the
length-prefixed framing decided in `docs/GUEST-BRIDGE.md` — the same
framing the W5 clipboard/file channel (`docs/CLIPBOARD-DRAGDROP.md`)
uses, so the future `sweetbridge` helper and the future
`sweet-share.py` share one wire:

  frame = 4-byte big-endian length N, then N bytes:
          UTF-8 JSON header, then the binary payload (if any).
  The header is a JSON object; the payload starts right after it
  (a byte scan finds the closing brace, so binary payload bytes can
  never break the split). The header of a
  payload command carries `size` (total payload bytes) so the helper
  can check the transfer is complete.
  Every command gets one framed acknowledgement,
  `{"ok": true, ...}` or `{"ok": false, "error": "..."}`.
  A payload command (`install`) is sent as one frame per 64 KiB chunk,
  each chunk header carrying `seq`, `chunks` and the chunk's `sha256`;
  the helper acks each chunk but the last with a progress ack
  `{"ok": true, "seq": i}`, and the final ack after the last chunk is
  the command's answer. Timeouts are per-operation idle timeouts:
  10 s for `ping` / `launch`, 120 s for `install`.

  `ping`    {"cmd": "ping"}            -> {"ok": true, "version": "1"}
  `launch`  {"cmd": "launch",
             "bundle_id": "..."}       -> {"ok": true} or error
  `install` {"cmd": "install",
             "name": "Foo.app[.zip]", "size": N,
             "seq": i, "chunks": K,
             "sha256": "<chunk hex>"}  -> {"ok": true} or error
  `clip-set` {"cmd": "clip-set", "text": "..."}   -> {"ok": true} or error
  `clip-get` {"cmd": "clip-get"}                  -> {"ok": true, "text": "..."} or error
  `file-put` {"cmd": "file-put", "path": "name", "size": N,
             "seq": i, "chunks": K,
             "sha256": "<chunk hex>"}  -> {"ok": true, "sha256": "<whole-file hex>"} or error

`file-put` is the W5 drag-and-drop host side (`docs/CLIPBOARD-DRAGDROP.md`):
one file, streamed in 64 KiB chunk frames like `install`, with a
per-chunk progress line on stderr so a stalled transfer is visible
instead of silent. The helper routes photos (jpg/jpeg/png/heic/heics/
mp4/mov) to `/var/mobile/Media` and everything else to
`/var/mobile/Media/Downloads`; `file-put` prints that destination so
the user knows where the file landed. The final ack carries the
helper's whole-file sha256, which is checked against the local file's
sha256 before reporting success — a mismatch exits 1 instead of
claiming a transfer that did not land intact. A directory is rejected
(directories go through `install`, which zips them first); the guest
name defaults to the file's basename and `--name` overrides it, but a
name with `/`, `\\` or `..` is rejected on the host before anything is
sent (the helper rejects it too).

Clipboard is the W5 half of the bridge: `clip-set` puts host text on
the guest's general pasteboard (`UIPasteboard`, via the helper), and
`clip-get` reads it back — so host ↔ guest text moves without typing.
The text travels in the frame header (no payload chunking), which
keeps one-line copies simple; very large text still fits inside the
64 MiB frame guard. `clip-get` prints the text, or writes it exactly
(no added newline) with `--out FILE`.

An `.app` directory is zipped (stdlib `zipfile`, same archive choice
as `sweet-log-bundle.py`) and streamed as `<Name>.app.zip`; a single
file is streamed as-is under its own basename. The helper (W8 rung 3,
`tools/sweetbridge.c`) unzips a `.zip` name and installs from it.

`launch` / `install` / `clip-set` / `clip-get` / `file-put` first send `ping`:
they exit 2 only while the bridge does not answer it. The guest-side
helper (`tools/sweetbridge.c`) is written and host-tested but unproven
in a booted guest, so until it runs there these commands exit 2 with a
plain message instead of pretending to work. `install` still stages
the file under OUTDIR/stage/ first, so the payload is ready when the
bridge lands.

Without --mon the QMP endpoint is read from OUTDIR/mon.txt (default
D:\\ios\\run\\out), the same convention every sibling tool uses; without
--bridge the bridge endpoint is read from OUTDIR/bridge.txt, written
by the launcher next to mon.txt.
`reset` is a dry run unless --force is given (sweet-reset.py's rule).

Exit codes: 0 ok; 1 usage error, a delegated tool failed (its code is
propagated when it is not 0), or the helper answered an error; 2 guest
bridge unavailable (no endpoint, or no answer to `ping`).
"""
import argparse, hashlib, json, math, os, shutil, socket, struct, subprocess, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUTDIR = r'D:\ios\run\out'

CHUNK_SIZE = 65536          # one frame per 64 KiB of payload (GUEST-BRIDGE)
MAX_FRAME = 64 * 1024 * 1024  # guard: a corrupt length prefix must not OOM us
BRIDGE_TIMEOUT = 10.0       # idle timeout for ping / launch (GUEST-BRIDGE)
UPLOAD_TIMEOUT = 120.0      # idle timeout for install / file-put (GUEST-BRIDGE)


def run_tool(name, argv):
    """Run a sibling tool in tools/ and propagate its exit code."""
    path = os.path.join(HERE, name)
    if not os.path.exists(path):
        print(f'sweetctl: sibling tool missing: {name}', file=sys.stderr)
        return 1
    r = subprocess.run([sys.executable, path] + argv)
    return r.returncode


def send_frame(conn, header, payload=b''):
    """Send one length-prefixed frame: header JSON + payload bytes."""
    body = json.dumps(header).encode() + payload
    conn.sendall(struct.pack('>I', len(body)) + body)


def _recv_exact(conn, n):
    """Read exactly n bytes, or None on EOF / error."""
    buf = b''
    try:
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                return None
            buf += chunk
    except OSError:
        return None
    return buf


def _json_object_end(body):
    """Byte offset just past the first complete JSON object in body.

    Scans bytes (not text) so a binary payload after the header can
    never break the split: UTF-8 continuation bytes never equal the
    ASCII braces, quote or backslash this tracks. Returns None when
    the object never closes.
    """
    depth = 0
    in_str = False
    esc = False
    for i, b in enumerate(body):
        if in_str:
            if esc:
                esc = False
            elif b == 0x5c:  # backslash
                esc = True
            elif b == 0x22:  # quote
                in_str = False
        else:
            if b == 0x22:
                in_str = True
            elif b == 0x7b:  # {
                depth += 1
            elif b == 0x7d:  # }
                depth -= 1
                if depth == 0:
                    return i + 1
    return None


def split_frame(body):
    """Split one frame body into (header dict, payload bytes).

    The header is the first complete JSON object in the body; the
    payload is everything after it. Returns None on a bad frame.
    """
    if not body or body[0:1] != b'{':
        return None
    end = _json_object_end(body)
    if end is None:
        return None
    try:
        header = json.loads(body[:end])
    except ValueError:
        return None
    if not isinstance(header, dict):
        return None
    return header, body[end:]


def recv_frame(conn):
    """Read one length-prefixed frame; (header, payload) or None."""
    raw = _recv_exact(conn, 4)
    if raw is None:
        return None
    (n,) = struct.unpack('>I', raw)
    if n == 0 or n > MAX_FRAME:
        return None
    body = _recv_exact(conn, n)
    if body is None:
        return None
    return split_frame(body)


def parse_bridge_endpoint(text):
    """Parse a bridge endpoint: 'tcp:host:port' only (issue #6).

    The bridge is TCP loopback only — one transport everywhere, the
    same choice as QMP. Anything else is a usage error, not a
    fallback: a second transport is a second thing that can go
    untested. Returns (host, port).
    """
    if not isinstance(text, str) or not text.startswith('tcp:'):
        raise ValueError(
            f'bridge endpoint must be tcp:host:port, got {text!r}')
    host, sep, port = text[4:].rpartition(':')
    if not sep or not host:
        raise ValueError(
            f'bridge endpoint must be tcp:host:port, got {text!r}')
    try:
        port = int(port)
    except ValueError:
        raise ValueError(
            f'bridge endpoint must be tcp:host:port, got {text!r}')
    if not 0 < port < 65536:
        raise ValueError(
            f'bridge endpoint must be tcp:host:port, got {text!r}')
    return host, port


def resolve_bridge_endpoint(a):
    """Bridge endpoint for this run: --bridge, else OUTDIR/bridge.txt.

    Returns the 'tcp:host:port' string, or None when neither exists.
    The launcher (qemu-sweet.py --bridge) writes bridge.txt next to
    mon.txt, so a plain `sweetctl --outdir DIR ping` finds the bridge
    with no flag — the same convention every sibling tool uses for
    the QMP endpoint.
    """
    if a.bridge:
        return a.bridge
    path = os.path.join(a.outdir, 'bridge.txt')
    try:
        with open(path, encoding='utf-8') as f:
            line = f.read().strip()
    except OSError:
        return None
    return line.splitlines()[0].strip() if line else None


def bridge_call(endpoint, request, timeout=BRIDGE_TIMEOUT):
    """One framed request/response over the guest bridge (TCP loopback).

    Returns the decoded response header dict, or None when the bridge
    is not there (no listener / connection refused / timeout /
    unparseable frame).
    """
    try:
        host, port = parse_bridge_endpoint(endpoint)
    except ValueError:
        return None
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        try:
            send_frame(s, request)
            frame = recv_frame(s)
            if frame is None:
                return None
            return frame[0]
        finally:
            s.close()
    except OSError:
        return None


def bridge_upload(endpoint, header_base, path, timeout=UPLOAD_TIMEOUT,
                  on_chunk=None):
    """Stream a file to the helper as chunked install/file frames.

    header_base carries the command, name and total size; each chunk
    frame adds seq / chunks / sha256 of that chunk. The helper acks
    every chunk but the last (progress ack); the ack after the last
    chunk is the command's answer. Returns that final ack dict, or
    None on a transport failure. on_chunk, when given, is called as
    on_chunk(seq, chunks) after each progress ack, so the caller can
    report the transfer (a stalled transfer is visible, not silent).
    """
    total = os.path.getsize(path)
    chunks = max(1, math.ceil(total / CHUNK_SIZE))
    try:
        host, port = parse_bridge_endpoint(endpoint)
    except ValueError:
        return None
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        try:
            with open(path, 'rb') as f:
                for i in range(chunks):
                    data = f.read(CHUNK_SIZE)
                    header = dict(header_base)
                    header.update({'seq': i, 'chunks': chunks,
                                   'sha256': hashlib.sha256(data).hexdigest()})
                    send_frame(s, header, data)
                    frame = recv_frame(s)
                    if frame is None:
                        return None
                    ack = frame[0]
                    if i < chunks - 1:
                        # Progress ack: must be ok and for this chunk.
                        if not ack.get('ok') or ack.get('seq') != i:
                            return ack
                        if on_chunk is not None:
                            on_chunk(i, chunks)
                    else:
                        return ack
        finally:
            s.close()
    except OSError:
        return None
    return None


def sha256_file(path):
    """Whole-file SHA-256 hex digest (checked against the helper's ack)."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            data = f.read(1 << 20)
            if not data:
                break
            h.update(data)
    return h.hexdigest()


# Photo/video extensions the helper routes to /var/mobile/Media itself;
# everything else lands in /var/mobile/Media/Downloads (sweetbridge.c).
PHOTO_EXTS = {'.jpg', '.jpeg', '.png', '.heic', '.heics', '.mp4', '.mov'}


def guest_dest_dir(name):
    """Where the helper will place `name` (mirrors sweetbridge.c)."""
    ext = os.path.splitext(name)[1].lower()
    if ext in PHOTO_EXTS:
        return '/var/mobile/Media'
    return '/var/mobile/Media/Downloads'


def bridge_or_die(a):
    """Resolve the bridge endpoint, or exit 2 with the rung-2 note."""
    endpoint = resolve_bridge_endpoint(a)
    if endpoint is None:
        print(f'guest bridge not installed yet: no endpoint in '
              f'{os.path.join(a.outdir, "bridge.txt")} '
              f'(pass --bridge tcp:127.0.0.1:PORT)',
              file=sys.stderr)
        print('W8 rung 2 (guest-side helper + virtio-console channel) is '
              'still open; launch/install cannot reach the guest until then.',
              file=sys.stderr)
        return None
    try:
        parse_bridge_endpoint(endpoint)
    except ValueError as e:
        print(f'bad bridge endpoint: {e}', file=sys.stderr)
        return None
    return endpoint


def bridge_ready(a):
    """Endpoint exists and answers ping; the endpoint, or None.

    `launch` / `install` exit 2 while the bridge does not answer
    `ping` (GUEST-BRIDGE checklist item 2); a missing endpoint is the
    same exit-2 case with the rung-2 note.
    """
    endpoint = bridge_or_die(a)
    if endpoint is None:
        return None
    resp = bridge_call(endpoint, {'cmd': 'ping'})
    if resp is None or not resp.get('ok'):
        print('guest bridge did not answer ping', file=sys.stderr)
        return None
    return endpoint


def zip_dir(src_dir, zip_path):
    """Zip a directory (files only, relative paths) for streaming."""
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(src_dir):
            for name in sorted(files):
                full = os.path.join(root, name)
                zf.write(full, os.path.relpath(full, src_dir))


def main():
    ap = argparse.ArgumentParser(description='SWEET guest control (W8)')
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=DEFAULT_OUTDIR,
                    help='where mon.txt lives (default: %(default)s)')
    ap.add_argument('--bridge',
                    help='guest bridge endpoint tcp:host:port '
                    '(default: OUTDIR/bridge.txt, written by the launcher)')
    sub = ap.add_subparsers(dest='cmd', required=True)

    for name in ('status', 'pause', 'resume', 'shutdown', 'snapshot-list',
                 'ping'):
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

    cs = sub.add_parser('clip-set')
    cs.add_argument('text', help='text to put on the guest pasteboard')
    cg = sub.add_parser('clip-get')
    cg.add_argument('--out', help='write the pasteboard text to FILE '
                    '(default: print it)')

    fp = sub.add_parser('file-put')
    fp.add_argument('path', help='host file to drop into the guest')
    fp.add_argument('--name', help='guest-side file name '
                    '(default: the file basename)')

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

    if a.cmd == 'ping':
        endpoint = bridge_or_die(a)
        if endpoint is None:
            return 2
        resp = bridge_call(endpoint, {'cmd': 'ping'})
        if resp is None:
            print('guest bridge did not answer ping', file=sys.stderr)
            return 2
        if not resp.get('ok'):
            print(f"ping failed: {resp.get('error', 'unknown error')}",
                  file=sys.stderr)
            return 1
        print(f"guest bridge ok (version {resp.get('version', '?')})")
        return 0

    if a.cmd == 'clip-set':
        endpoint = bridge_ready(a)
        if endpoint is None:
            return 2
        resp = bridge_call(endpoint, {'cmd': 'clip-set', 'text': a.text})
        if resp is None:
            print('guest bridge did not answer', file=sys.stderr)
            return 2
        if not resp.get('ok'):
            print(f"clip-set failed: {resp.get('error', 'unknown error')}",
                  file=sys.stderr)
            return 1
        print('clipboard set on guest')
        return 0

    if a.cmd == 'clip-get':
        endpoint = bridge_ready(a)
        if endpoint is None:
            return 2
        resp = bridge_call(endpoint, {'cmd': 'clip-get'})
        if resp is None:
            print('guest bridge did not answer', file=sys.stderr)
            return 2
        if not resp.get('ok'):
            print(f"clip-get failed: {resp.get('error', 'unknown error')}",
                  file=sys.stderr)
            return 1
        text = resp.get('text', '')
        if a.out:
            with open(a.out, 'w', encoding='utf-8') as f:
                f.write(text)
        else:
            print(text)
        return 0

    if a.cmd == 'file-put':
        if not os.path.exists(a.path):
            print(f'file-put: no such file: {a.path}', file=sys.stderr)
            return 1
        if os.path.isdir(a.path):
            print(f'file-put: {a.path} is a directory; use install for '
                  f'directories', file=sys.stderr)
            return 1
        name = a.name or os.path.basename(a.path)
        if not name or '/' in name or '\\' in name or '..' in name:
            print(f'file-put: bad guest name: {name!r}', file=sys.stderr)
            return 1
        size = os.path.getsize(a.path)
        local_sha = sha256_file(a.path)
        endpoint = bridge_ready(a)
        if endpoint is None:
            return 2

        def _progress(i, chunks):
            print(f'file-put {name}: chunk {i + 1}/{chunks}',
                  file=sys.stderr)

        resp = bridge_upload(endpoint,
                             {'cmd': 'file-put', 'path': name, 'size': size},
                             a.path, on_chunk=_progress)
        if resp is None:
            print('guest bridge did not answer', file=sys.stderr)
            return 2
        if not resp.get('ok'):
            print(f"file-put failed: {resp.get('error', 'unknown error')}",
                  file=sys.stderr)
            return 1
        guest_sha = resp.get('sha256')
        if guest_sha is not None and guest_sha != local_sha:
            print(f'file-put failed: guest sha256 {guest_sha} does not '
                  f'match local {local_sha}', file=sys.stderr)
            return 1
        dest = f"{guest_dest_dir(name)}/{name}"
        # ASCII-only verdict: the suite reads this line back and prints
        # it in its own verdicts, and on Windows stdout is cp1252 — the
        # U+2026 this line used to end with came back as byte 0x85,
        # which the suite's UTF-8 decode then choked on (issue #9).
        print(f'file-put {name} -> {dest} '
              f'({size} bytes, sha256 {local_sha[:12]}...)')
        return 0

    if a.cmd == 'launch':
        endpoint = bridge_ready(a)
        if endpoint is None:
            return 2
        resp = bridge_call(endpoint, {'cmd': 'launch', 'bundle_id': a.bundle_id})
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
        if os.path.isdir(staged):
            payload_path = staged + '.zip'
            zip_dir(staged, payload_path)
            name = os.path.basename(payload_path)
            print(f'staged archive for install: {payload_path}')
        else:
            payload_path = staged
            name = os.path.basename(payload_path)
        endpoint = bridge_ready(a)
        if endpoint is None:
            return 2
        resp = bridge_upload(endpoint,
                             {'cmd': 'install', 'name': name,
                              'size': os.path.getsize(payload_path)},
                             payload_path)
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
