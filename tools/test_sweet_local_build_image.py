#!/usr/bin/env python3
"""Tests for tools/local-build-image.sh (W6, PLAN-V2 section 6).

local-build-image.sh builds the QEMU iOS rootfs on a local Linux/WSL
host: it hands the three OS dmgs to mkiosroot.sh, fsck's the image,
loop-mounts it at /mnt/iosroot, runs sweet-root-tweaks.py and
patch-ios-dsc.py over the mount, unmounts, fsck's again and reports
the image ready. Until now it had no committed suite at all: it only
ever ran on the author's host against real dmgs, as root, with a loop
mount. These checks pin the rules that matter:

  * the usage: fewer than four arguments exits 2 with a usage line,
    instead of dying on the first unbound $1 under `set -u`;
  * the handoff: mkiosroot.sh gets (OS, SystemOS, AppOS, OUT, SIZE)
    with the three dmgs resolved to absolute paths and SIZE defaulting
    to 15G, and an explicit SIZE is passed through untouched;
  * the order: mkiosroot, then mkdir, fsck, mount, the two Python
    steps, umount, fsck again — mount before any tool touches the
    image, and the second fsck only after a clean unmount;
  * the failures: a failing mkiosroot stops the run before the mount,
    a failing mount stops it before the Python steps, a failing
    root-tweaks step never reaches the DSC patch, and a failing DSC
    patch never reaches the second fsck — while the EXIT trap still
    unmounts in every case after the mount;
  * the tolerance: a failing fsck is ignored on both calls (the
    `|| true` on each), so a dirty image still finishes;
  * the trap: a failing umount on the success path still exits
    nonzero, and the trap re-runs it.

Run: python3 tools/test_sweet_local_build_image.py
Exit status is 0 when every check passes. No guest, no image, no
mount: a fake mkiosroot.sh next to a byte-identical copy of the script
and fake `realpath` / `mkdir` / `fsck.hfsplus` / `mount` / `umount` /
`python3` on PATH record every call. The tool itself needs loop
mounts and hfsplus, so the script-running half only runs where the
script can start: it is probed first and skipped with a SKIP line
where it cannot (Windows cannot execute a shebang script through the
native CreateProcess, WinError 193 — the same harness limitation
test_qemu_settings.py probes for, issue #9). The byte-identical check
still runs everywhere, and the probe is pinned by two checks of its
own, so a probe that cannot fail cannot ship.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'local-build-image.sh')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}'
          + (f'  [{detail}]' if detail else ''))


def _probe_starts(exe, env):
    """True when the program at exe starts here, whatever it exits.

    The probe is how the script-running half decides whether to run:
    the script under test is a `#!/usr/bin/env bash` script, and on
    Windows the native CreateProcess cannot start it at all
    (WinError 193), so probing once keeps the suite from dying on an
    uncaught OSError for a harness limitation. The exit code is
    deliberately ignored: with no arguments the script exits 2 on the
    usage path, which still proves it started. stdin is closed: a
    bare interpreter with no script would otherwise wait on it.
    """
    try:
        subprocess.run([exe], encoding='utf-8', errors='replace',
                       stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, env=env, timeout=10)
    except OSError:
        return False
    return True


FAKE_CMD = '''\
#!/usr/bin/python3
"""One fake for every external command local-build-image.sh calls:
realpath, mkdir, fsck.hfsplus, mount, umount, python3 and mkiosroot.sh.
Logs `name repr(argv)` to FAKE_LOG, then behaves (or fails) per the
FAKE_FAIL / FAKE_FSCK_RC / FAKE_MKIOSROOT_RC knobs."""
import os
import sys

name = os.path.basename(sys.argv[0])
log = os.environ.get('FAKE_LOG')
if log:
    with open(log, 'a') as f:
        f.write(name + ' ' + repr(sys.argv[1:]) + '\\n')

fail = os.environ.get('FAKE_FAIL', '')
if name == 'realpath':
    if fail == 'realpath':
        sys.exit(1)
    arg = sys.argv[1]
    if arg.startswith('/'):
        print(arg)
    else:
        print(os.path.join(os.getcwd(), arg))
elif name == 'mkdir':
    if fail == 'mkdir':
        sys.exit(1)
elif name == 'fsck.hfsplus':
    sys.exit(int(os.environ.get('FAKE_FSCK_RC', '0')))
elif name == 'mount':
    if fail == 'mount':
        sys.exit(1)
elif name == 'umount':
    if fail == 'umount':
        sys.exit(1)
elif name == 'python3':
    tool = sys.argv[1] if len(sys.argv) > 1 else ''
    if tool.endswith('sweet-root-tweaks.py') and fail == 'root-tweaks':
        sys.exit(1)
    if tool.endswith('patch-ios-dsc.py') and fail == 'dsc':
        sys.exit(1)
elif name == 'mkiosroot.sh':
    sys.exit(int(os.environ.get('FAKE_MKIOSROOT_RC', '0')))
'''


class FakeImage:
    """A temp dir holding a byte-identical copy of the script, a fake
    mkiosroot.sh next to it, fake commands on PATH, and the dmgs."""

    def __init__(self, tmp, fail='', fsck_rc='0', mkiosroot_rc='0'):
        self.dir = os.path.join(tmp, 'case')
        os.makedirs(self.dir)
        self.bin = os.path.join(self.dir, 'bin')
        os.makedirs(self.bin)
        # The copy under test must be the real script, byte for byte.
        with open(TOOL, 'rb') as f:
            real = f.read()
        self.script = os.path.join(self.dir, 'local-build-image.sh')
        with open(self.script, 'wb') as f:
            f.write(real)
        os.chmod(self.script, 0o755)
        self.identical = real == open(self.script, 'rb').read()
        for name in ('realpath', 'mkdir', 'fsck.hfsplus', 'mount',
                     'umount', 'python3'):
            path = os.path.join(self.bin, name)
            with open(path, 'w') as f:
                f.write(FAKE_CMD)
            os.chmod(path, 0o755)
        mk = os.path.join(self.dir, 'mkiosroot.sh')
        with open(mk, 'w') as f:
            f.write(FAKE_CMD)
        os.chmod(mk, 0o755)
        self.dmg = {}
        for key in ('OS.dmg', 'SystemOS.dmg', 'AppOS.dmg'):
            path = os.path.join(self.dir, key)
            with open(path, 'wb') as f:
                f.write(b'dmg:' + key.encode())
            self.dmg[key] = path
        self.out = os.path.join(self.dir, 'out.img')
        self.calls = os.path.join(self.dir, 'calls.txt')
        self.env = dict(os.environ)
        self.env['PATH'] = self.bin + os.pathsep + os.environ['PATH']
        self.env['FAKE_LOG'] = self.calls
        self.env['FAKE_FAIL'] = fail
        self.env['FAKE_FSCK_RC'] = fsck_rc
        self.env['FAKE_MKIOSROOT_RC'] = mkiosroot_rc

    def run(self, args, cwd=None):
        p = subprocess.run([self.script] + args, encoding='utf-8', errors='replace', env=self.env,
                           capture_output=True, text=True, timeout=30,
                           cwd=cwd or self.dir)
        return p.returncode, p.stdout, p.stderr

    def call_lines(self):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as f:
            return [line.rstrip('\n') for line in f if line.strip()]

    def names(self):
        return [line.split(' ', 1)[0] for line in self.call_lines()]

    def argv_of(self, name, index=0):
        found = [line for line in self.call_lines()
                 if line.split(' ', 1)[0] == name]
        if index >= len(found):
            return None
        return eval(found[index].split(' ', 1)[1])


def main():
    tmp = tempfile.mkdtemp(prefix='sweet-local-build-image-')
    try:
        # 1. the copy under test is the real script, byte for byte
        img = FakeImage(tmp)
        check('copy under test is byte-identical to tools/local-build-image.sh',
              img.identical)

        # The probe must bite both ways: a program that starts is
        # runnable and a missing one is not (the Windows case, where
        # the shebang script cannot start at all).
        check('probe: an executable program is detected as runnable',
              _probe_starts(sys.executable, dict(os.environ)))
        check('probe: a missing program is detected as unrunnable',
              not _probe_starts(os.path.join(HERE, 'no-such-program'),
                                dict(os.environ)))
        script_runs = _probe_starts(img.script, img.env)
        if not script_runs:
            print('SKIP - usage/happy-path/failure checks: the script '
                  'under test cannot start on this host (shebang script, '
                  'no native executable)')
        else:
            # 2. usage: fewer than four arguments exits 2 with a usage line
            for args in ([], ['a.dmg'], ['a.dmg', 'b.dmg', 'c.dmg']):
                rc, out, err = img.run(args)
                check(f'usage: {len(args)} arg(s) exits 2 with a usage line',
                      rc == 2 and 'usage: local-build-image.sh' in err
                      and img.names() == [],
                      f'rc={rc} err={err.strip()!r} calls={img.names()!r}')
                # fresh log per usage run: the calls file is shared, so
                # reset it between the three usage probes
                if os.path.exists(img.calls):
                    os.remove(img.calls)

            # 3. happy path
            rc, out, err = img.run([img.dmg['OS.dmg'], img.dmg['SystemOS.dmg'],
                                    img.dmg['AppOS.dmg'], img.out])
            check('happy path exits 0', rc == 0, f'rc={rc} err={err!r}')
            check('happy path reports the image ready',
                  out.strip().splitlines()[-1] == f'image ready: {img.out}',
                  f'out={out.strip()!r}')
            check('mkiosroot gets (OS, SystemOS, AppOS, OUT, 15G default)',
                  img.argv_of('mkiosroot.sh') == [img.dmg['OS.dmg'],
                                                  img.dmg['SystemOS.dmg'],
                                                  img.dmg['AppOS.dmg'],
                                                  img.out, '15G'],
                  f'calls={img.call_lines()!r}')
            check('call order: realpath x3, mkiosroot, mkdir, fsck, mount, '
                  'python3 x2, umount, fsck',
                  img.names() == ['realpath', 'realpath', 'realpath',
                                  'mkiosroot.sh', 'mkdir', 'fsck.hfsplus',
                                  'mount', 'python3', 'python3', 'umount',
                                  'fsck.hfsplus'],
                  f'names={img.names()!r}')
            check('mkdir -p /mnt/iosroot',
                  img.argv_of('mkdir') == ['-p', '/mnt/iosroot'],
                  f'calls={img.call_lines()!r}')
            check('mount is a loop hfsplus mount of the image',
                  img.argv_of('mount') == ['-t', 'hfsplus', '-o', 'loop,force',
                                           img.out, '/mnt/iosroot'],
                  f'calls={img.call_lines()!r}')
            check('root-tweaks runs over the mount point',
                  img.argv_of('python3', 0)
                  == [os.path.join(img.dir, 'sweet-root-tweaks.py'),
                      '/mnt/iosroot'],
                  f'calls={img.call_lines()!r}')
            check('DSC patch runs over the dyld cache dir',
                  img.argv_of('python3', 1)
                  == [os.path.join(img.dir, 'patch-ios-dsc.py'),
                      '/mnt/iosroot/System/Library/Caches/com.apple.dyld'],
                  f'calls={img.call_lines()!r}')
            check('fsck runs on the image before and after the mount',
                  [c for c in img.call_lines() if c.startswith('fsck.hfsplus')]
                  == [f"fsck.hfsplus ['-fy', '{img.out}']",
                      f"fsck.hfsplus ['-fy', '{img.out}']"],
                  f'calls={img.call_lines()!r}')
            check('umount runs exactly once on the happy path',
                  img.names().count('umount') == 1,
                  f'names={img.names()!r}')

            # 4. an explicit SIZE is passed through untouched
            img2 = FakeImage(os.path.join(tmp, 't2'))
            rc, out, err = img2.run([img2.dmg['OS.dmg'],
                                     img2.dmg['SystemOS.dmg'],
                                     img2.dmg['AppOS.dmg'], img2.out, '20G'])
            check('explicit SIZE 20G reaches mkiosroot',
                  rc == 0 and img2.argv_of('mkiosroot.sh')[-1] == '20G',
                  f'rc={rc} calls={img2.call_lines()!r}')

            # 5. relative dmg paths are resolved to absolute before mkiosroot
            img3 = FakeImage(os.path.join(tmp, 't3'))
            rc, out, err = img3.run(['OS.dmg', 'SystemOS.dmg', 'AppOS.dmg',
                                     'out.img'], cwd=img3.dir)
            check('relative dmg paths arrive absolute at mkiosroot',
                  rc == 0
                  and img3.argv_of('mkiosroot.sh')[:3]
                  == [os.path.join(img3.dir, 'OS.dmg'),
                      os.path.join(img3.dir, 'SystemOS.dmg'),
                      os.path.join(img3.dir, 'AppOS.dmg')],
                  f'rc={rc} calls={img3.call_lines()!r}')

            # 6. a failing mkiosroot stops the run before the mount
            img4 = FakeImage(os.path.join(tmp, 't4'), mkiosroot_rc='1')
            rc, out, err = img4.run([img4.dmg['OS.dmg'],
                                     img4.dmg['SystemOS.dmg'],
                                     img4.dmg['AppOS.dmg'], img4.out])
            check('failing mkiosroot exits nonzero before mkdir/mount',
                  rc != 0 and img4.names() == ['realpath', 'realpath',
                                               'realpath', 'mkiosroot.sh'],
                  f'rc={rc} names={img4.names()!r}')

            # 7. a failing realpath stops the run before mkiosroot
            img5 = FakeImage(os.path.join(tmp, 't5'), fail='realpath')
            rc, out, err = img5.run([img5.dmg['OS.dmg'],
                                     img5.dmg['SystemOS.dmg'],
                                     img5.dmg['AppOS.dmg'], img5.out])
            check('failing realpath exits nonzero with no mkiosroot call',
                  rc != 0 and 'mkiosroot.sh' not in img5.names(),
                  f'rc={rc} names={img5.names()!r}')

            # 8. a failing mount stops the run before the Python steps,
            # and the trap still unmounts
            img6 = FakeImage(os.path.join(tmp, 't6'), fail='mount')
            rc, out, err = img6.run([img6.dmg['OS.dmg'],
                                     img6.dmg['SystemOS.dmg'],
                                     img6.dmg['AppOS.dmg'], img6.out])
            check('failing mount exits nonzero, no python3, no umount '
                  '(nothing mounted: the trap is armed only after mount)',
                  rc != 0 and 'python3' not in img6.names()
                  and 'umount' not in img6.names(),
                  f'rc={rc} names={img6.names()!r}')

            # 9. a failing root-tweaks step never reaches the DSC patch,
            # and the trap still unmounts without a second fsck
            img7 = FakeImage(os.path.join(tmp, 't7'), fail='root-tweaks')
            rc, out, err = img7.run([img7.dmg['OS.dmg'],
                                     img7.dmg['SystemOS.dmg'],
                                     img7.dmg['AppOS.dmg'], img7.out])
            check('failing root-tweaks exits nonzero, no DSC patch, '
                  'trap umounts, no second fsck',
                  rc != 0 and img7.names().count('python3') == 1
                  and img7.names().count('umount') == 1
                  and img7.names().count('fsck.hfsplus') == 1,
                  f'rc={rc} names={img7.names()!r}')

            # 10. a failing DSC patch never reaches the second fsck,
            # and the trap still unmounts
            img8 = FakeImage(os.path.join(tmp, 't8'), fail='dsc')
            rc, out, err = img8.run([img8.dmg['OS.dmg'],
                                     img8.dmg['SystemOS.dmg'],
                                     img8.dmg['AppOS.dmg'], img8.out])
            check('failing DSC patch exits nonzero, trap umounts, '
                  'no second fsck',
                  rc != 0 and img8.names().count('python3') == 2
                  and img8.names().count('umount') == 1
                  and img8.names().count('fsck.hfsplus') == 1,
                  f'rc={rc} names={img8.names()!r}')

            # 11. a failing fsck is tolerated on both calls
            img9 = FakeImage(os.path.join(tmp, 't9'), fsck_rc='1')
            rc, out, err = img9.run([img9.dmg['OS.dmg'],
                                     img9.dmg['SystemOS.dmg'],
                                     img9.dmg['AppOS.dmg'], img9.out])
            check('failing fsck (rc 1) still exits 0 on both calls',
                  rc == 0 and img9.names().count('fsck.hfsplus') == 2,
                  f'rc={rc} names={img9.names()!r}')

            # 12. a failing umount on the success path still exits nonzero
            # (and the still-armed trap runs it a second time)
            img10 = FakeImage(os.path.join(tmp, 't10'), fail='umount')
            rc, out, err = img10.run([img10.dmg['OS.dmg'],
                                      img10.dmg['SystemOS.dmg'],
                                      img10.dmg['AppOS.dmg'], img10.out])
            check('failing umount exits nonzero and the trap re-runs it',
                  rc != 0 and img10.names().count('umount') == 2,
                  f'rc={rc} names={img10.names()!r}')

            # 13. a path with a space survives every call intact
            spacedir = os.path.join(tmp, 'dir with space')
            os.makedirs(spacedir)
            img11 = FakeImage(os.path.join(tmp, 't11'))
            spaced_out = os.path.join(spacedir, 'my image.img')
            rc, out, err = img11.run([img11.dmg['OS.dmg'],
                                      img11.dmg['SystemOS.dmg'],
                                      img11.dmg['AppOS.dmg'], spaced_out])
            check('output path with a space works end to end',
                  rc == 0
                  and img11.argv_of('mkiosroot.sh')[3] == spaced_out
                  and img11.argv_of('mount')[4] == spaced_out
                  and out.strip().splitlines()[-1]
                  == f'image ready: {spaced_out}',
                  f'rc={rc} calls={img11.call_lines()!r}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
