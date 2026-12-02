#!/usr/bin/env python3
"""Tests for tools/mkiosroot.sh (W6, PLAN-V2 section 6).

mkiosroot.sh builds the SWEET iOS root image from the three IPSW dmgs:
it mounts them through apfs-fuse, formats an HFS+ volume and rsyncs the
root filesystem plus its cryptexes into it, then installs the SWEET
additions (the mgprobe boot job, the dyld-cache hard link, the system
keybag). Until now it had no committed suite at all: it only ever ran
on the author's host and in CI, as root, with loop mounts and FUSE.

Only the argument guards are pinned here. Everything past them needs
apfs-fuse, mkfs.hfsplus, sudo and loop mounts, so it stays the job of
rootfs.yml and local runs. These checks pin the rules that matter:

  * the usage: fewer than four arguments exits 2 with a usage line
    naming the four inputs, instead of dying on the first unbound $1
    under `set -u`;
  * the inputs: a missing OS, SystemOS or AppOS dmg exits 2 naming
    the file and its role, instead of dying inside realpath with no
    role named;
  * the order: a missing dmg beats an existing OUT file, so the
    caller hears about the missing input, not the overwrite refusal;
  * the output: an existing OUT file exits 1 refusing to overwrite;
  * the size: a bad SIZE exits 2 naming it, instead of dying at
    truncate after three mounts;
  * the guards pass: valid arguments get past every guard and fail
    downstream (no apfs-fuse here), with no guard message on stderr.

Run: python3 tools/test_sweet_mkiosroot.py
Exit status is 0 when every check passes. No guest, no image, no
mount, no sudo: the script under test is a byte-identical copy run
against dummy dmg files in a temp dir. The tool itself needs loop
mounts and hfsplus, so only the guards are pinned here; the suite
runs in host-tools.yml on ubuntu-latest and in the Windows sweep in
host-tools-windows.yml, where it must not depend on bash opening an
absolute Windows path (see run_script).
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'mkiosroot.sh')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}'
          + (f'  [{detail}]' if detail else ''))


def run_script(script, args, cwd):
    """Run the script with stdin closed (sudo must never prompt).

    The script is run by its bare name from its own directory: on
    Windows, bash cannot be relied on to open a script handed to it
    as an absolute drive-letter path - the Windows sweep showed all
    eleven guard checks failing that way (run 46969104436, still
    failing after Git's bash was put first on PATH), while the same
    invocation works when the script is named relatively. The caller
    already runs with cwd set to the script's directory, so the bare
    name resolves there on every platform; the dmg arguments stay
    absolute, which the script's own file tests handle.
    """
    try:
        proc = subprocess.run(
            ['bash', os.path.basename(script)] + args, cwd=cwd,
            stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=30)
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return 'TIMEOUT', '', 'timed out after 30s'


def main():
    with tempfile.TemporaryDirectory() as tmp:
        case = os.path.join(tmp, 'case')
        os.makedirs(case)
        # The copy under test must be the real script, byte for byte.
        with open(TOOL, 'rb') as f:
            real = f.read()
        script = os.path.join(case, 'mkiosroot.sh')
        with open(script, 'wb') as f:
            f.write(real)
        os.chmod(script, 0o755)
        check('script under test is byte-identical to tools/mkiosroot.sh',
              real == open(script, 'rb').read())

        os_dmg = os.path.join(case, 'OS.dmg')
        sys_dmg = os.path.join(case, 'SystemOS.dmg')
        app_dmg = os.path.join(case, 'AppOS.dmg')
        for path in (os_dmg, sys_dmg, app_dmg):
            with open(path, 'wb') as f:
                f.write(b'fake dmg')
        out = os.path.join(case, 'rootfs.img')
        good = [os_dmg, sys_dmg, app_dmg, out]

        rc, out_txt, err = run_script(script, [], case)
        check('no arguments exits 2 with a usage line naming the inputs',
              rc == 2 and 'OS.dmg SYSTEMOS.dmg APPOS.dmg OUT.img' in out_txt,
              f'rc={rc}')

        rc, _, _ = run_script(script, [os_dmg], case)
        check('one argument exits 2', rc == 2, f'rc={rc}')

        rc, _, _ = run_script(script, [os_dmg, sys_dmg], case)
        check('two arguments exit 2', rc == 2, f'rc={rc}')

        rc, _, _ = run_script(script, [os_dmg, sys_dmg, app_dmg], case)
        check('three arguments exit 2', rc == 2, f'rc={rc}')

        missing = os.path.join(case, 'gone-OS.dmg')
        rc, _, err = run_script(script, [missing, sys_dmg, app_dmg, out], case)
        check('missing OS dmg exits 2 naming the file and its role',
              rc == 2 and 'OS image not found' in err
              and 'gone-OS.dmg' in err, f'rc={rc}')

        missing = os.path.join(case, 'gone-SystemOS.dmg')
        rc, _, err = run_script(script, [os_dmg, missing, app_dmg, out], case)
        check('missing SystemOS dmg exits 2 naming the file and its role',
              rc == 2 and 'SystemOS image not found' in err
              and 'gone-SystemOS.dmg' in err, f'rc={rc}')

        missing = os.path.join(case, 'gone-AppOS.dmg')
        rc, _, err = run_script(script, [os_dmg, sys_dmg, missing, out], case)
        check('missing AppOS dmg exits 2 naming the file and its role',
              rc == 2 and 'AppOS image not found' in err
              and 'gone-AppOS.dmg' in err, f'rc={rc}')

        with open(out, 'wb') as f:
            f.write(b'previous image')
        missing = os.path.join(case, 'gone-OS.dmg')
        rc, _, err = run_script(script, [missing, sys_dmg, app_dmg, out], case)
        check('a missing dmg beats an existing OUT file',
              rc == 2 and 'OS image not found' in err
              and 'refusing to overwrite' not in err, f'rc={rc}')

        rc, _, err = run_script(script, good, case)
        check('an existing OUT file exits 1 refusing to overwrite',
              rc == 1 and 'refusing to overwrite' in err, f'rc={rc}')
        os.unlink(out)

        rc, _, err = run_script(script, good + ['abc'], case)
        check('a bad SIZE exits 2 naming it',
              rc == 2 and 'bad size' in err and 'abc' in err, f'rc={rc}')

        rc, _, err = run_script(script, good + ['16X'], case)
        check('a SIZE with an unknown unit exits 2',
              rc == 2 and 'bad size' in err and '16X' in err, f'rc={rc}')

        rc, _, err = run_script(script, good + ['16G'], case)
        check('valid arguments get past the guards and fail downstream',
              rc != 0 and rc != 2 and 'mkiosroot: ' not in err,
              f'rc={rc}')

    failed = [name for name, ok in results if not ok]
    print(f'\n{len(results) - len(failed)}/{len(results)} checks passed')
    if failed:
        print('FAILED:', ', '.join(failed))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
