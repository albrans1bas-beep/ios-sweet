#!/usr/bin/env python3
"""Network acceptance test — issue #5, docs/VIRTIO-NET.md.

    python tools/sweet-net-accept.py stage-logs
    python tools/sweet-net-accept.py stage-logs --app Safari --json
    python tools/sweet-net-accept.py stage-logs --mode virtio --expect accepted
    NET_VERDICT=accepted|refused|unknown

#5 asked for a falsifiable test so that "networking works" can never again be a
doc claim. It named the three rows, in this order, and this tool is those rows
and nothing else:

1. NIC attached      for the usb / none paths (and the default --mode auto)
                     the launch record (result.json) says `network` is
                     `'usb-net'` / `'none'` - what QEMU was started with, not
                     what the note says. For --mode virtio the evidence is the
                     guest driver itself: a captured log contains the
                     driver's readiness line `SWEET VNET: vnet0 up` - the
                     last thing sweet_vnet_start() prints, after the
                     thread starts. Probe and failure lines carry the same
                     `SWEET VNET:` prefix and do not count: the driver logs
                     `no virtio-mmio transport ...` and `ifnet_attach
                     failed` under that prefix too (#97), so any-line
                     matching let a failed driver report accepted.
2. Reached the stack the captured log contains `exec com.apple.WebKit.Networking`
                     - Safari's networking service actually started.
3. The body drew     at least two framebuffer frames and the later one is lit,
                     in the coarse block grid, well above the earlier blank one:
                     the blank page -> drawn page change #5 asks to see.
                     For --mode virtio the later frame is `safari.png`, the
                     screenshot taken after the URL drive, not an arbitrary
                     late fb-*.png - otherwise Settings or the home screen
                     could pass as the page (#108). --mode virtio also adds a
                     `flow` row: the driver must log a TCP/UDP web flow
                     (port 80/443) that a screen change cannot fabricate.

Virtio acceptance also requires a mobile Safari load callback from a separate
controlled page on the slirp host. It measures guest-to-host HTTP.

Exit 0 accepted, 1 refused, 2 usage, 3 unknown.

--mode virtio judges the in-progress virtio-net path (docs/VIRTIO-NET.md):
the host side is qemu-sweet.py --net-virtio and the guest driver is gated by
the sweetnet=1 boot arg. The `SWEET VNET: vnet0 up` readiness line is the
first rung, not a claim that packets flow or that the page loads - rows 2
and 3 still have to hold. usb and none keep the old launch-record rule;
auto is the old default.

Unknown is not a pass (the policy this repo keeps re-learning, #84/#85/#87). A
missing launch record (outside --mode virtio, whose first rung is ring
evidence), a run with no logs, a single framebuffer frame, or a PNG
whose rows use a filter this reader does not implement - each of those answers
"cannot tell", and "cannot tell" is exit 3 with the rung named. A tool that
called any of them accepted would be #69's defect with a new name: an
unmeasured run logged as a measured one.

Row 3 reuses tools/sweet-shot.py's lit_fraction and tools/sweet-latency.py's
block-grid idea rather than inventing a second notion of "the screen changed".
If sweet-shot.py cannot be loaded the tool answers unknown instead of falling
back to a different definition - two definitions of "lit" is how the same frame
reads as drawn here and blank on the runner.
"""

import argparse
import glob
import importlib.util
import json
import os
import re
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
WEBKIT_RE = 'exec com.apple.WebKit.Networking'
VNET_RE = 'SWEET VNET:'
FLOW_RE = 'SWEET VNET: TX flow'
# The `net=virtio` image pins example.com to these Cloudflare A records
# (sweet-root-tweaks.py --pin-host in rootfs.yml). The acceptance wants a
# flow to one of them, so Safari's unrelated background traffic cannot
# stand in for the page fetch (#108).
PAGE_IPS = ('172.66.147.243', '104.20.23.154')
# The readiness contract (#97): the driver prints this only at the end of
# sweet_vnet_start(), after the thread starts. Every other SWEET VNET: line
# is probe or failure - "no virtio-mmio transport", "ifnet_attach failed",
# "queues rx 0 tx 1" - and must never count as the NIC being up.
VNET_READY = 'SWEET VNET: vnet0 up'
LOG_NAMES = ('sweetlog.txt', 'serial.txt', 'qemu.log', 'console.txt')
BX, BY, TOP = 8, 16, 120          # sweet-latency.py's coarse grid, same numbers


