#!/usr/bin/env python3
"""Check that the QEMU device/chardev strings qemu-sweet.py builds are real.

Run 46870937857 died before the guest booted because the bridge chardev was
written as `-chardev tcp,...` and QEMU only knows a driver called `socket`:

    qemu-system-aarch64: -chardev tcp,id=sweetbridge,...: 'tcp' is not a valid
    char driver name
    qemu exited early: 1

A typo in a QEMU argument is invisible to every unit test that does not start
QEMU, so this test asks the binary itself: for each chardev/device spec it finds
in the tool, start a throwaway QEMU with `-S -display none` on a minimal machine
and fail if QEMU rejects the name.

It skips (exit 0, with a printed reason) when QEMU is not installed, so it is
safe in any CI.

Run: python tools/test_qemu_cmdline.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'qemu-sweet.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def find_qemu():
    for name in ('qemu-system-aarch64.exe', 'qemu-system-aarch64'):
        found = shutil.which(name)
        if found:
            return found
    if os.name == 'nt':
        for d in ('C:/Program Files/QEMU', 'C:/Program Files/qemu'):
            p = os.path.join(d, 'qemu-system-aarch64.exe')
            if os.path.isfile(p):
                return p
    return None


def chardev_specs(text):
    """Chardev driver names the tool can build.

    The tool assembles `-chardev` in pieces (the spec is built into a variable
    first), so match the spec literals themselves: `socket,id=sweetbridge,...`.
    """
    specs = set()
    for m in re.finditer(r"f?['\"]([a-z0-9_]+),id=", text):
        window = text[max(0, m.start() - 400):m.end() + 200]
        # Only chardevs: a -netdev literal looks the same ('user,id=n0,...').
        if '-chardev' in window or 'chardev' in window.lower():
            specs.add(m.group(1))
    return specs


def main():
    qemu = find_qemu()
    if not qemu:
        print('SKIP - qemu-system-aarch64 not installed; nothing to ask')
        return 0

    with open(TOOL, encoding='utf-8') as fh:
        text = fh.read()

    drivers = chardev_specs(text)
    check('the tool builds at least one chardev', bool(drivers), f'found {sorted(drivers)}')

    tmp = tempfile.mkdtemp()
    for driver in sorted(drivers):
        # A minimal machine is enough: QEMU validates the chardev driver name
        # while parsing its own arguments, before any guest exists.
        spec = f'{driver},id=probe,host=127.0.0.1,port=0,server=on,wait=off'
        cmd = [qemu, '-M', 'virt', '-display', 'none', '-S',
               '-chardev', spec, '-qmp', 'stdio']
        # QEMU keeps running when the arguments are good, so a timeout is the
        # PASS case: the driver name parsed and the machine started.
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=12,
                               cwd=tmp, input='')
            out = (r.stdout or '') + (r.stderr or '')
        except subprocess.TimeoutExpired as e:
            out = ((e.stdout or b'').decode('utf-8', 'replace') if isinstance(e.stdout, bytes)
                   else (e.stdout or '')) +                   ((e.stderr or b'').decode('utf-8', 'replace') if isinstance(e.stderr, bytes)
                   else (e.stderr or ''))
        bad = 'is not a valid char driver name' in out or 'not a valid char driver' in out
        check(f'chardev driver {driver!r} is accepted by QEMU', not bad,
              out.strip().splitlines()[0][:120] if bad else 'accepted')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
