#!/usr/bin/env python3
"""Control a running SWEET guest over QMP: pause, resume, snapshots, logs.

  sweet-runner.py [--mon tcp:127.0.0.1:PORT] status
  sweet-runner.py [--mon ...] pause | resume
  sweet-runner.py [--mon ...] snapshot-save NAME
  sweet-runner.py [--mon ...] snapshot-load NAME
  sweet-runner.py [--mon ...] snapshot-list
  sweet-runner.py [--mon ...] snapshot-delete NAME
  sweet-runner.py [--mon ...] shutdown
  sweet-runner.py [--mon ...] logs [--rundir DIR] [--out FILE]

This is the command-line skeleton of the W6 runner (Play/Pause/Reset,
snapshot management, log export) before it gets a window. It talks to
the same QMP monitor `qemu-sweet.py` writes to OUTDIR/mon.txt, and it
reuses that file's `qmp_session()` the way `sweet-input.py` does.

Snapshots are QEMU's internal snapshots (the `savevm` family): save and
load pause the guest first so the snapshot is consistent, then resume
it. Without --mon the endpoint is read from OUTDIR/mon.txt (default
D:\\ios\\run\\out). `logs` shells out to tools/sweet-log-bundle.py.
"""
import argparse, importlib.util, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def load_qemu_sweet():
    spec = importlib.util.spec_from_file_location('qemu_sweet', os.path.join(HERE, 'qemu-sweet.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_endpoint(text):
    text = text.strip()
    m = re.match(r'tcp:([^:,]+):(\d+)', text)
    if m:
        return f'{m.group(1)};{m.group(2)}'
    if text.startswith('unix:'):
        return text[5:].split(',')[0]
    return text.split(',')[0]


class Runner:
    def __init__(self, qs, ep):
        self.qs, self.sess = qs, qs.qmp_session(ep)

    def call(self, execute, **args):
        r = self.sess[1](execute, **args)
        if 'error' in r:
            sys.exit(f'{execute}: {r["error"]}')
        return r.get('return')

    def status(self):
        r = self.call('query-status')
        print(f"status: {r['status']} (running={r['running']})")
        return r

    def pause(self):
        self.call('stop')
        print('paused')

    def resume(self):
        self.call('cont')
        print('resumed')

    def hmp(self, command):
        return self.call('human-monitor-command',
                         **{'command-line': command})

    def snapshot_mutation(self, command):
        # savevm, loadvm and delvm are silent on success. Their errors can
        # arrive as monitor output inside a successful QMP reply.
        diagnostic = self.hmp(command).rstrip()
        if diagnostic:
            print(f'{command}: {diagnostic}', file=sys.stderr)
            sys.exit(1)

    def snapshot_name(self, name):
        # The name is pasted into an HMP command line; a name with a space
        # or a newline would run a second monitor command.
        if not re.fullmatch(r'[A-Za-z0-9._-]+', name or ''):
            print(f'snapshot name must be [A-Za-z0-9._-]+, got {name!r}',
                  file=sys.stderr)
            sys.exit(2)
        return name

    def snapshot_save(self, name):
        # HMP savevm, not QMP snapshot-save: the QMP form is a job that
        # needs job-id and tag as well as vmstate, and run 47559717457
        # failed with "Parameter 'job-id' is missing" (no snapshot, so no
        # M0 gate). savevm is the same save_snapshot() call with the
        # arguments filled in.
        self.snapshot_name(name)
        self.call('stop')
        try:
            self.snapshot_mutation(f'savevm {name}')
        finally:
            self.call('cont')
        print(f'snapshot saved: {name}')

    def snapshot_load(self, name):
        self.snapshot_name(name)
        self.call('stop')
        try:
            self.snapshot_mutation(f'loadvm {name}')
        finally:
            self.call('cont')
        print(f'snapshot loaded: {name}')

    def snapshot_list(self):
        r = self.hmp('info snapshots')
        print(r.rstrip() or '(no snapshots)')

    def snapshot_delete(self, name):
        self.snapshot_name(name)
        self.snapshot_mutation(f'delvm {name}')
        print(f'snapshot deleted: {name}')

    def shutdown(self):
        self.call('quit')
        print('QEMU is shutting down')

    def logs(self, rundir, out):
        bundle = os.path.join(HERE, 'sweet-log-bundle.py')
        subprocess.run([sys.executable, bundle, '--rundir', rundir, '--out', out],
                       check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=r'D:\ios\run\out')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status')
    sub.add_parser('pause')
    sub.add_parser('resume')
    for name in ('snapshot-save', 'snapshot-load', 'snapshot-delete'):
        p = sub.add_parser(name)
        p.add_argument('name')
    sub.add_parser('snapshot-list')
    sub.add_parser('shutdown')
    lg = sub.add_parser('logs')
    lg.add_argument('--rundir', default=r'D:\ios\run\out')
    lg.add_argument('--out', default='sweet-logs.zip')
    a = ap.parse_args()

    if a.cmd == 'logs':
        # logs needs no QMP session at all.
        subprocess.run([sys.executable, os.path.join(HERE, 'sweet-log-bundle.py'),
                        '--rundir', a.rundir, '--out', a.out], check=True)
        print(f'log bundle written: {a.out}')
        return 0

    ep = parse_endpoint(a.mon) if a.mon else parse_endpoint(
        open(os.path.join(a.outdir, 'mon.txt')).read())
    qs = load_qemu_sweet()
    runner = Runner(qs, ep)
    if a.cmd == 'status':
        runner.status()
    elif a.cmd == 'pause':
        runner.pause()
    elif a.cmd == 'resume':
        runner.resume()
    elif a.cmd == 'snapshot-save':
        runner.snapshot_save(a.name)
    elif a.cmd == 'snapshot-load':
        runner.snapshot_load(a.name)
    elif a.cmd == 'snapshot-list':
        runner.snapshot_list()
    elif a.cmd == 'snapshot-delete':
        runner.snapshot_delete(a.name)
    elif a.cmd == 'shutdown':
        runner.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
