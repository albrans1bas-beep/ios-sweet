#!/usr/bin/env python3
"""Tests for tools/qemu-sweet.py (the launcher: builds the QEMU command line).

The launcher is on the CI gate's critical path (rootfs.yml runs it with
--bridge in the QEMU smoke test), so the exact QEMU arguments it emits are
worth pinning. No real QEMU is needed: a fake `qemu-system-aarch64` on PATH
records its argv and exits at once, and the launcher reports the early exit
instead of hanging.

The regression that motivated this suite: the TCP-only bridge change (issue
#6) wrote `-chardev tcp,id=sweetbridge,...`, and QEMU has no `tcp` chardev
backend — rootfs run 46870937857 died in the smoke test with
"'tcp' is not a valid char driver name". The TCP listener is a `socket`
chardev; only the endpoint sweetctl connects to (`tcp:127.0.0.1:PORT` in
bridge.txt) is spelled `tcp:`.

The fake QEMU is a shebang script, so this suite is Linux-only by
construction (same as the rollback suite's fake qemu-img); the Windows job
runs its own named suites.

Checks:
 1. build_image accepts a minimal fake SWEETXNU payload;
 2. --bridge emits `-chardev socket,id=sweetbridge,host=127.0.0.1,port=...,server=on,wait=off`;
 3. no -chardev value in the recorded argv starts with `tcp,` (the exact
    QEMU refusal from run 46870937857);
 4. bridge.txt holds `tcp:127.0.0.1:PORT` and the port matches the chardev;
 5. the virtserialport device names chardev=sweetbridge, org.sweet.bridge;
 6. without --bridge there is no sweetbridge chardev/device and no bridge.txt;
 7. the monitor is a unix: QMP socket on Linux and mon.txt holds the bare
    unix path, not the QMP argument;
 8. --tb-size 4096 on x86-64 becomes `-accel tcg,tb-size=2048` (QEMU 11.1.3
    clamps the code-gen buffer to 2 GiB; docs/TCG-TUNING.md section 3);
 9. --tb-size 1024 stays 1024;
 10. the launcher reports the fake QEMU's early exit in result.json instead
     of hanging (exit code 1, status qemu_exited).
 11. without --net the launcher says the guest has no network device
     (issue #5) and result.json records network: none;
 12. with --net the usb-net device is attached, no notice is printed, and
     result.json records network: usb-net;
 13. a usb-net attached through --extra-args counts as a NIC too — the
     escape hatch is how the binding test itself is run, so it must not
     print a notice that is not true.

Run: python tools/test_sweet_qemu.py
"""
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'qemu-sweet.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_tool():
    spec = importlib.util.spec_from_file_location('qemu_sweet', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fake_payload():
    """A minimal SWEETXNU payload build_image() accepts (one segment)."""
    virt_base, entry_va = 0x1000000000, 0x1000001000
    adt_off, adt_size = 0x1000, 0x1000
    kernel_end, phys_base, mem_size = 0x1000100000, 0xB0000000, 0x100000000
    payload = bytearray(0x2000)
    struct.pack_into('<8sII', payload, 0, b'SWEETXNU', 1, 1)
    struct.pack_into('<7Q', payload, 0x10, virt_base, entry_va, adt_off,
                     adt_size, kernel_end, phys_base, mem_size)
    struct.pack_into('<4Q', payload, 0x2A8, virt_base, 0x2000, adt_off, adt_size)
    return bytes(payload)


FAKE_QEMU = '''#!/usr/bin/env python3
"""Record argv as JSON, exit at once (the launcher must cope)."""
import json, os, sys
log = os.environ['FAKE_QEMU_ARGV_LOG']
with open(log, 'a') as fh:
    fh.write(json.dumps(sys.argv) + '\\n')
sys.exit(0)
'''


class FakeQemu:
    """A qemu-system-aarch64 on PATH that records its argv and exits."""

    def __init__(self, tmp):
        self.bindir = os.path.join(tmp, 'bin')
        os.makedirs(self.bindir, exist_ok=True)
        self.log = os.path.join(tmp, 'argv.jsonl')
        path = os.path.join(self.bindir, 'qemu-system-aarch64')
        with open(path, 'w') as fh:
            fh.write(FAKE_QEMU)
        os.chmod(path, 0o755)
        self.env = dict(os.environ)
        self.env['PATH'] = self.bindir + os.pathsep + self.env.get('PATH', '')
        self.env['FAKE_QEMU_ARGV_LOG'] = self.log

    def argv(self):
        with open(self.log) as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        return json.loads(lines[-1]) if lines else []

    def chardevs(self, argv):
        out = []
        for i, a in enumerate(argv):
            if a == '-chardev' and i + 1 < len(argv):
                out.append(argv[i + 1])
        return out


def run_launcher(tmp, fake, extra, outname='out'):
    payload = os.path.join(tmp, 'payload.bin')
    with open(payload, 'wb') as fh:
        fh.write(fake_payload())
    outdir = os.path.join(tmp, outname)
    r = subprocess.run([sys.executable, TOOL, payload, outdir, '--secs', '1'] + extra,
                       capture_output=True, text=True, env=fake.env, timeout=60)
    return r, outdir


def main():
    mod = load_tool()

    # 1: the fixture itself is a payload build_image() accepts
    # (entry_pa is a physical address: entry_va + phys_base - virt_base)
    try:
        phys_base, img, ba_pa, entry_pa, virt_base = mod.build_image(fake_payload())
        ok = (phys_base == 0xB0000000 and entry_pa == 0xB0001000
              and ba_pa == 0xB0104000 and len(img) == 0x108000)
        detail = (f'phys_base={phys_base:#x} entry_pa={entry_pa:#x} '
                  f'ba_pa={ba_pa:#x} img={len(img)} bytes')
    except Exception as e:  # noqa: BLE001 - the check is the point
        ok, detail = False, f'{type(e).__name__}: {e}'
    check('build_image accepts a minimal fake SWEETXNU payload', ok, detail)

    with tempfile.TemporaryDirectory() as tmp:
        fake = FakeQemu(tmp)
        r, outdir = run_launcher(tmp, fake, ['--bridge'])
        argv = fake.argv()
        chardevs = fake.chardevs(argv)
        bridge = [c for c in chardevs if 'id=sweetbridge' in c]

        # 2: the regression — the bridge chardev must be a socket chardev
        ok = (len(bridge) == 1 and bridge[0].startswith('socket,id=sweetbridge,')
              and 'host=127.0.0.1,' in bridge[0]
              and ',server=on,wait=off' in bridge[0])
        check('--bridge emits a socket chardev, not a tcp one', ok,
              bridge[0] if bridge else f'chardevs={chardevs!r} rc={r.returncode}')

        # 3: nothing in the argv may repeat the run-46870937857 refusal
        bad = [c for c in chardevs if c.startswith('tcp,')]
        check('no -chardev value starts with tcp, (QEMU has no tcp backend)',
              not bad, f'bad={bad!r}')

        # 4: bridge.txt holds the tcp: endpoint on the chardev's port
        endpoint = ''
        try:
            endpoint = open(os.path.join(outdir, 'bridge.txt')).read().strip()
        except OSError as e:
            endpoint = f'<missing: {e}>'
        port = ''
        if bridge:
            for part in bridge[0].split(','):
                if part.startswith('port='):
                    port = part[5:]
        check('bridge.txt endpoint matches the chardev port',
              endpoint == f'tcp:127.0.0.1:{port}' and bool(port),
              f'endpoint={endpoint!r} port={port!r}')

        # 5: the virtserialport device hangs off that chardev
        devices = [argv[i + 1] for i, a in enumerate(argv)
                   if a == '-device' and i + 1 < len(argv)]
        ok = any(d.startswith('virtserialport,chardev=sweetbridge,')
                 and 'name=org.sweet.bridge' in d for d in devices)
        check('virtserialport uses chardev=sweetbridge, name=org.sweet.bridge',
              ok, f'devices={devices!r}')

        # 6: without --bridge, nothing sweetbridge-shaped appears
        # (its own outdir: the bridged run's bridge.txt must not leak in)
        r2, outdir2 = run_launcher(tmp, fake, [], 'out-nobridge')
        argv2 = fake.argv()
        check('without --bridge there is no sweetbridge chardev or device',
              not any('sweetbridge' in a for a in argv2),
              f'argv2 has {sum("sweetbridge" in a for a in argv2)} matches')
        check('without --bridge there is no bridge.txt',
              not os.path.exists(os.path.join(outdir2, 'bridge.txt')))

        # 7: the monitor is a unix: QMP socket on Linux (a -qmp value, not
        # a -chardev), and mon.txt holds the bare path, not the QMP argument
        qmp = [argv[i + 1] for i, a in enumerate(argv)
               if a == '-qmp' and i + 1 < len(argv)]
        mon_txt = ''
        try:
            mon_txt = open(os.path.join(outdir, 'mon.txt')).read().strip()
        except OSError:
            pass
        ok = (len(qmp) == 1 and qmp[0] == f'unix:{outdir}/mon.sock,server,nowait'
              and mon_txt == f'unix:{outdir}/mon.sock')
        check('monitor is a unix QMP socket; mon.txt holds the bare path',
              ok, f'qmp={qmp!r} mon.txt={mon_txt!r}')

        # 8 + 9: tb-size is clamped to 2048 on x86-64, honoured below it
        r3, _ = run_launcher(tmp, fake, ['--tb-size', '4096'], 'out-tb4096')
        argv3 = fake.argv()
        accel = [argv3[i + 1] for i, a in enumerate(argv3)
                 if a == '-accel' and i + 1 < len(argv3)]
        check('--tb-size 4096 becomes tcg,tb-size=2048 on x86-64',
              accel == ['tcg,tb-size=2048'], f'accel={accel!r}')
        r4, _ = run_launcher(tmp, fake, ['--tb-size', '1024'], 'out-tb1024')
        argv4 = fake.argv()
        accel4 = [argv4[i + 1] for i, a in enumerate(argv4)
                  if a == '-accel' and i + 1 < len(argv4)]
        check('--tb-size 1024 stays 1024', accel4 == ['tcg,tb-size=1024'],
              f'accel={accel4!r}')

        # 10: the early exit is reported, not hung on
        result = {}
        try:
            result = json.load(open(os.path.join(outdir, 'result.json')))
        except (OSError, ValueError):
            pass
        check('fake QEMU exit is reported as qemu_exited (exit code 1)',
              r.returncode == 1 and result.get('status') == 'qemu_exited'
              and result.get('qemu_returncode') == 0,
              f'rc={r.returncode} result={result!r}')

        # 11: without --net the launcher says the guest has no NIC
        # (issue #5: a blank Safari page must not read like a render bug)
        result2 = {}
        try:
            result2 = json.load(open(os.path.join(outdir2, 'result.json')))
        except (OSError, ValueError):
            pass
        check('without --net the launcher says the guest has no network device',
              'guest has no network device (see docs/VIRTIO-NET.md)' in r2.stderr
              and result2.get('network') == 'none',
              f'network={result2.get("network")!r}')

        # 12: with --net the device is attached and nothing is said
        r5, outdir5 = run_launcher(tmp, fake, ['--net'], 'out-net')
        argv5 = fake.argv()
        devices5 = [argv5[i + 1] for i, a in enumerate(argv5)
                    if a == '-device' and i + 1 < len(argv5)]
        result5 = {}
        try:
            result5 = json.load(open(os.path.join(outdir5, 'result.json')))
        except (OSError, ValueError):
            pass
        check('with --net the usb-net device is attached and no notice is printed',
              any(d.startswith('usb-net,netdev=net0') for d in devices5)
              and 'guest has no network device' not in r5.stderr
              and result5.get('network') == 'usb-net',
              f'devices={devices5!r} network={result5.get("network")!r}')

        # 13: a usb-net through --extra-args counts as a NIC too
        r6, outdir6 = run_launcher(
            tmp, fake,
            ['--extra-args',
             '-device qemu-xhci,id=xhci2 -netdev user,id=n1 '
             '-device usb-net,netdev=n1,bus=xhci.2'],
            'out-extra-net')
        result6 = {}
        try:
            result6 = json.load(open(os.path.join(outdir6, 'result.json')))
        except (OSError, ValueError):
            pass
        check('a usb-net attached through --extra-args counts as a NIC',
              'guest has no network device' not in r6.stderr
              and result6.get('network') == 'usb-net',
              f'network={result6.get("network")!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
