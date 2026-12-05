#!/usr/bin/env python3
"""Tests for tools/sweet-runner.py (runner control CLI: W6).

The CLI is the headless form of the runner window's transport bar
(Pause/Resume, snapshots, shutdown, log export), so its QMP framing and
its pause-first snapshot order are worth pinning. No QEMU is needed: a
stub QMP server on TCP loopback answers the handshake and records every
command, which also makes the suite run on Windows where AF_UNIX does
not exist (issue #2).

The TCP transport is the point of the first checks: sweet-runner.py
documents `--mon tcp:HOST:PORT`, but qemu-sweet.py's qmp_session() only
tried TCP on Windows and mistook '127.0.0.1;PORT' for a unix socket path
on Linux (FileNotFoundError before any QMP traffic), so every --mon tcp:
call failed on Linux until that was fixed. The suite also caught a
second bug on the way in: snapshot-list sent the monitor command with
the argument spelled `command_line`, while QEMU's schema (and every
other tool here) spells it `command-line`, so a real QEMU would have
rejected the call.

Checks:
  1. parse_endpoint: tcp: with and without trailing chardev args;
  2. parse_endpoint: unix: with and without trailing chardev args;
  3. parse_endpoint: a bare path passes through;
  4. status prints the QMP status and sends query-status;
  5. pause sends stop, resume sends cont;
  6. snapshot-save sends stop, snapshot-save, cont -- in that order;
  7. snapshot-load sends stop, snapshot-load, cont -- in that order;
  8. snapshot-load still resumes (cont) when the load itself errors;
  9. snapshot-list prints the monitor output verbatim;
 10. snapshot-delete sends snapshot-delete with the name as vmstate;
 11. shutdown sends quit;
 12. a QMP error exits non-zero and names the command;
 13. a missing mon.txt with no --mon fails before any QMP traffic;
 14. the logs subcommand writes a real bundle through sweet-log-bundle.py;
 15. the logs subcommand fails on a missing rundir;
 16. a missing snapshot name is a usage error, not a QMP command.

Run: python tools/test_sweet_runner.py
"""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-runner.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_tool():
    spec = importlib.util.spec_from_file_location('sweet_runner', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeQmp(threading.Thread):
    """Minimal QMP: greeting, capabilities, records every command."""

    def __init__(self, list_text='(no snapshots)\n', error_for=None, mutation_text=''):
        super().__init__(daemon=True)
        self.list_text = list_text
        self.mutation_text = mutation_text
        self.error_for = error_for
        self.commands = []  # [(execute, arguments)] in arrival order
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]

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
            else:
                self.commands.append((ex, msg.get('arguments', {})))
                if ex == self.error_for:
                    f.write(json.dumps({'error': {'class': 'GenericError',
                                                  'desc': f'{ex} failed'}}) + '\n')
                elif ex == 'query-status':
                    f.write(json.dumps({'return': {'status': 'running',
                                                   'running': True}}) + '\n')
                elif ex == 'human-monitor-command':
                    command = msg['arguments']['command-line']
                    reply = self.list_text if command == 'info snapshots' else self.mutation_text
                    f.write(json.dumps({'return': reply}) + '\n')
                else:
                    f.write(json.dumps({'return': {}}) + '\n')
            f.flush()

    def close(self):
        self.srv.close()


def run_cli(args, fake=None):
    cmd = [sys.executable, TOOL]
    if fake is not None:
        cmd += ['--mon', f'tcp:127.0.0.1:{fake.port}']
    cmd += args
    return subprocess.run(cmd, encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60)


