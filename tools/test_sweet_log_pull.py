#!/usr/bin/env python3
"""Tests for tools/sweet-log-pull.sh (W3, PLAN-V2 section 5).

sweet-log-pull.sh reads the SWEET console log (kernel patch 0047) off a
phone booted into OrangeFox recovery: it finds the userdata block device
through `adb shell`, works out how many 4 KiB blocks to skip so only the
last 1025 blocks are read, pulls them with `adb exec-out dd`, and hands
the dump to `sweet-log.py`. Until now it had no committed suite at all:
it only ever ran on the author's host against a real phone. These checks
pin the rules that matter:

  * the usage: no argument exits 2 with a usage line (dash reports a
    bad parameter expansion as 2), and a device the
    phone cannot find fails loudly instead of pulling from an empty
    device name;
  * the device lookup: the `adb shell` probe names both by-name paths
    (`/dev/block/by-name/userdata` first, then
    `/dev/block/bootdevice/by-name/userdata`), and CRLF line endings
    from the phone's shell are stripped before the name is used;
  * the skip arithmetic: `skip = bytes / 4096 - 1025`, so a
    4096*2048-byte userdata reads blocks 1023..2047, and the `dd`
    always reads exactly 1025 blocks;
  * the pull: `adb exec-out` runs `dd if=<dev> bs=4096 skip=<skip>
    count=1025` and its bytes land byte-identical in `<out>.bin`, and
    the stderr report names the device, the byte count, the block
    range and the pulled size;
  * the handoff: `sweet-log.py` is invoked as
    `sweet-log.py <out>.bin <out>`, and a failing `adb` at any step
    (device lookup, blockdev size, or the pull itself) stops the run
    before the handoff, so a half-pulled log is never parsed as good;
    a userdata smaller than 1025 blocks reads from block 0 instead
    of passing a negative skip to `dd`.

Run: python3 tools/test_sweet_log_pull.py
Exit status is 0 when every check passes. No guest, no phone, no
`adb`: a fake `adb` on PATH answers the shell probes and the pull,
and a stub `sweet-log.py` next to a byte-identical copy of the script
records the handoff. The tool itself needs `adb` and a phone, so the script-running half
only runs where the script can start: it is probed first and skipped
with a SKIP line where it cannot (Windows cannot execute a shebang
script through the native CreateProcess, WinError 193 — the same
harness limitation test_qemu_settings.py probes for, issue #9).
The byte-identical check still runs everywhere, and the probe is
pinned by two checks of its own, so a probe that cannot fail cannot
ship.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-log-pull.sh')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}'
          + (f'  [{detail}]' if detail else ''))


def _probe_starts(exe, env):
    """True when the program at exe starts here, whatever it exits.

    The probe is how the script-running half decides whether to run:
    the script under test is a `#!/bin/sh` script, and on Windows the
    native CreateProcess cannot start it at all (WinError 193), so
    probing once keeps the suite from dying on an uncaught OSError for
    a harness limitation. The exit code is deliberately ignored: with
    no arguments the script exits 2 on the usage path, which still
    proves it started. stdin is closed: a bare interpreter with no
    script would otherwise wait on it.
    """
    try:
        subprocess.run([exe], encoding='utf-8', errors='replace',
                       stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, env=env, timeout=10)
    except OSError:
        return False
    return True


FAKE_ADB = '''\
#!/usr/bin/env python3
"""Fake `adb`: answers the shell probes and the exec-out pull, logs
every invocation, and fails the step named by FAKE_ADB_FAIL."""
import os
import sys

log = os.environ.get('FAKE_ADB_LOG')
if log:
    with open(log, 'a') as f:
        f.write(repr(sys.argv[1:]) + '\\n')

fail = os.environ.get('FAKE_ADB_FAIL', '')
cr = '\\r' if os.environ.get('FAKE_ADB_CR') else ''

if sys.argv[1:2] == ['shell']:
    cmd = sys.argv[2]
    if 'blockdev' in cmd:
        if fail == 'size':
            sys.exit(1)
        sys.stdout.write(os.environ.get('FAKE_ADB_SIZE', '0') + cr + '\\n')
    elif 'for d in' in cmd:
        if fail == 'dev':
            sys.exit(1)
        dev = os.environ.get('FAKE_ADB_DEVICE', '')
        if dev:
            sys.stdout.write(dev + cr + '\\n')
    else:
        sys.exit(2)
elif sys.argv[1:2] == ['exec-out']:
    if fail == 'dd':
        sys.exit(1)
    ddfile = os.environ.get('FAKE_ADB_DD_FILE', '')
    with open(ddfile, 'rb') as f:
        sys.stdout.buffer.write(f.read())
else:
    sys.exit(2)
'''

STUB_LOG = '''\
#!/usr/bin/env python3
"""Stub `sweet-log.py`: records its argv and writes a marker output."""
import os
import sys

log = os.environ.get('STUB_LOG_ARGV')
if log:
    with open(log, 'a') as f:
        f.write(repr(sys.argv[1:]) + '\\n')
with open(sys.argv[2], 'w') as f:
    f.write('stub log for ' + sys.argv[1] + '\\n')
'''


class FakePhone:
    """A temp dir holding a byte-identical copy of the script, the stub
    sweet-log.py, a fake adb on PATH, and the files the run writes."""

    def __init__(self, tmp, device='/dev/block/mmcblk0p30',
                 size=str(4096 * 2048), dd_bytes=b'RING' * 64,
                 fail='', cr=False):
        self.dir = os.path.join(tmp, 'case')
        os.makedirs(self.dir)
        self.bin = os.path.join(self.dir, 'bin')
        os.makedirs(self.bin)
        # The copy under test must be the real script, byte for byte.
        with open(TOOL, 'rb') as f:
            real = f.read()
        self.script = os.path.join(self.dir, 'sweet-log-pull.sh')
        with open(self.script, 'wb') as f:
            f.write(real)
        os.chmod(self.script, 0o755)
        self.identical = real == open(self.script, 'rb').read()
        with open(os.path.join(self.dir, 'sweet-log.py'), 'w') as f:
            f.write(STUB_LOG)
        os.chmod(os.path.join(self.dir, 'sweet-log.py'), 0o755)
        adb = os.path.join(self.bin, 'adb')
        with open(adb, 'w') as f:
            f.write(FAKE_ADB)
        os.chmod(adb, 0o755)
        self.ddfile = os.path.join(self.dir, 'dd.bin')
        with open(self.ddfile, 'wb') as f:
            f.write(dd_bytes)
        self.calls = os.path.join(self.dir, 'adb-calls.txt')
        self.handoff = os.path.join(self.dir, 'log-argv.txt')
        self.env = dict(os.environ)
        self.env['PATH'] = self.bin + os.pathsep + os.environ['PATH']
        self.env['FAKE_ADB_LOG'] = self.calls
        self.env['FAKE_ADB_DEVICE'] = device
        self.env['FAKE_ADB_SIZE'] = size
        self.env['FAKE_ADB_DD_FILE'] = self.ddfile
        self.env['FAKE_ADB_FAIL'] = fail
        self.env['FAKE_ADB_CR'] = '1' if cr else ''
        self.env['STUB_LOG_ARGV'] = self.handoff

    def run(self, args):
        p = subprocess.run([self.script] + args, encoding='utf-8', errors='replace', env=self.env,
                           capture_output=True, text=True, timeout=30)
        return p.returncode, p.stdout, p.stderr

    def adb_calls(self):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as f:
            return [line.strip() for line in f if line.strip()]

    def handoffs(self):
        if not os.path.exists(self.handoff):
            return []
        with open(self.handoff) as f:
            return [line.strip() for line in f if line.strip()]


def main():
    tmp = tempfile.mkdtemp(prefix='sweet-log-pull-')
    try:
        # 1. the copy under test is the real script, byte for byte
        phone = FakePhone(tmp)
        check('copy under test is byte-identical to tools/sweet-log-pull.sh',
              phone.identical)

        # The probe must bite both ways: a program that starts is
        # runnable and a missing one is not (the Windows case, where
        # the shebang script cannot start at all).
        check('probe: an executable program is detected as runnable',
              _probe_starts(sys.executable, dict(os.environ)))
        check('probe: a missing program is detected as unrunnable',
              not _probe_starts(os.path.join(HERE, 'no-such-program'),
                                dict(os.environ)))
        script_runs = _probe_starts(phone.script, phone.env)
        if not script_runs:
            print('SKIP - usage/happy-path/failure checks: the script '
                  'under test cannot start on this host (shebang script, '
                  'no native executable)')
        else:
            # 2. no argument: usage error, exit 2 (dash reports a bad
            # parameter expansion as 2)
            rc, out, err = phone.run([])
            check('no argument exits 2 with a usage line',
                  rc == 2 and 'usage' in err.lower(), f'rc={rc} err={err!r}')

            # 3. happy path: device, size, pull, handoff
            outpath = os.path.join(tmp, 'phone.txt')
            rc, out, err = phone.run([outpath])
            check('happy path exits 0', rc == 0, f'rc={rc} err={err!r}')
            with open(outpath + '.bin', 'rb') as f:
                pulled = f.read()
            check('pulled bytes land byte-identical in <out>.bin',
                  pulled == b'RING' * 64, f'got {len(pulled)} bytes')
            check('stderr report names device, bytes, block range and size',
                  ('/dev/block/mmcblk0p30: 8388608 bytes' in err
                   and 'read blocks 1023..' in err and '(256 bytes)' in err),
                  f'err={err.strip()!r}')
            check('sweet-log.py is handed (<out>.bin, <out>)',
                  phone.handoffs() == [repr([outpath + '.bin', outpath])],
                  f'handoffs={phone.handoffs()!r}')
            with open(outpath) as f:
                made = f.read()
            check('stub sweet-log.py wrote the output file',
                  made == 'stub log for ' + outpath + '.bin\n', f'got {made!r}')

            # 4. the device probe names both by-name paths
            calls = phone.adb_calls()
            shell_calls = [c for c in calls if c.startswith("['shell'")]
            check('device probe names both by-name userdata paths',
                  len(shell_calls) >= 1
                  and '/dev/block/by-name/userdata' in shell_calls[0]
                  and '/dev/block/bootdevice/by-name/userdata' in shell_calls[0],
                  f'calls={shell_calls!r}')

            # 5. the pull is dd with the right skip and count
            dd_calls = [c for c in calls if c.startswith("['exec-out'")]
            check('pull runs dd bs=4096 skip=1023 count=1025 on the device',
                  len(dd_calls) == 1
                  and 'dd if=/dev/block/mmcblk0p30 bs=4096 skip=1023 count=1025'
                  in dd_calls[0],
                  f'calls={dd_calls!r}')

            # 6. a different size moves the skip but not the count
            phone2 = FakePhone(os.path.join(tmp, 't2'),
                               size=str(4096 * 3000))
            rc, out, err = phone2.run([os.path.join(tmp, 't2.txt')])
            dd_calls = [c for c in phone2.adb_calls()
                        if c.startswith("['exec-out'")]
            check('skip follows the size (3000 blocks -> skip 1975, count 1025)',
                  rc == 0 and len(dd_calls) == 1
                  and 'skip=1975 count=1025' in dd_calls[0],
                  f'rc={rc} calls={dd_calls!r}')

            # 7. CRLF from the phone's shell is stripped before use
            phone3 = FakePhone(os.path.join(tmp, 't3'), cr=True)
            rc, out, err = phone3.run([os.path.join(tmp, 't3.txt')])
            dd_calls = [c for c in phone3.adb_calls()
                        if c.startswith("['exec-out'")]
            check('CRLF device name is stripped (dd sees a clean device)',
                  rc == 0 and len(dd_calls) == 1
                  and 'if=/dev/block/mmcblk0p30 ' in dd_calls[0]
                  and '\\r' not in dd_calls[0]
                  and 'mmcblk0p30: 8388608 bytes' in err,
                  f'rc={rc} calls={dd_calls!r} err={err.strip()!r}')

            # 8. no userdata device: loud failure, no pull, no handoff
            phone4 = FakePhone(os.path.join(tmp, 't4'), device='')
            rc, out, err = phone4.run([os.path.join(tmp, 't4.txt')])
            check('missing userdata device exits 1 naming it, with no pull',
                  rc == 1 and 'userdata block device not found' in err
                  and not [c for c in phone4.adb_calls()
                           if c.startswith("['exec-out'")]
                  and phone4.handoffs() == [],
                  f'rc={rc} err={err.strip()!r}')

            # 9. a userdata smaller than 1025 blocks reads from block 0
            # instead of passing a negative skip to dd
            phone5 = FakePhone(os.path.join(tmp, 't5'),
                               size=str(4096 * 100))
            rc, out, err = phone5.run([os.path.join(tmp, 't5.txt')])
            dd_calls = [c for c in phone5.adb_calls()
                        if c.startswith("['exec-out'")]
            check('tiny userdata (100 blocks) reads from block 0, count 1025',
                  rc == 0 and len(dd_calls) == 1
                  and 'skip=0 count=1025' in dd_calls[0]
                  and len(phone5.handoffs()) == 1,
                  f'rc={rc} calls={dd_calls!r} err={err.strip()!r}')

            # 10. a failing adb at each step stops the run before the handoff
            for step, fail in (('device lookup', 'dev'),
                               ('blockdev size', 'size'),
                               ('pull', 'dd')):
                phonef = FakePhone(os.path.join(tmp, 'tf-' + fail), fail=fail)
                rc, out, err = phonef.run([os.path.join(tmp, 'tf.txt')])
                check(f'failing adb at the {step} step exits nonzero, no handoff',
                      rc != 0 and phonef.handoffs() == [],
                      f'rc={rc} err={err.strip()!r}')

            # 11. an output path with a space works
            spacedir = os.path.join(tmp, 'dir with space')
            os.makedirs(spacedir)
            phone6 = FakePhone(os.path.join(tmp, 't6'))
            out6 = os.path.join(spacedir, 'phone log.txt')
            rc, out, err = phone6.run([out6])
            check('output path with a space works',
                  rc == 0 and os.path.exists(out6 + '.bin')
                  and os.path.exists(out6),
                  f'rc={rc} err={err.strip()!r}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
