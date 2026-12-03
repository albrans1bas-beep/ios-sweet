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
host-tools-windows.yml. On Windows the suite resolves bash itself
(see find_bash): a bare 'bash' reaches the WSL launcher in System32
(CreateProcess searches System32 before PATH) and the script never
runs at all - the sweep showed every guard check failing with rc=1
and no output, for both an absolute script path and the bare name
(runs 46969104436, 46971060100, 46971790701), while the usbnet suite
calling 'sh' works, because Git's sh.exe is not in System32.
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


def find_bash(path=None):
    """First bash on PATH that is not the WSL launcher.

    A bare 'bash' under Python's subprocess on Windows resolves
    through CreateProcess, which looks in System32 BEFORE PATH - so
    it finds C:\\Windows\\System32\\bash.exe, the WSL launcher,
    instead of Git's bash. The launcher never runs the script: the
    Windows sweep showed every guard check failing with rc=1 and no
    output at all, whether the script was named by absolute path or
    by bare name (runs 46969104436, 46971060100, 46971790701). The
    sweep puts Git's bin first on PATH, so scanning PATH in order and
    skipping any System32 directory lands on Git's bash. On POSIX a
    candidate must also be executable: a stray non-executable file named
    bash earlier on PATH used to win and then died with PermissionError
    before any guard check ran (issue #19). Returns the full path, or
    None when no usable bash is on PATH.
    """
    if path is None:
        path = os.environ.get('PATH', '')
    names = ('bash.exe', 'bash') if os.name == 'nt' else ('bash',)
    for directory in path.split(os.pathsep):
        if not directory:
            continue
        # The WSL launcher lives in System32. Skip it on every
        # platform: no real PATH on Linux has a System32 entry, and
        # skipping it there keeps this check identical everywhere.
        if 'system32' in directory.lower():
            continue
        for name in names:
            candidate = os.path.join(directory, name)
            if not os.path.isfile(candidate):
                continue
            # POSIX only: skip a candidate that cannot be executed.
            # On Windows executability is by extension, so isfile is
            # enough there and a chmod-style check would be meaningless.
            if os.name != 'nt' and not os.access(candidate, os.X_OK):
                continue
            return candidate
    return None


def detail(rc, err):
    """Check detail: the exit code plus the script's first stderr line.

    The suite used to print only the rc, so two Windows sweeps failed
    every guard check with rc=1 and nobody could see why - the
    script's stderr (a launcher error, or a guard message) was
    swallowed. A failing check now names what the script said.
    """
    first = err.strip().splitlines()[0][:160] if err.strip() else ''
    return f'rc={rc}' + (f' err={first}' if first else '')


