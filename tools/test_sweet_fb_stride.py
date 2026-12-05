#!/usr/bin/env python3
"""Panel capture geometry, ring reconstruction, and framebuffer decoder tests.

Exercise periodic and final requests from the launcher with a synthetic
payload and monitor. Decoder fixtures also cover explicitly padded rows.
"""
import importlib.util
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path
from unittest import mock

from test_sweet_qemu import fake_payload

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    'qemu_sweet', os.path.join(HERE, 'qemu-sweet.py'))
qs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qs)

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def ring_files(tmp, text, size=None, tag='', wrap_extra=0):
    """Write a synthetic ring + total, optionally wrapped."""
    size = size or max(len(text), 32)
    ring = bytearray(size)
    data = text.encode('ascii')
    total = len(data) + wrap_extra
    span = min(total, size)
    start = (total - span) % size
    for i in range(min(span, len(data))):
        ring[(start + i) % size] = data[i]
    with open(os.path.join(tmp, f'sweet_log_ring{tag}.bin'), 'wb') as fh:
        fh.write(ring)
    with open(os.path.join(tmp, f'sweet_log_total{tag}.bin'), 'wb') as fh:
        fh.write(struct.pack('<Q', total))
    return bytes(ring), total


def png_pixels(path):
    """Decode our own unfiltered PNG into a list of rows of (r,g,b)."""
    raw = open(path, 'rb').read()
    pos, idat = 8, b''
    while pos < len(raw):
        n = struct.unpack('>I', raw[pos:pos + 4])[0]
        typ = raw[pos + 4:pos + 8]
        body = raw[pos + 8:pos + 8 + n]
        if typ == b'IHDR':
            w, h = struct.unpack('>II', body[:8])
        if typ == b'IDAT':
            idat += body
        pos += 12 + n
    data = zlib.decompress(idat)
    rows = []
    for y in range(h):
        row = data[y * (1 + w * 3):(y + 1) * (1 + w * 3)]
        assert row[0] == 0
        rows.append([tuple(row[1 + x * 3:4 + x * 3]) for x in range(w)])
    return rows


def check_capture_requests(tmp, panel, width, height):
    payload = Path(tmp, 'payload.bin')
    payload.write_bytes(fake_payload())
    out = Path(tmp, panel or 'default')
    argv = ['qemu-sweet', str(payload), str(out), '--secs', '2',
            '--snap-every', '1', '--max-log', '0']
    if panel:
        argv.extend(['--panel', panel])
    boot_geometry = []
    build_image = qs.build_image

    def record_image(payload):
        image = build_image(payload)
        phys_base, ram, args_pa, _, _ = image
        # boot_args.Video contains base, display, row bytes, width, height, depth.
        boot_geometry.extend(struct.unpack_from('<6Q', ram, args_pa - phys_base + 40))
        return image

    requests = []

    def monitor(mon, *commands, pmemsaves=()):
        for address, size, filename in pmemsaves:
            requests.append((Path(filename).name, address, size))
            with open(filename, 'wb') as frame:
                frame.truncate(size)
        return [''] * len(commands)

    with (mock.patch.object(sys, 'argv', argv),
          mock.patch.object(qs, 'find_qemu', return_value='fake-qemu'),
          mock.patch.object(qs, 'subprocess') as process,
          mock.patch.object(qs, 'time') as clock,
          mock.patch.object(qs, 'qmp', monitor),
          mock.patch.object(qs, 'build_image', record_image),
          mock.patch.multiple(qs, FB_W=qs.FB_W, FB_H=qs.FB_H,
                              FB_STRIDE=qs.FB_STRIDE)):
        process.Popen.return_value.poll.return_value = None
        process.run.return_value.stdout = 'fake QEMU'
        clock.time.side_effect = [0, 0, 1, 2]
        qs.main()

    check(f'{width}x{height} boot framebuffer geometry',
          boot_geometry == [qs.FB_BASE, 1, width * 4, width, height, 32])
    size = width * height * 4
    check(f'{width}x{height} periodic and final framebuffer requests',
          requests == [(name, qs.FB_BASE, size) for name in ('fb-snap.raw', 'fb.raw')],
          repr(requests))


