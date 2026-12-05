#!/usr/bin/env python3
"""Framebuffer-stride regression tests for tools/qemu-sweet.py (issue #69).

Rootfs run 101 booted the guest (`exec SpringBoard`, `SWEET FB: display on`,
20/20 guest checks, no panic) but every fb-*.png was black. The guest's
own ring said why: after display on, backboardd swaps to surfaces with
`bpr 4608`, while the launcher decoded every row with the boot surface's
4500-byte stride. Each row was offset by 108 bytes, so the panel was
scrambled into black. This suite pins the repair:

  1. ring_text reconstructs a wrapped kernel ring (sweetlog-extract rule);
  2. fb_stride takes the last `bpr` from the guest's swap lines;
  3. fb_stride falls back to the boot stride before the first swap;
  4. fb_stride falls back when no ring was pmemsaved;
  5. fb_stride refuses a torn/nonsense bpr;
  6. write_png decodes a padded row at the stride the guest reports;
  7. the same image decoded with the old 4500-style stride is wrong;
  8. decode_screen honours the reported stride for fbcon glyph rows.
  9. the pmemsave covers the widest stride fb_stride() accepts: the old
     save rounded the width to 16 px (4544 bytes for a 1125 panel) while
     the guest reports bpr 4608, so write_png died on the last rows and
     rootfs run 47319157477 died at its first snapshot (issue #69).

Pure Python, no QEMU and no display, so it runs on both CI hosts.
"""
import importlib.util
import os
import struct
import sys
import tempfile
import zlib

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

        check('FB_STRIDE_MAX covers the 64-pixel padded bpr (run 106)',
              qs.FB_STRIDE_MAX >= 4608, f'max={qs.FB_STRIDE_MAX}')

        # 6-7. Decode a padded row: a red pixel at row 1, column 0.
        old_w, old_h, old_stride = qs.FB_W, qs.FB_H, qs.FB_STRIDE
        old_stride_max = qs.FB_STRIDE_MAX
        try:
            qs.FB_W, qs.FB_H, qs.FB_STRIDE = 16, 2, 64
            qs.FB_STRIDE_MAX = qs.FB_W * 8   # mirrors main()'s --panel update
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

            # 9. The pmemsave must cover the widest stride fb_stride()
            # accepts. A 16 px panel reports a padded stride of 80 here,
            # the same shape as 4500 -> 4608 on the real panel.
            guest_stride = 80
            frame = bytearray(qs.FB_STRIDE_MAX * qs.FB_H)
            frame[(qs.FB_H - 1) * guest_stride:
                  (qs.FB_H - 1) * guest_stride + 4] = b'\x00\x00\xff\xff'
            last = os.path.join(tmp, 'last-row.png')
            qs.write_png(last, bytes(frame), guest_stride)
            rows = png_pixels(last)
            check('pmemsave covers the widest accepted stride',
                  rows[-1][0] == (255, 0, 0), f'pixel={rows[-1][0]}')
            old_save = (max(qs.FB_STRIDE,
                            ((qs.FB_W + 15) // 16) * 16 * 4)
                        * qs.FB_H)
            check('the old 16 px-rounded save is shorter than the padded frame',
                  old_save < guest_stride * qs.FB_H,
                  f'old={old_save} need={guest_stride * qs.FB_H}')
        finally:
            qs.FB_W, qs.FB_H, qs.FB_STRIDE = old_w, old_h, old_stride
            qs.FB_STRIDE_MAX = old_stride_max

        # 10. Issue #113: the pmemsaves must ask for the panel, not the old
        # double-size window. The decoder always uses the panel stride now,
        # so FB_STRIDE_MAX * FB_H read 10.9 MB past the panel on every frame.
        src = open(qs.__file__, encoding='utf-8').read()
        check('both pmemsaves request FB_STRIDE * FB_H, not FB_STRIDE_MAX (#113)',
              src.count('(FB_BASE, FB_STRIDE * FB_H,') == 2
              and 'FB_STRIDE_MAX * FB_H' not in src,
              f'panel_saves={src.count("(FB_BASE, FB_STRIDE * FB_H,")}')

        # 11. Issue #111: the copy trace must report the first byte the
        # memcpy reads, not the surface base, when offset/sx/sy are nonzero.
        fbdbg_path = os.path.join(os.path.dirname(os.path.abspath(
            qs.__file__)), '..', 'xnu', 'patches', '0099-sweet-fbdbg.patch')
        fbdbg = open(fbdbg_path, encoding='utf-8').read()
        fbdbg_live = '\n'.join(ln for ln in fbdbg.splitlines()
                               if not ln.startswith('-'))
        check('the copy trace and the memcpy share the first-row pointer (#111)',
              'uint64_t src0 = src + s->offset +' in fbdbg_live
              and '(const void *)(src0 + (uint64_t)y * s->bytesPerRow)' in fbdbg_live
              and 'src0 0x%llx' in fbdbg_live
              and '(const void *)(src + s->offset + (uint64_t)(sy + y)'
              not in fbdbg_live)

    passed = sum(1 for _, ok in results if ok)
    print(f'{len(results)} checks, {passed} passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
