#!/usr/bin/env python3
"""Tests for tools/qemu-sweet.py --net-virtio (issue #5).

The virtio-net path is the current one in docs/VIRTIO-NET.md: the guest
driver (boot arg sweetnet=1, interface vnet0) binds QEMU's mmio
virtio-net device on the user NAT. The launcher half is pinned here:
the exact netdev/device strings, the result.json record, the silence of
the no-NIC notice, and the refusal to combine the two NIC flags. The
driver half is pinned too: SIOCAIFADDR owns the connected route, the
default route has a real gateway (never NULL: run 47511510711 panicked
with far=1), and the patch hunk header counts its added lines.

The fake QEMU records its argv and exits at once, like
test_sweet_qemu.py's harness: on Windows a sibling .cmd wrapper starts
the Python script because CreateProcess cannot start a shebang file.
The suite prints SKIP and exits 0 where the fake cannot start.

The last checks ask the real QEMU (PATH, QEMU_SYSTEM_AARCH64, or the
Program Files install) whether `virtio-net-device` is a device it knows,
with a deliberately bad name as the negative control so the probe
cannot pass vacuously. Without a QEMU those checks SKIP; they never
fail the suite for a missing emulator.

Run: python tools/test_qemu_net_virtio.py
Exit status is 0 when every check passes (SKIP is not a failure).
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'qemu-sweet.py')
DRIVER_PATCH = os.path.join(HERE, '..', 'xnu', 'patches',
                            '0098-sweet-virtio-net.patch')
IS_WINDOWS = os.name == 'nt'
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(errors='replace')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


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
        self.script = os.path.join(self.bindir, 'qemu-system-aarch64')
        with open(self.script, 'w', encoding='utf-8') as fh:
            fh.write(FAKE_QEMU)
        if IS_WINDOWS:
            wrapper = self.script + '.cmd'
            with open(wrapper, 'w', encoding='ascii', newline='') as fh:
                fh.write(f'@echo off\r\n"{sys.executable}" '
                         f'"%~dp0qemu-system-aarch64" %*\r\n')
            self.exe = wrapper
        else:
            os.chmod(self.script, 0o755)
            self.exe = self.script
        self.env = dict(os.environ)
        # The fake must win over a real installation on the developer's
        # host: QEMU_SYSTEM_AARCH64 bypasses PATH in find_qemu().
        self.env.pop('QEMU_SYSTEM_AARCH64', None)
        self.env['PATH'] = self.bindir + os.pathsep + self.env.get('PATH', '')
        self.env['FAKE_QEMU_ARGV_LOG'] = self.log

    def argv(self):
        with open(self.log, encoding='utf-8', errors='replace') as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        return json.loads(lines[-1]) if lines else []


def _probe_runs(exe, env):
    """True when the program at exe starts and exits 0 here."""
    try:
        r = subprocess.run([exe], encoding='utf-8', errors='replace',
                           stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, env=env, timeout=10)
    except OSError:
        return False
    return r.returncode == 0


def run_launcher(tmp, fake, extra, outname):
    payload = os.path.join(tmp, 'payload.bin')
    with open(payload, 'wb') as fh:
        fh.write(fake_payload())
    outdir = os.path.join(tmp, outname)
    r = subprocess.run([sys.executable, TOOL, payload, outdir,
                        '--secs', '1'] + extra,
                       encoding='utf-8', errors='replace', capture_output=True,
                       text=True, env=fake.env, timeout=120)
    return r, outdir


def values(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv)
            if a == flag and i + 1 < len(argv)]


def find_qemu():
    """The real QEMU, if this host has one: env, PATH, Program Files."""
    candidates = [os.environ.get('QEMU_SYSTEM_AARCH64'),
                  shutil.which('qemu-system-aarch64'),
                  shutil.which('qemu-system-aarch64.exe')]
    pf = os.environ.get('ProgramFiles', r'C:\Program Files')
    for d in (os.path.join(pf, 'QEMU'), os.path.join(pf, 'qemu'),
              r'C:\Program Files\QEMU'):
        for exe in ('qemu-system-aarch64.exe', 'qemu-system-aarch64'):
            candidates.append(os.path.join(d, exe))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def device_help(qemu, name):
    """QEMU's `-device NAME,help` output for a device name."""
    r = subprocess.run([qemu, '-M', 'virt', '-display', 'none',
                        '-device', name + ',help'],
                       encoding='utf-8', errors='replace', capture_output=True,
                       text=True, timeout=60)
    return (r.stdout or '') + (r.stderr or '')