def run_script(script, args, cwd):
    """Run the script with stdin closed (sudo must never prompt).

    The script is run by its bare name from its own directory (the
    caller already runs with cwd set to the script's directory, so
    the bare name resolves there on every platform) with the bash
    find_bash() resolves - Git's bash on Windows, never the WSL
    launcher in System32 (see find_bash). The dmg arguments stay
    absolute, which the script's own file tests handle.
    """
    bash = find_bash() or 'bash'
    try:
        proc = subprocess.run(
            [bash, os.path.basename(script)] + args, encoding='utf-8', errors='replace', cwd=cwd,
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

        # Bash resolution on a real POSIX host (issue #19): a non-executable file
        # named bash earlier on PATH must lose to an executable one later. This has
        # to run where chmod means something - on Windows every file is executable
        # by extension, so os.access(X_OK) is True for a 0644 file and the branch
        # cannot be exercised at all. The check is therefore POSIX-only and the
        # Windows run reports it as a named skip, not a pass.
        if os.name == 'posix':
            a = os.path.join(tmp, 'nonexec')
            b = os.path.join(tmp, 'exec')
            os.makedirs(a)
            os.makedirs(b)
            stub = os.path.join(a, 'bash')
            with open(stub, 'w') as f:
                f.write('#!/bin/sh' + chr(10))
            os.chmod(stub, 0o644)
            good = os.path.join(b, 'bash')
            with open(good, 'w') as f:
                f.write('#!/bin/sh' + chr(10))
            os.chmod(good, 0o755)
            found = find_bash(a + os.pathsep + b)
            check('a non-executable bash on PATH loses to an executable one',
                  found == good, f'chose {found!r}')
        else:
            print('SKIP - a non-executable bash on PATH loses to an executable one'
                  '  [needs POSIX chmod; os.access(X_OK) is always true on Windows]')

        # Bash resolution (see find_bash): pin it with a fake PATH
        # before any guard check runs the script. A System32 dir
        # holding a bash must lose to a later Git-style dir, and with
        # only the System32 bash present the resolver must say None
        # instead of handing back the WSL launcher.
        fakebin = os.path.join(tmp, 'fakebin')
        sys32 = os.path.join(fakebin, 'System32')
        gitbin = os.path.join(fakebin, 'Git', 'bin')
        for d in (sys32, gitbin):
            os.makedirs(d)
            for name in ('bash', 'bash.exe'):
                fake = os.path.join(d, name)
                with open(fake, 'w') as f:
                    f.write('fake bash')
                # The resolver requires an executable candidate on
                # POSIX (issue #19), so the fakes must be executable
                # or they would be skipped and these checks would fail.
                os.chmod(fake, 0o755)
        want = os.path.join(gitbin,
                            'bash.exe' if os.name == 'nt' else 'bash')
        check('bash resolution skips a System32 bash for a later one',
              find_bash(os.pathsep.join([sys32, gitbin])) == want)
        check('bash resolution says None with only a System32 bash',
              find_bash(sys32) is None)
        if os.name != 'nt':
            # A non-executable bash earlier on PATH must lose to a
            # working one later on PATH (issue #19): a stray chmod
            # 644 file named bash used to win and then died with
            # PermissionError before any guard check ran.
            deadbin = os.path.join(fakebin, 'dead')
            os.makedirs(deadbin)
            dead = os.path.join(deadbin, 'bash')
            with open(dead, 'w') as f:
                f.write('not executable')
            os.chmod(dead, 0o644)
            check('bash resolution skips a non-executable bash for a later one',
                  find_bash(os.pathsep.join([deadbin, gitbin])) == want)
            check('bash resolution says None with only a non-executable bash',
                  find_bash(deadbin) is None)
        check('bash resolution finds a real bash on this host',
              find_bash() is not None
              and os.path.basename(find_bash()).startswith('bash'))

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
              detail(rc, err))

        rc, _, err = run_script(script, [os_dmg], case)
        check('one argument exits 2', rc == 2, detail(rc, err))

        rc, _, err = run_script(script, [os_dmg, sys_dmg], case)
        check('two arguments exit 2', rc == 2, detail(rc, err))

        rc, _, err = run_script(script, [os_dmg, sys_dmg, app_dmg], case)
        check('three arguments exit 2', rc == 2, detail(rc, err))

        missing = os.path.join(case, 'gone-OS.dmg')
        rc, _, err = run_script(script, [missing, sys_dmg, app_dmg, out], case)
        check('missing OS dmg exits 2 naming the file and its role',
              rc == 2 and 'OS image not found' in err
              and 'gone-OS.dmg' in err, detail(rc, err))

        missing = os.path.join(case, 'gone-SystemOS.dmg')
        rc, _, err = run_script(script, [os_dmg, missing, app_dmg, out], case)
        check('missing SystemOS dmg exits 2 naming the file and its role',
              rc == 2 and 'SystemOS image not found' in err
              and 'gone-SystemOS.dmg' in err, detail(rc, err))

        missing = os.path.join(case, 'gone-AppOS.dmg')
        rc, _, err = run_script(script, [os_dmg, sys_dmg, missing, out], case)
        check('missing AppOS dmg exits 2 naming the file and its role',
              rc == 2 and 'AppOS image not found' in err
              and 'gone-AppOS.dmg' in err, detail(rc, err))

        with open(out, 'wb') as f:
            f.write(b'previous image')
        missing = os.path.join(case, 'gone-OS.dmg')
        rc, _, err = run_script(script, [missing, sys_dmg, app_dmg, out], case)
        check('a missing dmg beats an existing OUT file',
              rc == 2 and 'OS image not found' in err
              and 'refusing to overwrite' not in err, detail(rc, err))

        rc, _, err = run_script(script, good, case)
        check('an existing OUT file exits 1 refusing to overwrite',
              rc == 1 and 'refusing to overwrite' in err, detail(rc, err))
        os.unlink(out)

        rc, _, err = run_script(script, good + ['abc'], case)
        check('a bad SIZE exits 2 naming it',
              rc == 2 and 'bad size' in err and 'abc' in err, detail(rc, err))

        rc, _, err = run_script(script, good + ['16X'], case)
        check('a SIZE with an unknown unit exits 2',
              rc == 2 and 'bad size' in err and '16X' in err, detail(rc, err))

        rc, _, err = run_script(script, good + ['16G'], case)
        check('valid arguments get past the guards and fail downstream',
              rc != 0 and rc != 2 and 'mkiosroot: ' not in err,
              detail(rc, err))

    failed = [name for name, ok in results if not ok]
    print(f'\n{len(results) - len(failed)}/{len(results)} checks passed')
    if failed:
        print('FAILED:', ', '.join(failed))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
