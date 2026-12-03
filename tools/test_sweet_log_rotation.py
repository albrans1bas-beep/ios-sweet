#!/usr/bin/env python3
"""Rotation regression tests that run on Windows (issues #12 and #18).

The rotate checks live in test_sweet_qemu.py, but that suite builds its fake
qemu-system-aarch64 as an extensionless shebang script, which `shutil.which`
cannot find on Windows - so on the product OS those checks have never run.
This suite needs no QEMU at all: rotate_log() takes an injected session_fn, and
each fixture plays the monitor's part, including creating the file QEMU would.

  1-4  (#12) a monitor diagnostic inside a successful QMP `return` is a refusal,
       not success: qemu.log survives, no qemu.log.1 appears, and the logfile
       path was quoted for HMP.
  5-7  (#12) an output directory whose name contains a space still rotates, and
       the old bytes land in qemu.log.1.
  8-11 (#18) a previous run's retained qemu.log.rot is untouched by a failed QMP
       connection, and qemu.log itself is untouched too.
  12-14 (#18) the same retained file survives a later successful rotation, which
       switches through a fresh qemu.log.rot.<pid>.<n> target.

Run: python tools/test_sweet_log_rotation.py
Exit status is 0 when every check passes.
"""
import importlib.util
import os
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('qemu_sweet',
                                              os.path.join(HERE, 'qemu-sweet.py'))
qs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qs)

HMP_REJECT = {'return': 'logfile: extraneous characters at the end of line\r\n'}

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


class FakeSession:
    """Plays QEMU's monitor: records commands, returns scripted replies.

    With create=True a `logfile <path>` command creates that path, the way QEMU
    would, so rotate_log's "did QEMU really switch" check is exercised for real.
    """

    def __init__(self, replies, create=True):
        self.replies = list(replies)
        self.cmds = []
        self.create = create

    def __call__(self, mon):
        outer = self

        class S:
            def close(self):
                pass

        def call(cmd, **kw):
            line = kw.get('command-line', '')
            outer.cmds.append(line)
            if outer.create and line.startswith('logfile '):
                target = line[len('logfile '):].strip()
                if target.startswith('"') and target.endswith('"'):
                    target = target[1:-1].replace('\\\\', '\\').replace('\\"', '"')
                try:
                    with open(target, 'ab'):
                        pass
                except OSError:
                    pass
            return outer.replies.pop(0) if outer.replies else {'return': ''}

        return S(), call


def case_hmp_reject_preserves_log():
    tmp = tempfile.mkdtemp(prefix='sweet rot ')
    log = os.path.join(tmp, 'qemu.log')
    with open(log, 'wb') as f:
        f.write(b'current run bytes\n')
    sess = FakeSession([HMP_REJECT])
    ok = qs.rotate_log('tcp:127.0.0.1:1', tmp, session_fn=sess)
    check('a HMP diagnostic in `return` is not success', ok is False, f'ok={ok!r}')
    check('qemu.log survives a refused rotation',
          os.path.exists(log) and open(log, 'rb').read() == b'current run bytes\n')
    check('no qemu.log.1 is created on refusal',
          not os.path.exists(os.path.join(tmp, 'qemu.log.1')))
    check('the logfile path was quoted for HMP',
          bool(sess.cmds) and '"' in sess.cmds[0], sess.cmds[:1])


def case_space_in_path_succeeds():
    tmp = tempfile.mkdtemp(prefix='sweet with space ')
    outdir = os.path.join(tmp, 'run dir')
    os.makedirs(outdir)
    log = os.path.join(outdir, 'qemu.log')
    with open(log, 'wb') as f:
        f.write(b'old\n')
    sess = FakeSession([{'return': ''}, {'return': ''}])
    ok = qs.rotate_log('tcp:127.0.0.1:1', outdir, session_fn=sess)
    check('rotation succeeds through a directory with a space', ok is True, f'ok={ok!r}')
    check('both logfile commands quote the path',
          len(sess.cmds) == 2 and all('"' in c for c in sess.cmds), sess.cmds)
    rotated = os.path.join(outdir, 'qemu.log.1')
    check('the old bytes are in qemu.log.1',
          os.path.exists(rotated) and open(rotated, 'rb').read().startswith(b'old'))


def case_retained_tail_survives_timeout():
    tmp = tempfile.mkdtemp(prefix='sweet rot18 ')
    log = os.path.join(tmp, 'qemu.log')
    retained = os.path.join(tmp, 'qemu.log.rot')
    with open(log, 'wb') as f:
        f.write(b'current\n')
    previous = b'previous run post-switch diagnostics\n'
    with open(retained, 'wb') as f:
        f.write(previous)

    def boom(mon):
        raise TimeoutError('no QMP here')

    ok = qs.rotate_log('tcp:127.0.0.1:1', tmp, session_fn=boom)
    check('a failed connect returns False', ok is False, f'ok={ok!r}')
    check('the previous run tail still exists', os.path.exists(retained))
    check('its bytes are untouched',
          os.path.exists(retained) and open(retained, 'rb').read() == previous)
    check('the current qemu.log is untouched',
          open(log, 'rb').read() == b'current\n')


def case_retained_tail_survives_success():
    tmp = tempfile.mkdtemp(prefix='sweet rot18b ')
    log = os.path.join(tmp, 'qemu.log')
    retained = os.path.join(tmp, 'qemu.log.rot')
    with open(log, 'wb') as f:
        f.write(b'current\n')
    with open(retained, 'wb') as f:
        f.write(b'previous\n')
    sess = FakeSession([{'return': ''}, {'return': ''}])
    ok = qs.rotate_log('tcp:127.0.0.1:1', tmp, session_fn=sess)
    check('a later rotation succeeds', ok is True, f'ok={ok!r}')
    check('the retained tail survives a successful rotation',
          os.path.exists(retained) and open(retained, 'rb').read() == b'previous\n')
    targets = [c for c in sess.cmds
               if 'qemu.log.rot' in c and not c.strip().endswith('qemu.log"')]
    check('the switch target is fresh, not the retained qemu.log.rot',
          bool(targets) and all(not c.strip().endswith('qemu.log.rot"')
                                for c in targets), targets)


def main():
    case_hmp_reject_preserves_log()
    case_space_in_path_succeeds()
    case_retained_tail_survives_timeout()
    case_retained_tail_survives_success()
    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
