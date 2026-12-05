#!/usr/bin/env python3
"""Tests for tools/sweet-net-accept.py - issue #5's acceptance test.

    python tools/test_sweet_net_accept.py
    python tools/test_sweet_net_accept.py -v

No QEMU: the fixtures are the same artifacts a smoke run stages (result.json,
sweetlog.txt, fb-*.png), written into a tempdir. The point of the suite is the
fail-closed half: every way of *not measuring* must come back unknown (exit 3),
never accepted, because that is the failure this repository keeps making - an
unmeasured run logged as a measured one (#84, #85, #87, #69). It also pins the
virtio mode, whose first rung is the driver's `SWEET VNET: vnet0 up` readiness
line (#97: probe and failure lines share the prefix and must not count),
while usb / none keep the old rule.
"""

import http.client
import importlib.util
import json
import os
import re
import runpy
import struct
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-net-accept.py')
PY = sys.executable or 'python3'
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(errors='replace')

PANEL_W, PANEL_H = 64, 128            # small; the grid is scale-free
checks = []


def check(name, cond, detail=''):
    checks.append((bool(cond), name, detail))
    print('%s - %s%s' % ('PASS' if cond else 'FAIL', name,
                         '  [%s]' % detail if detail else ''))


def load_tool():
    spec = importlib.util.spec_from_file_location('sweet_net_accept', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_png(path, w, h, pixel, filt=0):
    """A PNG in the shape sweet-shot.py writes (8-bit RGB, filter 0)."""
    rows = []
    for y in range(h):
        rgb = bytearray()
        for x in range(w):
            r, g, b = pixel(x, y)
            rgb += bytes((r, g, b))
        if filt == 0:
            rows.append(b'\0' + bytes(rgb))
        else:
            # filter 1 (Sub): the reader must refuse rather than guess
            sub = bytearray()
            for i, v in enumerate(rgb):
                left = rgb[i - 3] if i >= 3 else 0
                sub.append((v - left) & 0xFF)
            rows.append(bytes((filt,)) + bytes(sub))

    def chunk(kind, body):
        return (struct.pack('>I', len(body)) + kind + body
                + struct.pack('>I', zlib.crc32(kind + body) & 0xFFFFFFFF))
    png = (b'\x89PNG\r\n\x1a\n'
           + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress(b''.join(rows), 6))
           + chunk(b'IEND', b''))
    with open(path, 'wb') as f:
        f.write(png)


def blank(x, y):
    return (0, 0, 0)


def white(x, y):
    return (255, 255, 255)


def drawn(x, y):
    # the Safari content region filled in, the way a page that loaded looks
    return (240, 240, 240) if y > PANEL_H // 3 else (20, 20, 20)


VNET_READY_LINE = ('SWEET VNET: vnet0 up; DHCP expects 10.0.2.15/24 via '
                   '10.0.2.2, dns 10.0.2.3')


VNET_FLOW_LINE = ('SWEET VNET: TX flow tcp 10.0.2.15:49152 -> '
                  '172.66.147.243:443\n')


def make_outdir(tmp, *, network='usb-net', record=True, logs=None,
                frames=(blank, blank), filt=0, vnet=False,
                vnet_line=VNET_READY_LINE, names=None, flow=True,
                flow_line=VNET_FLOW_LINE, safari=True, page=True):
    out = os.path.join(tmp, 'stage-logs')
    os.makedirs(out, exist_ok=True)
    if page is not None:
        with open(os.path.join(out, 'safari-probe.json'), 'w') as f:
            json.dump({'url': 'http://10.0.2.2:1234/' + 'a' * 32,
                       'safari_load_callback': page}, f)
    if record:
        with open(os.path.join(out, 'result.json'), 'w', encoding='utf-8',
                  newline='\n') as f:
            json.dump({'status': 'no_panic_observed', 'network': network}, f)
    if logs is None:
        logs = ['boot\n', 'exec com.apple.WebKit.Networking\n']
        if vnet and vnet_line:
            logs.append(vnet_line + '\n')
    if logs is not False:
        logs = list(logs)
        if vnet and flow:
            logs.append(flow_line)
        with open(os.path.join(out, 'sweetlog.txt'), 'w', encoding='utf-8',
                  newline='\n') as f:
            f.writelines(logs)
    for i, fn in enumerate(frames):
        if fn is None:
            continue
        name = names[i] if names else 'fb-%03ds.png' % (60 * (i + 1))
        write_png(os.path.join(out, name), PANEL_W, PANEL_H, fn, filt=filt)
    if vnet and safari and frames:
        write_png(os.path.join(out, 'safari.png'), PANEL_W, PANEL_H,
                  frames[-1], filt=filt)
    return out


