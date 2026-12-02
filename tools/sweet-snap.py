#!/usr/bin/env python3
"""Snapshots of a running Sweet Runner VM over QMP.

    python tools/sweet-snap.py --mon tcp:127.0.0.1:PORT save boot
    python tools/sweet-snap.py --mon tcp:127.0.0.1:PORT list
    python tools/sweet-snap.py --mon tcp:127.0.0.1:PORT delete boot

`save` writes a full VM state snapshot (RAM + devices) into the qcow2
overlay, so a later boot with

    python tools/qemu-sweet.py payload.bin OUTDIR --overlay --disk rootfs.img ...
        --loadvm boot

comes back with SpringBoard already running in seconds instead of paying a
cold boot.  The snapshot lives in OUTDIR/rootfs-overlay.qcow2: keep that file
(the boot recipe keeps it automatically when --loadvm is given).
"""
import argparse
import json
import os
import re
import socket
import sys


NAME_RE = re.compile(r'^[A-Za-z0-9._-]{1,63}$')


def parse_ep(s):
    s = s.strip()
    if s.startswith('tcp:'):
        host, port = s[4:].rsplit(':', 1)
        return ('tcp', host, int(port))
    if s.startswith('unix:'):
        return ('unix', s[5:])
    p = os.path.join(s, 'mon.txt')
    if os.path.exists(p):
        return parse_ep(open(p).read())
    sys.exit(f'cannot parse endpoint: {s!r}')


def session(ep):
    if ep[0] == 'tcp':
        sock = socket.create_connection((ep[1], ep[2]), timeout=20)
    else:
        if not hasattr(socket, 'AF_UNIX'):
            sys.exit('unix sockets are not available here; pass tcp:HOST:PORT')
        sock = socket.socket(socket.AF_UNIX)
        sock.connect(ep[1])
    sock.settimeout(120)
    f = sock.makefile('rw')
    f.readline()                      # greeting

    def cmd(execute, **args):
        f.write(json.dumps({'execute': execute, 'arguments': args}) + '\n')
        f.flush()
        while True:
            line = f.readline()
            if not line:
                sys.exit('QMP closed while waiting for ' + execute)
            r = json.loads(line)
            if 'return' in r or 'error' in r:
                return r

    cmd('qmp_capabilities')
    return sock, cmd


def hmp(cmd, text):
    """Human monitor command; QMP returns its text output."""
    r = cmd('human-monitor-command', **{'command-line': text})
    if 'error' in r:
        sys.exit(f'{text}: {r["error"]}')
    return r.get('return', '')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', help='QMP endpoint (default: reads OUTDIR/mon.txt)')
    ap.add_argument('action', choices=('save', 'load', 'list', 'delete'))
    ap.add_argument('name', nargs='?')
    a = ap.parse_args()

    if a.action != 'list' and not a.name:
        sys.exit('a snapshot name is required')
    if a.name is not None and not NAME_RE.match(a.name):
        # The name goes into an HMP command line, so whitespace and separators
        # are not merely ugly: QEMU answers "extraneous characters at the end of
        # line" and the user sees a monitor error for what is a naming mistake.
        sys.exit(f'sweet-snap: invalid snapshot name {a.name!r}: use letters, digits, '
                 'dot, dash and underscore (max 63 chars)')
    sock, cmd = session(parse_ep(a.mon or '.'))
    try:
        if a.action == 'list':
            print(hmp(cmd, 'info snapshots').strip())
        elif a.action == 'save':
            print('saving (this writes RAM into the overlay; tens of seconds)…',
                  flush=True)
            print(hmp(cmd, f'savevm {a.name}').strip() or f'saved {a.name}')
        elif a.action == 'load':
            print(hmp(cmd, f'loadvm {a.name}').strip() or f'loaded {a.name}')
        else:
            print(hmp(cmd, f'delvm {a.name}').strip() or f'deleted {a.name}')
    finally:
        sock.close()


if __name__ == '__main__':
    main()
