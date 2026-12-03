#!/usr/bin/env python3
"""Test qemu-sweet.py --settings against a stubbed QEMU.

The stub QEMU records its argv and exits at once; the launcher then
reports 'qemu_exited' (exit 1), which is the expected outcome here —
what we check is the command line it built, not a boot.

The stub is a shebang script, which Windows cannot execute through the
launcher's native CreateProcess (WinError 193) — the same harness
limitation test_sweet_m0_gate.py probes for (issue #9). The stub half
is probed first and skipped with a SKIP line where the fake cannot
start; the settings-file and missing-qemu-img checks still run
everywhere, and the suite stays green on the Windows sweep instead of
failing every argv check on an empty recording. The probe is pinned by
two checks of its own, so a probe that cannot fail cannot ship.
"""
import json
import os
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LAUNCHER = os.path.join(HERE, 'qemu-sweet.py')
FAKE_QEMU = os.path.join(HERE, 'fake-qemu')

CHECKS = []


def check(name, cond, extra=''):
    CHECKS.append((name, bool(cond), extra))
    print(('PASS' if cond else 'FAIL'), name, extra if not cond else '')


def make_payload(path):
    """Minimal SWEETXNU v1 payload: no segments, 1 GiB mem_size."""
    virt_base, phys_base = 0x100000000, 0xB0000000
    payload = bytearray(0x2A8)
    payload[0:8] = b'SWEETXNU'
    struct.pack_into('<II', payload, 8, 1, 0)  # ver, nsegs
    struct.pack_into('<7Q', payload, 0x10, virt_base, 0x100000000,
                     0, 0, 0x100080000, phys_base, 0x40000000)
    open(path, 'wb').write(bytes(payload))


def run(payload, outdir, argv, env_extra=None):
    env = dict(os.environ)
    env['QEMU_SYSTEM_AARCH64'] = FAKE_QEMU
    if env_extra:
        env.update(env_extra)
    r = subprocess.run([sys.executable, LAUNCHER, payload, outdir] + argv,
                       encoding='utf-8', errors='replace', capture_output=True, text=True, env=env)
    argv_file = os.path.join(os.path.dirname(FAKE_QEMU), 'fake-qemu.argv')
    recorded = open(argv_file).read() if os.path.exists(argv_file) else ''
    if os.path.exists(argv_file):
        os.unlink(argv_file)
    result = {}
    result_path = os.path.join(outdir, 'result.json')
    if os.path.exists(result_path):
        result = json.load(open(result_path))
    return r, recorded, result


def _probe_runs(exe, env):
    """True when the program at exe starts and exits 0 here.

    The probe is how the stub half decides whether to run: the fake
    QEMU is a shebang script, and on Windows the launcher's native
    CreateProcess cannot start it at all (WinError 193), so probing
    once keeps the suite from failing every argv check for a harness
    limitation. stdin is closed: a bare interpreter with no script
    would otherwise wait on it.
    """
    try:
        r = subprocess.run([exe], encoding='utf-8', errors='replace',
                           stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, env=env, timeout=10)
    except OSError:
        return False
    return r.returncode == 0


