#!/usr/bin/env python3
"""Unpack an Android boot image header v0-v2 into kernel/ramdisk/second/dtb + header.txt.

Usage: unpack_bootv2.py BOOT.IMG OUTDIR

Exit codes: 0 ok, 2 input error (wrong arguments, missing file, not an
Android boot image, a header too short for its version, page_size 0,
or a part truncated by a short file) — one line on stderr, no traceback.
"""
import struct, sys, os


def fail(msg):
    print("unpack_bootv2: %s" % msg, file=sys.stderr)
    return 2


def main(argv):
    if len(argv) != 3:
        return fail("usage: unpack_bootv2.py BOOT.IMG OUTDIR")
    src, out = argv[1], argv[2]
    try:
        b = open(src, 'rb').read()
    except OSError as e:
        return fail("cannot read %s: %s" % (src, e.strerror or e))
    if len(b) < 48:
        return fail("%s: header too short (%d bytes)" % (src, len(b)))
    if b[:8] != b'ANDROID!':
        return fail("%s: not an Android boot image (bad magic)" % src)
    (ks, ka, rs, ra, ss, sa, ta, ps, ver, osv) = struct.unpack_from('<10I', b, 8)
    if ps == 0:
        return fail("%s: page_size is 0" % src)
    if ver >= 1 and len(b) < 1648:
        return fail("%s: header too short for v1 (%d bytes)" % (src, len(b)))
    if ver >= 2 and len(b) < 1660:
        return fail("%s: header too short for v2 (%d bytes)" % (src, len(b)))
    cmd = b[64:64+512].split(b'\0')[0] + b[608:608+1024].split(b'\0')[0]
    info = dict(kernel_size=ks, kernel_addr=hex(ka), ramdisk_size=rs, ramdisk_addr=hex(ra),
                second_size=ss, tags_addr=hex(ta), page_size=ps, header_version=ver,
                os_version=hex(osv), name=b[48:64].split(b'\0')[0].decode('utf-8', 'replace'), cmdline=cmd.decode('utf-8', 'replace'))
    rnd = lambda n: (n + ps - 1) // ps * ps
    off = ps
    parts = [('kernel', ks), ('ramdisk', rs), ('second', ss)]
    if ver >= 1:
        rds, rdo, hs = struct.unpack_from('<IQI', b, 1632)
        parts.append(('recovery_dtbo', rds)); info['header_size'] = hs
    if ver >= 2:
        ds, da = struct.unpack_from('<IQ', b, 1648)
        parts.append(('dtb', ds)); info['dtb_addr'] = hex(da)
    # Lay out first, so a truncated file fails before anything is written.
    layout = []
    for name, sz in parts:
        layout.append((name, sz, off))
        info[name + '_offset'] = off
        off += rnd(sz)
    need = max((at + sz for _n, sz, at in layout), default=0)
    if len(b) < need:
        return fail("%s: file too short (%d bytes, parts end at %d)" % (src, len(b), need))
    os.makedirs(out, exist_ok=True)
    for name, sz, at in layout:
        if sz:
            open(os.path.join(out, name), 'wb').write(b[at:at+sz])
    # The name/cmdline come from raw header bytes decoded with 'replace',
    # so they can hold U+FFFD, which a Windows cp1252 console cannot
    # encode. Name the codec on both the file and the stdout dump so a
    # non-UTF-8 name is a written file, not a crash (issue #9).
    with open(os.path.join(out, 'header.txt'), 'w',
              encoding='utf-8', errors='replace') as f:
        for k, v in info.items():
            f.write('%s: %s\n' % (k, v))
    with open(os.path.join(out, 'header.txt'),
              encoding='utf-8', errors='replace') as f:
        text = f.read()
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