def main():
    runner = load_tool()

    # 1-3: endpoint parsing (module level, no QMP involved)
    check('parse_endpoint tcp:HOST:PORT',
          runner.parse_endpoint('tcp:127.0.0.1:4444') == '127.0.0.1;4444')
    check('parse_endpoint tcp: drops trailing chardev args',
          runner.parse_endpoint('tcp:127.0.0.1:4444,server,nowait') == '127.0.0.1;4444')
    check('parse_endpoint unix: drops trailing chardev args',
          runner.parse_endpoint('unix:/tmp/out/mon.sock,server,nowait') == '/tmp/out/mon.sock')
    check('parse_endpoint bare path passes through',
          runner.parse_endpoint('/tmp/out/mon.sock') == '/tmp/out/mon.sock')

    # 4: status over the TCP endpoint -- the regression check for the
    # qmp_session fix (on Linux this died with FileNotFoundError first)
    fake = FakeQmp()
    fake.start()
    r = run_cli(['status'], fake)
    fake.close()
    check('status prints the QMP status over tcp:',
          r.returncode == 0 and 'status: running (running=True)' in r.stdout
          and fake.commands == [('query-status', {})],
          f'rc={r.returncode} sent={fake.commands} out={r.stdout.strip()!r}')

    # 5: pause / resume
    for action, expected, word in (('pause', 'stop', 'paused'),
                                   ('resume', 'cont', 'resumed')):
        fake = FakeQmp()
        fake.start()
        r = run_cli([action], fake)
        fake.close()
        check(f'{action} sends {expected} and prints {word!r}',
              r.returncode == 0 and fake.commands == [(expected, {})]
              and word in r.stdout,
              f'rc={r.returncode} sent={fake.commands}')

    # 6-7: snapshot save/load pause first, resume after, in order. The
    # command inside is HMP savevm/loadvm: QMP snapshot-save is a job that
    # also needs job-id and tag, and the missing job-id failed the real run
    # 47559717457.
    for action, hmp in (('snapshot-save', 'savevm resume1'),
                        ('snapshot-load', 'loadvm resume1')):
        fake = FakeQmp()
        fake.start()
        r = run_cli([action, 'resume1'], fake)
        fake.close()
        want = [('stop', {}),
                ('human-monitor-command', {'command-line': hmp}),
                ('cont', {})]
        check(f'{action} sends stop, {hmp!r}, cont in order',
              r.returncode == 0 and fake.commands == want,
              f'rc={r.returncode} sent={fake.commands}')

    # 8: a failed load still resumes the guest (the finally in the tool)
    fake = FakeQmp(error_for='human-monitor-command')
    fake.start()
    r = run_cli(['snapshot-load', 'resume1'], fake)
    fake.close()
    want = [('stop', {}),
            ('human-monitor-command', {'command-line': 'loadvm resume1'}),
            ('cont', {})]
    check('a failed snapshot-load still resumes the guest',
          r.returncode != 0 and fake.commands == want
          and 'human-monitor-command' in r.stderr,
          f'rc={r.returncode} sent={fake.commands} err={r.stderr.strip()[:80]!r}')

    # 9: snapshot-list prints the monitor text unchanged
    fake = FakeQmp(list_text='List of snapshots present on all disks:\n--  resume1  1.09 GiB\n')
    fake.start()
    r = run_cli(['snapshot-list'], fake)
    fake.close()
    check('snapshot-list prints the monitor output',
          r.returncode == 0 and 'resume1' in r.stdout
          and fake.commands == [('human-monitor-command',
                                 {'command-line': 'info snapshots'})],
          f'rc={r.returncode} sent={fake.commands}')
    # 10: snapshot-delete
    fake = FakeQmp()
    fake.start()
    r = run_cli(['snapshot-delete', 'resume1'], fake)
    fake.close()
    check('snapshot-delete sends delvm with the name',
          r.returncode == 0
          and fake.commands == [('human-monitor-command',
                                 {'command-line': 'delvm resume1'})]
          and 'snapshot deleted: resume1' in r.stdout,
          f'rc={r.returncode} sent={fake.commands}')

    # HMP can return a diagnostic inside a successful QMP response.
    diagnostic = 'No block device can accept snapshots'
    for action, command in (('snapshot-save', 'savevm'), ('snapshot-load', 'loadvm'),
                            ('snapshot-delete', 'delvm')):
        fake = FakeQmp(mutation_text=diagnostic + '\r\n')
        fake.start()
        r = run_cli([action, 'resume1'], fake)
        fake.close()
        want = [('human-monitor-command', {'command-line': f'{command} resume1'})]
        if command != 'delvm':
            want = [('stop', {}), *want, ('cont', {})]
        check(f'{action} reports the HMP diagnostic and exits with failure',
              r.returncode != 0 and diagnostic in r.stderr and not r.stdout
              and fake.commands == want,
              f'rc={r.returncode} sent={fake.commands} err={r.stderr.strip()!r}')

    # 10b: a name that would run a second HMP command is refused before
    # any QMP traffic.
    fake = FakeQmp()
    fake.start()
    r = run_cli(['snapshot-save', 'a b'], fake)
    fake.close()
    check('a snapshot name with a space is refused before QMP',
          r.returncode == 2 and fake.commands == []
          and 'snapshot name must be' in r.stderr,
          f'rc={r.returncode} sent={fake.commands} err={r.stderr.strip()[:80]!r}')

    # 11: shutdown
    fake = FakeQmp()
    fake.start()
    r = run_cli(['shutdown'], fake)
    fake.close()
    check('shutdown sends quit',
          r.returncode == 0 and fake.commands == [('quit', {})]
          and 'shutting down' in r.stdout,
          f'rc={r.returncode} sent={fake.commands}')

    # 12: a QMP error exits non-zero and names the command
    fake = FakeQmp(error_for='query-status')
    fake.start()
    r = run_cli(['status'], fake)
    fake.close()
    check('a QMP error exits non-zero naming the command',
          r.returncode != 0 and 'query-status' in r.stderr,
          f'rc={r.returncode} err={r.stderr.strip()[:80]!r}')

    # 13: no --mon and no mon.txt fails before any QMP traffic
    with tempfile.TemporaryDirectory() as empty:
        r = subprocess.run([sys.executable, TOOL, '--outdir', empty, 'status'],
                           encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60)
    check('a missing mon.txt fails without QMP traffic',
          r.returncode != 0, f'rc={r.returncode} err={r.stderr.strip()[:80]!r}')

    # 14-15: logs goes through the real sweet-log-bundle.py
    with tempfile.TemporaryDirectory() as tmp:
        rundir = os.path.join(tmp, 'run')
        os.mkdir(rundir)
        with open(os.path.join(rundir, 'serial.txt'), 'w') as f:
            f.write('SWEET INPUT: touch down\n')
        out = os.path.join(tmp, 'logs.zip')
        r = run_cli(['logs', '--rundir', rundir, '--out', out])
        ok = (r.returncode == 0 and os.path.isfile(out)
              and 'MANIFEST.txt' in zipfile.ZipFile(out).namelist()
              and 'log bundle written' in r.stdout)
        check('logs writes a real bundle through sweet-log-bundle.py',
              ok, f'rc={r.returncode} out={r.stdout.strip()!r}')
        r = run_cli(['logs', '--rundir', os.path.join(tmp, 'nope'),
                     '--out', os.path.join(tmp, 'x.zip')])
        check('logs fails on a missing rundir',
              r.returncode != 0, f'rc={r.returncode}')

    # 16: a missing snapshot name is a usage error, no QMP command sent
    fake = FakeQmp()
    fake.start()
    r = run_cli(['snapshot-save'], fake)
    fake.close()
    check('a missing snapshot name is a usage error, no QMP command sent',
          r.returncode != 0 and not fake.commands, f'rc={r.returncode}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