def check_flow_logging(patch):
    """Compile the driver logger and feed it Ethernet frames on the host."""
    compiler = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
    if not compiler:
        print('SKIP - no C compiler for the driver flow observation test')
        return

    source = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+'))
    helper = re.search(r'static void\nvnet_log_web_flow\(.*?\n}', source, re.S)
    check('both driver paths log the Ethernet frame in the correct direction',
          helper is not None and 'vnet_log_web_flow(buf + VNET_HDR_LEN, len, false);' in source
          and 'vnet_log_web_flow((const uint8_t *)(buf + VNET_HDR_LEN), flen, true);'
          in ' '.join(source.split()))
    if helper is None:
        return
    harness = '''#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
static struct {
    uint32_t tx_flows, rx_flows;
    uint8_t tx_page_seen, rx_page_seen;
} vn;
''' + helper.group() + '''
int main(int argc, char **argv) {
    uint8_t frame[64];
    FILE *packets = argc == 2 ? fopen(argv[1], "rb") : NULL;
    if (!packets) return 1;
    int direction;
    while ((direction = fgetc(packets)) != EOF) {
        if (fread(frame, 1, sizeof(frame), packets) != sizeof(frame)) return 1;
        vnet_log_web_flow(frame, sizeof(frame), direction != 0);
    }
    return ferror(packets) || fclose(packets);
}
'''

    def frame(peer, port=443, protocol=6, rx=False, fragment=0):
        guest = (10, 0, 2, 15)
        packet = bytearray(64)
        packet[12:15] = bytes.fromhex('08 00 45')
        struct.pack_into('>H', packet, 16, len(packet) - 14)
        struct.pack_into('>H', packet, 20, fragment)
        packet[23] = protocol
        packet[26:34] = bytes(peer + guest if rx else guest + peer)
        ports = (port, 49152) if rx else (49152, port)
        struct.pack_into('>HH', packet, 34, *ports)
        return bytes([rx]) + packet

    first = (172, 66, 147, 243)
    second = (104, 20, 23, 154)
    background = frame((203, 0, 113, 9))
    dns = frame((10, 0, 2, 3), 53, 17, rx=True)
    tx = 'SWEET VNET: TX flow tcp 10.0.2.15:49152 -> '
    rx = 'SWEET VNET: RX flow tcp 172.66.147.243:443 -> 10.0.2.15:49152'
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, 'flow.c')
        exe = os.path.join(tmp, 'flow.exe')
        packets = os.path.join(tmp, 'frames.bin')
        with open(src, 'w', encoding='utf-8') as fh:
            fh.write(harness)
        subprocess.run([compiler, '-std=c99', '-Wall', '-Werror', src, '-o', exe],
                       check=True)

        def logs(records):
            with open(packets, 'wb') as fh:
                fh.write(records)
            return subprocess.check_output(
                [exe, packets], encoding='utf-8', errors='replace').splitlines()

        for count in (63, 64, 65):
            lines = logs(frame(first, 53) + background * 256 + frame(first) * 4
                         + frame(second, 80, 17) * 4 + background + dns * count
                         + frame(first, rx=True) * 4 + frame(second, 80, 17, rx=True) * 4)
            check(f'#125/#133: pinned requests and replies survive {count} DNS replies',
                  lines == [tx + '172.66.147.243:53'] + [tx + '203.0.113.9:443'] * 255
                  + [tx + '172.66.147.243:443',
                     'SWEET VNET: TX flow udp 10.0.2.15:49152 -> 104.20.23.154:80']
                  + ['SWEET VNET: RX flow udp 10.0.2.3:53 -> 10.0.2.15:49152'] * min(count, 64)
                  + [rx, 'SWEET VNET: RX flow udp 104.20.23.154:80 -> 10.0.2.15:49152'])

        for offset in (2, 256):
            check(f'#134: continuation offset {offset} contributes no TX or RX records',
                  logs(frame(first, protocol=17, fragment=offset)
                       + frame(first, protocol=17, rx=True, fragment=offset)) == [])
        check('#134: first fragments with transport ports still log in both directions',
              logs(frame(first, fragment=0x2000) + frame(first, rx=True, fragment=0x2000))
              == [tx + '172.66.147.243:443', rx])


