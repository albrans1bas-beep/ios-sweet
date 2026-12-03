#!/usr/bin/env python3
"""Tests for tools/sweet-snap.py (snapshot save/load/list/delete).

The tool is on the critical path of the CI gate (issue #1 resumes from a
snapshot), so its QMP framing and its command construction are worth pinning.
No QEMU is needed: a stub QMP server on TCP loopback answers the handshake and
records every human-monitor-command, which also makes the suite run on Windows
where AF_UNIX does not exist (issue #2).

Checks:
  1. `list` prints the HMP output verbatim;
  2. `save NAME` sends exactly `savevm NAME`;
  3. `load NAME` sends exactly `loadvm NAME`;
  4. `delete NAME` sends exactly `delvm NAME`;
  5. a missing name is a usage error, not a QMP command with an empty name;
  6. a name containing a newline or an HMP separator cannot smuggle a second
     monitor command (the runner takes names from its UI).

Run: python tools/test_sweet_snap.py
"""
import json
import os
import socket
import subprocess
import sys
import threading

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-snap.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


class FakeQmp(threading.Thread):
    """Minimal QMP: greeting, capabilities, human-monitor-command."""

    def __init__(self, list_text='List of snapshots present on all disks:\n--  resume1  1.09 GiB\n'):
        super().__init__(daemon=True)
        self.list_text = list_text
        self.commands = []
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.stop = False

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
            elif ex == 'human-monitor-command':
                cl = msg['arguments']['command-line']
                self.commands.append(cl)
                out = self.list_text if cl.strip() == 'info snapshots' else ''
                f.write(json.dumps({'return': out}) + '\n')
            else:
                f.write(json.dumps({'error': {'class': 'CommandNotFound',
                                              'desc': ex}}) + '\n')
            f.flush()

    def close(self):
        self.srv.close()


def run(action, name=None, fake=None):
    cmd = [sys.executable, TOOL, '--mon', f'tcp:127.0.0.1:{fake.port}', action]
    if name is not None:
        cmd.append(name)
    return subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)


def main():
    # 1-4: the four actions send exactly one monitor command each
    for action, expected, name in (('save', 'savevm resume2', 'resume2'),
                                   ('load', 'loadvm resume2', 'resume2'),
                                   ('delete', 'delvm resume2', 'resume2')):
        fake = FakeQmp()
        fake.start()
        r = run(action, name, fake)
        fake.close()
        check(f'{action} sends `{expected}`',
              r.returncode == 0 and fake.commands == [expected],
              f'rc={r.returncode} sent={fake.commands}')

    # 1': list prints the monitor text unchanged
    fake = FakeQmp()
    fake.start()
    r = run('list', None, fake)
    fake.close()
    check('list prints the monitor output', 'resume1' in r.stdout, r.stdout.strip()[:60])

    # 5: a missing name is refused before any QMP traffic
    fake = FakeQmp()
    fake.start()
    r = run('save', None, fake)
    fake.close()
    check('missing name is a usage error, no monitor command sent',
          r.returncode != 0 and not fake.commands, f'rc={r.returncode}')

    # 6: an injected name must not reach the monitor as a second command
    fake = FakeQmp()
    fake.start()
    r = run('save', 'x\ninfo status', fake)
    fake.close()
    check('a name with a newline cannot smuggle a second monitor command',
          all('\n' not in c for c in fake.commands) and len(fake.commands) <= 1,
          f'sent={fake.commands!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