def run(outdir, *args):
    r = subprocess.run([PY, TOOL, outdir] + list(args), capture_output=True,
                       encoding='utf-8', errors='replace', timeout=120)
    return r.returncode, r.stdout, r.stderr


def verdict_of(stdout):
    for line in stdout.splitlines():
        if line.startswith('NET_VERDICT='):
            return line.split('=', 1)[1].split()[0]
    return None


def main():
    tool = load_tool()

    # --- the decoder refuses what it cannot decode -------------------------
    check('the tool loads', callable(tool.main), TOOL)
    with tempfile.TemporaryDirectory() as tmp:
        ok = os.path.join(tmp, 'ok.png')
        write_png(ok, 8, 8, drawn)
        got = tool.read_png(ok)
        check('a filter-0 frame decodes to 4-byte pixels',
              got is not None and got[3] == 8 * 4, 'stride=%s' % (got and got[3]))
        bad = os.path.join(tmp, 'sub.png')
        write_png(bad, 8, 8, drawn, filt=1)
        check('a Sub-filtered frame is refused, not guessed',
              tool.read_png(bad) is None, 'filter 1 -> None')
        check('a non-PNG is refused', tool.read_png(__file__) is None, 'this test file')

    # --- every rung, both ways --------------------------------------------
    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, frames=(blank, drawn))
        rc, so, se = run(out)
        check('all three rows hold -> accepted, exit 0',
              rc == 0 and verdict_of(so) == 'accepted',
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    # A 40-minute run has 4-digit seconds. String order puts
    # fb-1200s before fb-240s, so the drawn frame becomes the "first"
    # and the blank one the "last" -- a loaded page reads as refused.
    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, frames=(blank, drawn),
                          names=('fb-240s.png', 'fb-1200s.png'))
        rc, so, se = run(out)
        check('framebuffer frames sort by seconds, not by string',
              rc == 0 and verdict_of(so) == 'accepted'
              and 'fb-240s.png lit=' in so
              and '-> fb-1200s.png lit=' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='none')
        rc, so, se = run(out)
        check('network=none -> refused, and the reason names the NIC',
              rc == 1 and verdict_of(so) == 'refused' and 'no NIC' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, logs=['boot\n'])
        rc, so, se = run(out)
        check('a NIC with no WebKit.Networking exec -> refused',
              rc == 1 and verdict_of(so) == 'refused'
              and 'WebKit.Networking' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, frames=(blank, blank))
        rc, so, se = run(out)
        check('two identical blank frames -> refused: the body did not draw',
              rc == 1 and verdict_of(so) == 'refused'
              and 'did not draw' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    # --- the fail-closed half ---------------------------------------------
    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, record=False)
        rc, so, se = run(out)
        check('no launch record -> unknown, exit 3, never accepted',
              rc == 3 and verdict_of(so) == 'unknown', 'rc=%d' % rc)

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, logs=False)
        rc, so, se = run(out)
        check('no captured logs -> unknown, exit 3',
              rc == 3 and verdict_of(so) == 'unknown', 'rc=%d' % rc)

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, frames=(drawn,))
        rc, so, se = run(out)
        check('a single frame -> unknown: blank->drawn is unmeasurable',
              rc == 3 and verdict_of(so) == 'unknown'
              and 'not measurable' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, filt=1)
        rc, so, se = run(out)
        check('a frame the reader cannot decode -> unknown, not a drawn page',
              rc == 3 and verdict_of(so) == 'unknown', 'rc=%d' % rc)

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net')
        rc, so, se = run(out)
        check('an unrecognised network value -> unknown, not accepted',
              rc == 3 and verdict_of(so) == 'unknown'
              and '--mode virtio' in so, 'rc=%d' % rc)

    # --- the virtio mode: the readiness line is the first rung ------------
    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True,
                          frames=(blank, drawn))
        rc, so, se = run(out, '--mode', 'virtio')
        check('virtio mode accepts the vnet0 up readiness line plus a drawn page',
              rc == 0 and verdict_of(so) == 'accepted' and 'vnet0 up' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True,
                          vnet_line=None, frames=(blank, drawn))
        rc, so, se = run(out, '--mode', 'virtio')
        check('virtio mode with no SWEET VNET line -> refused, rung named',
              rc == 1 and verdict_of(so) == 'refused'
              and 'SWEET VNET' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    # --- #97: probe and failure lines share the prefix and must not count -
    for msg in ('SWEET VNET: no virtio-mmio transport with a net device found',
                'SWEET VNET: ifnet_attach failed (6)'):
        with tempfile.TemporaryDirectory() as tmp:
            out = make_outdir(tmp, network='virtio-net', vnet=True,
                              vnet_line=msg, frames=(blank, drawn))
            rc, so, se = run(out, '--mode', 'virtio', '--expect', 'accepted')
            check('#97: %r is refused, never accepted' % msg[:40],
                  rc == 1 and verdict_of(so) == 'refused'
                  and 'readiness line' in so,
                  'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True, vnet_line=None,
                          frames=(blank, drawn),
                          logs=['boot\n', 'exec com.apple.WebKit.Networking\n',
                                'SWEET VNET: sweetnet=1, probing virtio-mmio\n',
                                'SWEET VNET: virtio-net at transport 0 (0x0)\n',
                                'SWEET VNET: queues rx 0 tx 1, 256 descriptors each, dma 0x0\n'])
        rc, so, se = run(out, '--mode', 'virtio')
        check('#97: probe-only lines (no vnet0 up) -> refused, not accepted',
              rc == 1 and verdict_of(so) == 'refused'
              and 'readiness line' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', logs=False)
        rc, so, se = run(out, '--mode', 'virtio')
        check('virtio mode with no captured logs -> unknown, not refused',
              rc == 3 and verdict_of(so) == 'unknown', 'rc=%d' % rc)

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True,
                          frames=(drawn,), safari=False)
        rc, so, se = run(out, '--mode', 'virtio')
        check('virtio mode with no safari.png -> unknown, not a drawn page',
              rc == 3 and verdict_of(so) == 'unknown'
              and 'safari.png' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, record=False, vnet=True, frames=(blank, drawn))
        rc, so, se = run(out, '--mode', 'virtio')
        check('virtio first rung is the ring, not the launch record',
              rc == 0 and verdict_of(so) == 'accepted',
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True,
                          frames=(blank, drawn))
        rc, so, se = run(out, '--mode', 'virtio', '--json')
        doc = None
        try:
            doc = json.loads(so)
        except ValueError:
            pass
        check('virtio --json names the first rung vnet and keeps the others',
              doc is not None
              and [r['rung'] for r in doc['rows']]
              == ['vnet', 'webkit', 'flow', 'body', 'page'],
              'rows=%s' % (doc and [r['rung'] for r in doc['rows']]))

    # --- #108: a screen change alone is not a page load --------------------
    def unrelated_ui(x, y):
        # Settings-like: a bright lower-left panel, dark elsewhere.
        return ((225, 225, 225) if y > PANEL_H // 4 and x < PANEL_W * 3 // 4
                else (24, 24, 24))

    # Exercise the same response and receipt handler the workflow runs. Only
    # the guest is simulated. The receipt must come from the returned body.
    probe = runpy.run_path(os.path.join(HERE, 'sweet-safari-probe.py'))['probe']
    safari = {'User-Agent': 'Version/16.0 Mobile/15E148 Safari/604.1'}

    def browser(url):
        parsed = urlsplit(url)
        conn = http.client.HTTPConnection('127.0.0.1', parsed.port, timeout=2)
        try:
            conn.request('GET', parsed.path, headers=safari)
            response = conn.getresponse()
            body = response.read().decode()
            receipt = re.search(r'fetch\("(/[a-f0-9]{32})"', body).group(1)
            for path, headers, expected in [(parsed.path, safari, 404),
                                            (receipt, {}, 404), (receipt, safari, 204)]:
                conn.request('POST', path, headers=headers)
                response = conn.getresponse()
                response.read()
                check(f'controlled page callback returns {expected}', response.status == expected)
        finally:
            conn.close()

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, vnet=True, frames=(blank, unrelated_ui), page=None)
        rc, so, _ = run(out, '--mode', 'virtio', '--expect', 'accepted')
        check('unrelated bright UI and WebKit startup without a probe stay unknown',
              rc == 3 and verdict_of(so) == 'unknown')
        for evidence, verdict, code in [(probe(lambda url: None, 0), 'refused', 1),
                                       (probe(browser, 1), 'accepted', 0)]:
            with open(os.path.join(out, 'safari-probe.json'), 'w') as f:
                json.dump(evidence, f)
            rc, so, _ = run(out, '--mode', 'virtio')
            check(f'probe replay returns {verdict}', rc == code and verdict_of(so) == verdict)

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True, flow=False,
                          frames=(blank, unrelated_ui))
        rc, so, se = run(out, '--mode', 'virtio', '--expect', 'accepted')
        check('#108: a bright unrelated screen without a web flow is refused',
              rc == 1 and verdict_of(so) == 'refused'
              and 'no page fetch' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True, flow=False,
                          frames=(blank, drawn))
        with open(os.path.join(out, 'sweetlog.txt'), 'a',
                  encoding='utf-8') as f:
            for i in range(16):
                f.write('SWEET VNET: TX flow tcp 10.0.2.15:%d -> '
                        '203.0.113.9:443\n' % (40000 + i))
            f.write(VNET_FLOW_LINE)
        rc, so, se = run(out, '--mode', 'virtio', '--expect', 'accepted')
        check('#125: the pinned flow is still found after 16 background flows',
              rc == 0 and verdict_of(so) == 'accepted',
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True,
                          flow_line=VNET_FLOW_LINE.replace(
                              '172.66.147.243', '203.0.113.9'),
                          frames=(blank, unrelated_ui))
        rc, so, se = run(out, '--mode', 'virtio', '--expect', 'accepted')
        check('#108: a flow to an unrelated host does not count as the page',
              rc == 1 and verdict_of(so) == 'refused'
              and 'no page fetch' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True, flow=True,
                          frames=(blank, white))
        rc, so, se = run(out, '--mode', 'virtio', '--expect', 'accepted')
        check('#108: a uniform white post-drive frame is not a drawn page',
              rc == 1 and verdict_of(so) == 'refused'
              and 'page body is blank' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True, flow=True,
                          safari=False, frames=(blank, unrelated_ui))
        rc, so, se = run(out, '--mode', 'virtio', '--expect', 'accepted')
        check('#108: a bright unrelated screen without safari.png is not accepted',
              rc == 3 and verdict_of(so) == 'unknown'
              and 'safari.png' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='virtio-net', vnet=True, flow=True,
                          frames=(unrelated_ui, unrelated_ui))
        rc, so, se = run(out, '--mode', 'virtio')
        check('#108: an unchanged unrelated screen does not count as a page',
              rc == 1 and verdict_of(so) == 'refused'
              and 'did not draw' in so,
              'rc=%d verdict=%s' % (rc, verdict_of(so)))

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='none')
        check('--mode none accepts a no-NIC launch record',
              tool.rung_nic(out, 'none')[0] is True)
        check('--mode usb refuses a no-NIC launch record',
              tool.rung_nic(out, 'usb')[0] is False)

    # --- the json shape and usage ----------------------------------------
    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, frames=(blank, drawn))
        rc, so, se = run(out, '--json')
        doc = None
        try:
            doc = json.loads(so)
        except ValueError:
            pass
        check('--json parses and agrees with the exit code',
              doc is not None and doc['verdict'] == 'accepted'
              and doc['exit'] == rc == 0
              and [r['rung'] for r in doc['rows']] == ['nic', 'webkit', 'body'],
              'rows=%s' % (doc and [r['rung'] for r in doc['rows']]))

    # --- --expect is the assertion CI makes -------------------------------
    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, frames=(blank, drawn))
        rc, so, se = run(out, '--expect', 'accepted')
        check('--expect accepted holds on a drawn page (exit 0)',
              rc == 0, 'rc=%d' % rc)
        rc, so, se = run(out, '--expect', 'refused')
        check('--expect refused fails on a drawn page (exit 1), it does not '
              'pass by agreeing', rc == 1, 'rc=%d' % rc)

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, network='none')
        rc, so, se = run(out, '--expect', 'refused')
        check('--expect refused holds on the documented no-NIC path (exit 0)',
              rc == 0, 'rc=%d' % rc)

    with tempfile.TemporaryDirectory() as tmp:
        out = make_outdir(tmp, frames=(drawn,))
        rc, so, se = run(out, '--expect', 'refused')
        check('--expect with unmeasurable evidence still exits 3, never 0',
              rc == 3, 'rc=%d' % rc)

    rc, so, se = run(os.path.join(tempfile.gettempdir(), 'does-not-exist-sweet'))
    check('a missing directory is usage error 2, not unknown and not refused',
          rc == 2, 'rc=%d' % rc)

    bad = 0
    for ok, name, detail in checks:
        if not ok:
            bad += 1
            print('  FAIL: %s%s' % (name, '  [%s]' % detail if detail else ''))
    print('\n%d/%d checks passed' % (len(checks) - bad, len(checks)))
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