def load_shot():
    """tools/sweet-shot.py, or None: no fallback definition of 'lit'."""
    path = os.path.join(HERE, 'sweet-shot.py')
    try:
        spec = importlib.util.spec_from_file_location('sweet_shot', path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def read_png(path):
    """(width, height, bgra bytes, stride) for filter-0 rows, else None.


    sweet-shot.py's write_png writes 8-bit RGB with filter 0 on every row; that
    is what this reads. Any other filter is None, not a guess: decoding a Sub
    row as if it were None yields a plausible picture of the wrong frame, and a
    plausible wrong picture is worse than "cannot tell".
    """
    try:
        data = open(path, 'rb').read()
    except OSError:
        return None
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return None
    pos, idat, size = 8, [], None
    while pos + 8 <= len(data):
        (n,) = struct.unpack('>I', data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + n]
        if len(body) != n:
            return None
        if kind == b'IHDR':
            if len(body) != 13:
                return None
            size = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT':
            idat.append(body)
        elif kind == b'IEND':
            break
        pos += 12 + n
    if size is None or not idat:
        return None
    w, h, depth, colour, _c, _f, interlace = size
    if (depth, colour, interlace) != (8, 2, 0):      # 8-bit RGB, not interlaced
        return None
    try:
        raw = zlib.decompress(b''.join(idat))
    except zlib.error:
        return None
    stride = w * 3
    if len(raw) < h * (stride + 1):
        return None
    out = bytearray()
    for y in range(h):
        row = raw[y * (stride + 1):(y + 1) * (stride + 1)]
        if row[0] != 0:
            return None
        line = row[1:]
        px = bytearray(w * 4)                 # b g r 0, the framebuffer's order
        px[0::4], px[1::4], px[2::4] = line[2::3], line[1::3], line[0::3]
        out += px
    return w, h, bytes(out), w * 4


def grid(w, h, rgb, stride):       # the order read_png returns
    """8x16 block-luminance grid, TOP band skipped (sweet-latency.py's shape).

    Only the block movement is measured here; the lit fraction comes from
    sweet-shot.py's lit_fraction so this tool cannot hold a second definition
    of "lit" that disagrees with the screenshot tool on the same frame.
    """
    usable_h = max(1, h - TOP)
    cells = []
    for by in range(BY):
        y0 = TOP + by * usable_h // BY
        y1 = TOP + (by + 1) * usable_h // BY
        for bx in range(BX):
            x0 = bx * w // BX
            x1 = (bx + 1) * w // BX
            acc = n = 0
            for y in range(y0, y1, 21):
                off = y * stride
                for x in range(x0, x1, 60):
                    o = off + x * 4
                    if o + 2 >= len(rgb):
                        continue
                    r, g, b = rgb[o + 2], rgb[o + 1], rgb[o]
                    acc += (r + g + b) // 3
                    n += 1
            cells.append(acc // max(1, n))
    return cells


def rung_vnet(outdir):
    """First rung for --mode virtio: the guest driver's readiness line.

    Only `SWEET VNET: vnet0 up` counts - the last line sweet_vnet_start()
    prints, after the thread starts. The driver uses the same prefix for
    probe lines and for failures ("no virtio-mmio transport with a net
    device found", "ifnet_attach failed (6)"), so any-line matching let a
    failed driver report accepted (#97). Probe-only and error-only logs
    are refused, not unknown: the driver ran and said what happened.
    No logs at all is unknown, not refused: the difference between "the
    driver never logged" and "nothing was captured" is the difference
    this suite keeps failing to keep.
    """
    seen = []
    last_vnet = None
    for name in LOG_NAMES:
        path = os.path.join(outdir, name)
        if not os.path.isfile(path):
            continue
        seen.append(name)
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                for line in f:
                    if VNET_READY in line:
                        return True, '%s: %s' % (name, line.strip()[:160])
                    if VNET_RE in line:
                        last_vnet = '%s: %s' % (name, line.strip()[:160])
        except OSError:
            continue
    if not seen:
        return None, 'no captured logs (%s) - cannot tell' % ', '.join(LOG_NAMES)
    if last_vnet is not None:
        return False, ('driver logged SWEET VNET: lines but never the '
                       'readiness line %r - last was %s'
                       % (VNET_READY, last_vnet))
    return False, 'none of %s contains %r' % (', '.join(seen), VNET_RE)


def rung_nic(outdir, mode='auto'):
    if mode == 'virtio':
        return rung_vnet(outdir)
    path = os.path.join(outdir, 'result.json')
    if not os.path.isfile(path):
        return None, 'no launch record (result.json) - cannot tell what QEMU was started with'
    try:
        rec = json.load(open(path, encoding='utf-8', errors='replace'))
    except (OSError, ValueError) as e:
        return None, 'result.json does not parse: %s' % e
    net = rec.get('network') if isinstance(rec, dict) else None
    if mode == 'usb':
        if net == 'usb-net':
            return True, 'usb-net'
        return False, 'result.json says network=%r, not usb-net' % (net,)
    if mode == 'none':
        if net == 'none':
            return True, 'no NIC (requested)'
        return False, 'result.json says network=%r, not none' % (net,)
    if net == 'usb-net':
        return True, 'usb-net'
    if net == 'none':
        return False, ('guest has no NIC (docs/VIRTIO-NET.md) - a blank Safari page is '
                       'expected here and is not a render bug')
    if net == 'virtio-net':
        return None, ('result.json says virtio-net; pass --mode virtio to judge '
                      'the SWEET VNET: ring rung')
    return None, 'result.json has no network field'


def rung_webkit(outdir):
    seen = []
    for name in LOG_NAMES:
        path = os.path.join(outdir, name)
        if not os.path.isfile(path):
            continue
        seen.append(name)
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                for line in f:
                    if WEBKIT_RE in line:
                        return True, '%s: %s' % (name, WEBKIT_RE)
        except OSError:
            continue
    if not seen:
        return None, 'no captured logs (%s) - cannot tell' % ', '.join(LOG_NAMES)
    return False, 'none of %s contains %r' % (', '.join(seen), WEBKIT_RE)


def rung_flow(outdir, want_ips=PAGE_IPS):
    """A web flow to the pinned page address: the fetch is real.

    The driver logs `SWEET VNET: TX flow tcp|udp ... -> ...:80|443` for the
    first few web transactions (#108). A Settings screen change cannot make
    this line, a DNS query (UDP 53) does not count, and Safari's own
    background Apple traffic does not match the example.com addresses the
    image pins. Missing logs are unknown; logs without such a flow are
    refused.
    """
    seen = []
    for name in LOG_NAMES:
        path = os.path.join(outdir, name)
        if not os.path.isfile(path):
            continue
        seen.append(name)
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                for line in f:
                    if FLOW_RE not in line:
                        continue
                    m = re.search(r'->\s*(\d+\.\d+\.\d+\.\d+):(\d+)', line)
                    if m is None:
                        continue
                    if want_ips and m.group(1) not in want_ips:
                        continue
                    if m.group(2) not in ('80', '443'):
                        continue
                    return True, '%s: %s' % (name, line.strip()[:160])
        except OSError:
            continue
    if not seen:
        return None, 'no captured logs (%s) - cannot tell' % ', '.join(LOG_NAMES)
    return False, ('no %r line to %s:80/443 in %s - no page fetch was observed'
                   % (FLOW_RE, ', '.join(want_ips) if want_ips else 'a web port',
                      ', '.join(seen)))


def frame_seconds(path):
    """Seconds named in an fb-<n>s.png file, for chronological order.

    Plain string order puts fb-1200s before fb-240s, so the "last"
    frame of a 40-minute run would be older than the first and a
    loaded page would read as un-drawn. A file that does not match
    sorts after the numbered ones; it is not evidence of a moment.
    """
    m = re.search(r'fb-(\d+)s\.png$', os.path.basename(path))
    return int(m.group(1)) if m else float('inf')


def dark_share(rgb, w, h, stride, top=None, bottom=None):
    """Percent of content-region pixels that are clearly dark.

    A uniform white Safari frame is not a drawn page: example.com renders
    black heading/body text, so the post-drive shot must contain some dark
    pixels outside the status and URL bars. The bars are 10%/8% of the
    panel height; sampled every 4 px. The exact figure is diagnostic, the
    floor only rejects all-white.
    """
    top = h // 10 if top is None else top
    bottom = h // 12 if bottom is None else bottom
    dark = total = 0
    for y in range(top, max(top + 1, h - bottom), 4):
        off = y * stride
        for x in range(0, w, 4):
            o = off + x * 4
            if o + 2 >= len(rgb):
                continue
            total += 1
            if (rgb[o] + rgb[o + 1] + rgb[o + 2]) // 3 < 96:
                dark += 1
    return 100.0 * dark / max(1, total)


def rung_body(outdir, min_lift, min_blocks, require_safari=False):
    shot = load_shot()
    if shot is None:
        return None, ('tools/sweet-shot.py will not load - no agreed definition of "lit" '
                      'to measure the frame with')
    frames = sorted(glob.glob(os.path.join(outdir, 'fb-*.png')),
                    key=lambda p: (frame_seconds(p), p))
    safari = os.path.join(outdir, 'safari.png')
    if require_safari:
        # The virtio drive takes this screenshot after tapping Safari, typing
        # the URL and pressing Return. Comparing it to an early black frame
        # is the page-load evidence; comparing two arbitrary fb-*.png frames
        # could pass on Settings or the home screen (#108).
        if not frames:
            return None, ('no fb-*.png frame before the Safari drive - '
                          'blank->drawn is not measurable')
        if not os.path.isfile(safari):
            return None, ('no safari.png after the URL drive - cannot tell '
                          'whether the page drew')
        first_path, last_path = frames[0], safari
    else:
        if len(frames) < 2:
            return None, 'only %d framebuffer frame(s) - blank->drawn is not measurable' % len(frames)
        first_path, last_path = frames[0], frames[-1]
    first = read_png(first_path)
    last = read_png(last_path)
    if first is None or last is None:
        return None, 'could not decode %s' % (
            os.path.basename(first_path if first is None else last_path))
    ga, gb = grid(*first), grid(*last)   # (w, h, buf, stride)
    moved = sum(1 for x, y in zip(ga, gb) if abs(x - y) >= 18)
    la = 100.0 * shot.lit_fraction(first[2])
    lb = 100.0 * shot.lit_fraction(last[2])
    detail = ('%s lit=%.1f%% -> %s lit=%.1f%% lift=%+.1f blocks_moved=%d'
              % (os.path.basename(first_path), la,
                 os.path.basename(last_path), lb, lb - la, moved))
    if require_safari:
        dk = dark_share(last[2], last[0], last[1], last[3])
        detail += ' dark=%.2f%%' % dk
        if dk < 0.10:
            return False, 'the page body is blank (no dark content): ' + detail
    if (lb - la) >= min_lift and moved >= min_blocks:
        return True, detail
    return False, 'the page did not draw: ' + detail


def rung_page(outdir):
    try:
        with open(os.path.join(outdir, 'safari-probe.json'), encoding='utf-8') as f:
            record = json.load(f)
    except (OSError, ValueError):
        return None, 'controlled Safari probe evidence missing or unreadable'
    if isinstance(record, dict):
        url = record.get('url')
        callback = record.get('safari_load_callback')
        if (isinstance(url, str) and re.fullmatch(r'http://10\.0\.2\.2:[0-9]+/[0-9a-f]{32}', url)
                and isinstance(callback, bool)):
            return callback, f'{url} Safari load callback {"received" if callback else "timed out"}'
    return None, 'invalid controlled Safari probe record'


def main(argv=None):
    ap = argparse.ArgumentParser(description='Issue #5 network acceptance test.')
    ap.add_argument('outdir', help='directory holding result.json, logs and fb-*.png')
    ap.add_argument('--app', default='Safari', help='app under test (default Safari)')
    ap.add_argument('--min-lift', type=float, default=3.0,
                    help='lit-percent rise from first to last frame (default 3.0)')
    ap.add_argument('--min-blocks', type=int, default=4,
                    help='coarse blocks that must move (default 4)')
    ap.add_argument('--flow-ip', action='append', default=[],
                    help='page address the virtio flow rung requires (default: '
                         'the example.com pins in PAGE_IPS); repeatable')
    ap.add_argument('--json', action='store_true', help='print the verdict as JSON')
    ap.add_argument('--mode', choices=('auto', 'usb', 'none', 'virtio'),
                    default='auto',
                    help='which network path to judge: auto reads result.json '
                         '(the old behaviour), usb / none require that network '
                         'value, virtio uses the SWEET VNET: vnet0 up '
                         'readiness line as the first rung instead of '
                         'result.json (docs/VIRTIO-NET.md)')
    ap.add_argument('--expect', choices=('accepted', 'refused'),
                    help='also assert the verdict: exit 1 when it differs, so CI can '
                         'require refused on the documented no-NIC path and accepted '
                         'on the usb-net path. unknown still fails either way')
    a = ap.parse_args(argv)
    if not os.path.isdir(a.outdir):
        print('sweet-net-accept: not a directory: %s' % a.outdir, file=sys.stderr)
        return 2

    first_rung = 'vnet' if a.mode == 'virtio' else 'nic'
    rows = [(first_rung, rung_nic(a.outdir, a.mode)),
            ('webkit', rung_webkit(a.outdir))]
    if a.mode == 'virtio':
        rows.append(('flow', rung_flow(
            a.outdir, tuple(a.flow_ip) if a.flow_ip else PAGE_IPS)))
    rows.append(('body', rung_body(a.outdir, a.min_lift, a.min_blocks,
                                   require_safari=(a.mode == 'virtio'))))
    if any(v is None for _n, (v, _d) in rows):
        verdict, code = 'unknown', 3
    elif all(v for _n, (v, _d) in rows):
        verdict, code = 'accepted', 0
    else:
        verdict, code = 'refused', 1
    if a.mode == 'virtio':
        page, detail = rung_page(a.outdir)
        rows.append(('page', (page, detail)))
        if verdict == 'accepted' and page is not True:
            verdict, code = ('unknown', 3) if page is None else ('refused', 1)
    result = {'app': a.app, 'verdict': verdict, 'exit': code,
              'rows': [{'rung': n, 'ok': v, 'detail': d} for n, (v, d) in rows]}
    if a.json:
        print(json.dumps(result, indent=2))
    else:
        for n, (v, d) in rows:
            mark = {True: 'ok', False: 'FAIL', None: 'unknown'}[v]
            print('  %-6s %-7s %s' % (n, mark, d))
        print('NET_VERDICT=%s (%s)' % (verdict, a.app))
    if a.expect:
        # The assertion form: exit 0 means the expectation held, whatever the
        # verdict was. The bare form keeps refused=1 so a person reading the
        # terminal sees which way the measurement went; CI uses --expect so a
        # documented no-NIC run is green and a run that lies about networking
        # is not. unknown fails in both forms - an unmeasured run is not an
        # expectation met.
        if verdict != a.expect:
            print('sweet-net-accept: expected %s, measured %s'
                  % (a.expect, verdict), file=sys.stderr)
            return 3 if verdict == 'unknown' else 1
        return 0
    return code


if __name__ == '__main__':
    sys.exit(main())