def main():
    with tempfile.TemporaryDirectory(prefix='sweet-fb-stride-') as tmp:
        # 1. A wrapped ring: total > size, so the text starts mid-buffer
        # and wraps around (the sweetlog-extract rule).
        text = 'SWEET FB: swap 1 bpr 4608\n'
        d = os.path.join(tmp, 'wrap')
        os.makedirs(d)
        ring, total = ring_files(d, text, size=32, wrap_extra=10)
        recon = qs.ring_text(ring, struct.pack('<Q', total))
        check('ring_text reconstructs a wrapped ring',
              'SWEET FB: swap 1 bpr 4608' in recon,
              f'len={len(recon)}')

        # 2-5. Stride detection from the guest's own swap log.
        swaps = ('SWEET FB: display on\n'
                 'SWEET FB: swap 1 layer 0 surface 2 1125x2436 '
                 'fmt 0x42475241 bpr 4608 a 0,0 1125x2436 b 0,0 1125x2436\n'
                 'SWEET FB: swap 2 layer 0 surface 3 1125x2436 '
                 'fmt 0x42475241 bpr 4624 a 0,0 1125x2436 b 0,0 1125x2436\n')
        d = os.path.join(tmp, 'swaps')
        os.makedirs(d)
        ring_files(d, swaps)
        check('fb_stride keeps the panel stride over the source bpr',
              qs.fb_stride(d) == qs.FB_W * 4, f'rc={qs.fb_stride(d)}')

        d = os.path.join(tmp, 'boot')
        os.makedirs(d)
        ring_files(d, 'SWEET FB: display on\n')
        check('fb_stride uses the boot stride before any swap',
              qs.fb_stride(d) == qs.FB_W * 4)

        d = os.path.join(tmp, 'missing')
        os.makedirs(d)
        check('fb_stride falls back with no ring files',
              qs.fb_stride(d) == qs.FB_W * 4)

        d = os.path.join(tmp, 'torn')
        os.makedirs(d)
        ring_files(d, 'SWEET FB: swap 1 layer 0 surface 2 1125x2436 '
                      'fmt 0x42475241 bpr 999999\n')
        check('fb_stride refuses an implausible bpr',
              qs.fb_stride(d) == qs.FB_W * 4)

        check_capture_requests(tmp, None, 1125, 2436)
        check_capture_requests(tmp, '37x19', 37, 19)

        # 6-7. Decode a padded row: a red pixel at row 1, column 0.
        old_w, old_h, old_stride = qs.FB_W, qs.FB_H, qs.FB_STRIDE
        try:
            qs.FB_W, qs.FB_H, qs.FB_STRIDE = 16, 2, 64
            padded = bytearray(80 * 2)
            # BGRA bytes in memory: ff 00 00 ff is red in write_png's order.
            padded[80:84] = b'\x00\x00\xff\xff'
            good = os.path.join(tmp, 'padded.png')
            qs.write_png(good, bytes(padded), 80)
            rows = png_pixels(good)
            check('write_png uses the guest-reported padded stride',
                  rows[1][0] == (255, 0, 0), f'pixel={rows[1][0]}')
            bad = os.path.join(tmp, 'unpadded.png')
            qs.write_png(bad, bytes(padded), 64)
            rows = png_pixels(bad)
            check('the old 4500-style stride reads the wrong row',
                  rows[1][0] != (255, 0, 0), f'pixel={rows[1][0]}')

            short = os.path.join(tmp, 'short.png')
            try:
                qs.write_png(short, bytes(padded)[:80 + 12], 80)
                short_ok = os.path.getsize(short) > 0
                detail = ''
            except Exception as exc:  # noqa: BLE001 - the crash is the result
                short_ok = False
                detail = str(exc)[:80]
            check('write_png pads a short pmemsave instead of crashing',
                  short_ok, detail)

            # 8. fbcon glyph rows honour the same stride. One glyph whose
            # first scanline is all white, at row 0 column 0.
            font = bytearray(95 * 16)
            font[65 * 16] = 0xff          # chr(65) = 'A'
            qs.FB_H = 64
            glyph_raw = bytearray(80 * 64 + 80)
            for x in range(8):
                off = (1 * 32 + 0 * 2) * 80 + x * 8
                glyph_raw[off:off + 4] = b'\xff' * 4
            screen, _ = qs.decode_screen(bytes(glyph_raw), bytes(font), 80)
            screen_old, _ = qs.decode_screen(bytes(glyph_raw), bytes(font), 64)
            check('decode_screen uses the reported stride',
                  'A' in screen and 'A' not in screen_old,
                  f'new={screen.strip()[:20]!r} old={screen_old.strip()[:20]!r}')

        finally:
            qs.FB_W, qs.FB_H, qs.FB_STRIDE = old_w, old_h, old_stride

    passed = sum(1 for _, ok in results if ok)
    print(f'{len(results)} checks, {passed} passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