def main():
    global FAKE_QEMU
    tmp = tempfile.mkdtemp(prefix='sweet-settings-test-')
    # Fake QEMU: record argv, exit at once. It lives in the temp dir,
    # so the suite never writes into the tools/ checkout.
    FAKE_QEMU = os.path.join(tmp, 'fake-qemu')
    with open(FAKE_QEMU, 'w') as f:
        f.write('#!/bin/sh\necho "$@" > "$(dirname "$0")/fake-qemu.argv"\nexit 0\n')
    os.chmod(FAKE_QEMU, 0o755)

    payload = os.path.join(tmp, 'payload.bin')
    make_payload(payload)

    # The probe must bite both ways: a program that starts is runnable
    # and a missing one is not (the Windows case, where the shebang fake
    # cannot start at all).
    check('probe: an executable program is detected as runnable',
          _probe_runs(sys.executable, dict(os.environ)))
    check('probe: a missing program is detected as unrunnable',
          not _probe_runs(os.path.join(HERE, 'no-such-program'),
                          dict(os.environ)))
    qemu_env = dict(os.environ)
    qemu_env['QEMU_SYSTEM_AARCH64'] = FAKE_QEMU
    qemu_runs = _probe_runs(FAKE_QEMU, qemu_env)
    # The probe runs the fake once with no arguments, which leaves an
    # empty recording behind; clear it so the first real run reads only
    # its own argv.
    argv_file = os.path.join(os.path.dirname(FAKE_QEMU), 'fake-qemu.argv')
    if os.path.exists(argv_file):
        os.unlink(argv_file)

    if not qemu_runs:
        print('SKIP - defaults/settings/override/partial checks: the fake '
              'QEMU cannot start on this host (shebang script, no native '
              'executable)')
    else:
        # 1. No --settings: built-in defaults, unchanged behaviour.
        r, argv, result = run(payload, os.path.join(tmp, 'o1'), ['--secs', '1'])
        check('defaults: exit 1 (stub qemu exited early)', r.returncode == 1, f'got {r.returncode}: {r.stderr[-200:]}')
        check('defaults: -smp 1', '-smp 1' in argv, argv)
        check('defaults: tb-size clamped to 2048 on x86-64', 'tcg,tb-size=2048' in argv, argv)
        check('defaults: -cpu cortex-a76', '-cpu cortex-a76' in argv, argv)
        check('defaults: -nographic', '-nographic' in argv, argv)
        check('defaults: -m 4G', '-m 4G' in argv, argv)
        check('defaults: tablet+keyboard attached', 'virtio-tablet-device' in argv and 'virtio-keyboard-device' in argv, argv)
        check('defaults: no virtio-gpu', 'virtio-gpu-pci' not in argv, argv)
        check('defaults: no settings block in result.json', 'settings' not in result, json.dumps(result))

        # 2. --settings: every mapped key lands in the QEMU command line.
        settings = {'smp': 2, 'panel': '750x1334', 'tb_size': 1024,
                    'cpu': 'cortex-a55', 'input': 'tablet',
                    'display': 'egl-headless', 'gpu': True, 'ram_gib': 8}
        sfile = os.path.join(tmp, 'settings.json')
        json.dump(settings, open(sfile, 'w'))
        r, argv, result = run(payload, os.path.join(tmp, 'o2'),
                              ['--secs', '1', '--settings', sfile])
        check('settings: exit 1 (stub qemu exited early)', r.returncode == 1, f'got {r.returncode}: {r.stderr[-200:]}')
        check('settings: -smp 2', '-smp 2' in argv, argv)
        check('settings: tb-size=1024', 'tcg,tb-size=1024' in argv, argv)
        check('settings: -cpu cortex-a55', '-cpu cortex-a55' in argv, argv)
        check('settings: -display egl-headless', '-display egl-headless' in argv, argv)
        check('settings: virtio-gpu attached', 'virtio-gpu-pci,id=sweetgpu' in argv, argv)
        check('settings: tablet only (no keyboard)', 'virtio-tablet-device' in argv and 'virtio-keyboard-device' not in argv, argv)
        check('settings: -m 8G (ram_gib floor)', '-m 8G' in argv, argv)
        check('settings: panel line on stdout', 'panel 750x1334 stride 3000' in r.stdout, r.stdout)
        check('settings: settings line on stderr', f'settings: {sfile}' in r.stderr, r.stderr)
        check('settings: result.json block', result.get('settings', {}).get('smp') == 2
              and result['settings']['panel'] == '750x1334'
              and result['settings']['ram_gib'] == 8, json.dumps(result))

        # 3. Explicit flags win over the file.
        r, argv, result = run(payload, os.path.join(tmp, 'o3'),
                              ['--secs', '1', '--settings', sfile,
                               '--smp', '4', '--panel', '563x1218'])
        check('override: -smp 4 wins over settings smp=2', '-smp 4' in argv, argv)
        check('override: result panel 563x1218', result.get('settings', {}).get('panel') == '563x1218', json.dumps(result))
        check('override: other settings still apply', 'tcg,tb-size=1024' in argv, argv)

        # 4. Partial file: omitted keys fall back to built-in defaults.
        partial = os.path.join(tmp, 'partial.json')
        json.dump({'smp': 3}, open(partial, 'w'))
        r, argv, result = run(payload, os.path.join(tmp, 'o4'),
                              ['--secs', '1', '--settings', partial])
        check('partial: -smp 3', '-smp 3' in argv, argv)
        check('partial: tb-size default 2048 (clamped)', 'tcg,tb-size=2048' in argv, argv)
        check('partial: display default sdl', '-display sdl' in argv, argv)

    # 5. Missing / bad settings files are refused, never silently defaulted.
    r, _, _ = run(payload, os.path.join(tmp, 'o5'),
                  ['--secs', '1', '--settings', os.path.join(tmp, 'nope.json')])
    check('missing file: exit 2', r.returncode == 2, f'got {r.returncode}')
    check('missing file: names the file', 'no such file' in r.stderr, r.stderr)
    bad = os.path.join(tmp, 'bad.json')
    open(bad, 'w').write('{not json')
    r, _, _ = run(payload, os.path.join(tmp, 'o6'), ['--secs', '1', '--settings', bad])
    check('bad JSON: nonzero exit', r.returncode != 0, f'got {r.returncode}')
    unknown = os.path.join(tmp, 'unknown.json')
    json.dump({'smp': 2, 'nope': 1}, open(unknown, 'w'))
    r, _, _ = run(payload, os.path.join(tmp, 'o7'), ['--secs', '1', '--settings', unknown])
    check('unknown key: nonzero exit', r.returncode != 0, f'got {r.returncode}')
    oor = os.path.join(tmp, 'oor.json')
    json.dump({'smp': 99}, open(oor, 'w'))
    r, _, _ = run(payload, os.path.join(tmp, 'o8'), ['--secs', '1', '--settings', oor])
    check('out-of-range smp: nonzero exit', r.returncode != 0, f'got {r.returncode}')

    # 6. --overlay needs qemu-img: a missing one fails with one line,
    # not a traceback (issue #1, run 46860894597 died with a
    # FileNotFoundError from the 'qemu-img create' call because
    # qemu-utils was installed after the smoke step).
    disk = os.path.join(tmp, 'disk.img')
    open(disk, 'wb').write(b'\0' * (1 << 20))
    # PATH with only this temp dir: no qemu-img anywhere to find.
    r, _, _ = run(payload, os.path.join(tmp, 'o9'),
                  ['--secs', '1', '--disk', disk, '--overlay'],
                  env_extra={'PATH': tmp})
    check('missing qemu-img: exit 1', r.returncode == 1, f'got {r.returncode}')
    check('missing qemu-img: one-line error names qemu-img',
          'qemu-sweet: --overlay needs qemu-img' in r.stderr, r.stderr[-300:])
    check('missing qemu-img: no traceback', 'Traceback' not in r.stderr, r.stderr[-300:])
    # Fake qemu-img present: the preflight passes, the overlay is
    # created through it, and the launcher proceeds to QEMU.
    fake_img = os.path.join(tmp, 'qemu-img')
    with open(fake_img, 'w') as f:
        f.write('#!/bin/sh\necho "$@" >> "$(dirname "$0")/fake-qemu-img.argv"\n'
                'if [ "$1" = "--version" ]; then echo "qemu-img version 9.0.0"; fi\nexit 0\n')
    os.chmod(fake_img, 0o755)
    img_argv_file = os.path.join(tmp, 'fake-qemu-img.argv')
    img_runs = _probe_runs(fake_img, dict(os.environ))
    # The probe appends one empty call to the log; clear it so the
    # checks below read only the launcher's own calls.
    if os.path.exists(img_argv_file):
        os.unlink(img_argv_file)
    if not img_runs or not qemu_runs:
        print('SKIP - qemu-img present checks: the fake '
              + ('qemu-img' if not img_runs else 'QEMU')
              + ' cannot start on this host (shebang script, no native '
              'executable)')
    else:
        r, argv, _ = run(payload, os.path.join(tmp, 'o10'),
                         ['--secs', '1', '--disk', disk, '--overlay'],
                         env_extra={'PATH': tmp + os.pathsep + os.environ['PATH']})
        img_argv = open(img_argv_file).read() if os.path.exists(img_argv_file) else ''
        check('qemu-img present: exit 1 (stub qemu exited early)', r.returncode == 1, f'got {r.returncode}: {r.stderr[-200:]}')
        check('qemu-img present: preflight ran --version', '--version' in img_argv, img_argv)
        check('qemu-img present: overlay created via qemu-img', 'create' in img_argv, img_argv)
        check('qemu-img present: QEMU drive is the overlay', 'rootfs-overlay.qcow2' in argv, argv)
        check('qemu-img present: no traceback', 'Traceback' not in r.stderr, r.stderr[-300:])

    failed = [c for c in CHECKS if not c[1]]
    print(f'\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