def check_driver_patch():
    """The guest driver's route rules, pinned from the patch (issue #5).

    Two kernels were spent on this: 0.0.0.0 as the on-link gateway
    returned ENETUNREACH (run 47506698269), and NULL panicked inside
    ifa_ifwithroute_common with far=1 (run 47511510711) because it
    reads sockaddr->sa_family at NULL+1. Both runs also printed
    "SIOCAIFADDR rc 0" with no address: ifnet_ioctl(PF_INET,
    SIOCAIFADDR) reaches the ethernet protocol's ARP-only ioctl, not
    in_control, so the call was a no-op. The address must go through
    in_control(NULL, ..., kernproc), which installs the ifaddr and the
    connected route through in_ifinit -> rtinit; only the default
    route is the driver's own job. The added-line count is checked
    because a wrong hunk header makes git apply reject the patch
    before the kernel build starts.
    """
    try:
        with open(DRIVER_PATCH, encoding='utf-8', errors='replace') as fh:
            text = fh.read()
    except OSError:
        check('the virtio-net driver patch is present', False, DRIVER_PATCH)
        return
    check('the virtio-net driver patch is present', True)

    null_gateway = re.search(
        r'rtrequest_scoped\(\s*RTM_ADD,\s*\(struct sockaddr \*\)&\w+,\s*NULL,',
        text)
    check('the driver never passes a NULL gateway to rtrequest_scoped',
          null_gateway is None,
          f'offset={null_gateway.start()}' if null_gateway else '')

    in_control = 'in_control(NULL, SIOCAIFADDR, (caddr_t)&ifra, vn.ifp,'
    check('SIOCAIFADDR reaches in_control, not the ARP-only ifnet_ioctl',
          in_control in text and 'kernproc' in text
          and 'ifnet_ioctl(vn.ifp, PF_INET, SIOCAIFADDR' not in text,
          f'in_control={in_control in text}')

    check('the connected 10.0.2.0/24 route is left to SIOCAIFADDR',
          '0x0a000200' not in text,
          'the driver still adds the on-link route itself'
          if '0x0a000200' in text else '')

    gateway = 'gw.sin_addr.s_addr = htonl(0x0a000202);'
    check('the default route is 10.0.2.2 with RTF_GATEWAY, scoped then '
          'unscoped',
          gateway in text and text.count('RTF_UP | RTF_GATEWAY') == 2
          and 'IFSCOPE_NONE' in text,
          f'gateway={gateway in text} '
          f'attempts={text.count("RTF_UP | RTF_GATEWAY")}')

    check('the driver walks the NULL-terminated address list, not its errno',
          'ifnet_get_address_list_family' in text
          and 'aerr == 0 && addrs != NULL' in text
          and 'for (; addrs[n] != NULL; n++)' in text
          and 'mask 0x%08x' in text,
          'the call returns errno_t and the array is NULL terminated')

    check_flow_logging(text)

    head = re.search(r'@@ -0,0 \+1,(\d+) @@\n', text)
    if head is None:
        check('the driver patch hunk header is a file creation', False)
    else:
        body = text[head.end():]
        added = sum(1 for ln in body.splitlines() if ln.startswith('+'))
        check('the patch hunk header counts every added line',
              added == int(head.group(1)),
              f'header={head.group(1)} added={added}')


def main():
    check_driver_patch()
    qemu = find_qemu()
    if qemu is None:
        print('SKIP - qemu-system-aarch64 not installed; cannot ask whether '
              'virtio-net-device is a real device')
    else:
        good = device_help(qemu, 'virtio-net-device')
        check('the real QEMU knows the virtio-net-device device',
              'virtio-net-device options:' in good,
              good.strip().splitlines()[0][:140] if good else f'{qemu}: no output')
        bad = device_help(qemu, 'sweet-no-such-device')
        check('the device probe rejects an unknown device (not vacuous)',
              'not found' in bad or 'not a valid' in bad,
              bad.strip().splitlines()[0][:140] if bad else f'{qemu}: no output')

    with tempfile.TemporaryDirectory() as tmp:
        fake = FakeQemu(tmp)
        qemu_runs = _probe_runs(fake.exe, fake.env)
        # The probe itself runs the fake once, leaving a recording behind;
        # clear it so the first real run reads only its own argv.
        if os.path.exists(fake.log):
            os.unlink(fake.log)
        if not qemu_runs:
            print('SKIP - the fake QEMU cannot start on this host; the '
                  'launcher argv checks need it')
        else:
            # 1-3: the exact device pair, and no USB Ethernet leftovers.
            r, outdir = run_launcher(tmp, fake, ['--net-virtio'], 'out-virtio')
            argv = fake.argv()
            netdevs = values(argv, '-netdev')
            devices = values(argv, '-device')
            check('--net-virtio emits exactly one -netdev user,id=net0',
                  netdevs == ['user,id=net0'], f'netdevs={netdevs!r}')
            check('--net-virtio emits exactly one -device '
                  'virtio-net-device,netdev=net0',
                  devices.count('virtio-net-device,netdev=net0') == 1,
                  f'devices={devices!r}')
            leftover = [d for d in devices
                        if d.startswith('usb-net') or d.startswith('qemu-xhci')]
            check('--net-virtio attaches no usb-net and no qemu-xhci',
                  not leftover, f'leftover={leftover!r}')

            # 4-6: the run record and the launch note / missing notice.
            result = {}
            try:
                with open(os.path.join(outdir, 'result.json'),
                          encoding='utf-8', errors='replace') as fh:
                    result = json.load(fh)
            except (OSError, ValueError):
                pass
            check('result.json records network: virtio-net',
                  result.get('network') == 'virtio-net',
                  f'network={result.get("network")!r}')
            check('--net-virtio silences the no-NIC notice',
                  'guest has no network device' not in r.stderr,
                  f'rc={r.returncode}')
            check('--net-virtio prints the virtio launch note',
                  'network: virtio-net-device on user NAT' in r.stdout,
                  f'stdout={r.stdout[-160:]!r}')

            # 7: the two flags are mutually exclusive before QEMU starts.
            r_both, _ = run_launcher(tmp, fake, ['--net', '--net-virtio'],
                                     'out-both')
            check('--net and --net-virtio together are refused (exit 2)',
                  r_both.returncode == 2
                  and 'mutually exclusive' in r_both.stderr,
                  f'rc={r_both.returncode} stderr={r_both.stderr[-160:]!r}')

            # 8: the usb path is unchanged.
            r_usb, outdir_usb = run_launcher(tmp, fake, ['--net'], 'out-usb')
            argv_usb = fake.argv()
            devices_usb = values(argv_usb, '-device')
            netdevs_usb = values(argv_usb, '-netdev')
            result_usb = {}
            try:
                with open(os.path.join(outdir_usb, 'result.json'),
                          encoding='utf-8', errors='replace') as fh:
                    result_usb = json.load(fh)
            except (OSError, ValueError):
                pass
            check('--net still attaches usb-net and records usb-net',
                  'usb-net,netdev=net0' in devices_usb
                  and 'qemu-xhci,id=xhci' in devices_usb
                  and netdevs_usb == ['user,id=net0']
                  and result_usb.get('network') == 'usb-net'
                  and not any(d.startswith('virtio-net')
                              for d in devices_usb),
                  f'devices={devices_usb!r} network='
                  f'{result_usb.get("network")!r}')

            # 9: the default path is unchanged: still a notice and none.
            r_none, outdir_none = run_launcher(tmp, fake, [], 'out-none')
            result_none = {}
            try:
                with open(os.path.join(outdir_none, 'result.json'),
                          encoding='utf-8', errors='replace') as fh:
                    result_none = json.load(fh)
            except (OSError, ValueError):
                pass
            check('without a network flag the no-NIC notice stays and '
                  'network is none',
                  'guest has no network device' in r_none.stderr
                  and result_none.get('network') == 'none',
                  f'network={result_none.get("network")!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
