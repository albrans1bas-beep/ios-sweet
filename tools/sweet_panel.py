"""Panel classification for live framebuffer probes and archived PNGs."""
import struct
import zlib


def lock_sample_y(height):
    return int(height * 0.885)


def lock_screen_row(row, panel_w, channels):
    """1 when the frame looks like the iOS lock screen.

    The lock screen carries a narrow, centred, low-saturation "Emergency"
    pill near the bottom; the home screen's dock is much wider (or absent
    on a page without one). A guest stuck on the "iPhone Unavailable"
    lockout screen matches this too, and that frame is exactly why a
    20-45% lit band must never be accepted as the home screen by itself
    (#5: the old SBDeviceLockBlocked=True pref put every CI boot there).
    """
    best_width = best_start = 0
    run_start = None
    for x in range(panel_w):
        o = x * channels
        if o + 2 >= len(row):
            break
        b, g, r = row[o], row[o + 1], row[o + 2]
        bright = (r + g + b) // 3
        sat = max(r, g, b) - min(r, g, b)
        hit = bright > 55 and sat < 25
        if hit and run_start is None:
            run_start = x
        elif not hit and run_start is not None:
            if x - run_start > best_width:
                best_width, best_start = x - run_start, run_start
            run_start = None
    if run_start is not None and panel_w - run_start > best_width:
        best_width, best_start = panel_w - run_start, run_start
    centre = best_start + best_width / 2.0
    return 1 if (0.12 * panel_w <= best_width <= 0.5 * panel_w
                 and abs(centre - panel_w / 2.0) <= 0.12 * panel_w) else 0


def png_panel_state(path, threshold=16, step=8):
    """Return the lock flag and the lit fraction (the share of
    sampled pixels with any channel above threshold). Stdlib
    only. The launcher writes 8-bit RGB(A) with filter 0
    per row (tools/qemu-sweet.py write_png); every PNG
    filter type is unfiltered here so a differently
    encoded frame is still read right, and anything else
    is refused loudly rather than decoded wrong."""
    with open(path, 'rb') as frame:
        raw = frame.read()
    if raw[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError(f'{path}: not a PNG')
    pos, idat, width, height, ctype = 8, b'', 0, 0, 0
    while pos < len(raw):
        ln, typ = struct.unpack_from('>I4s', raw, pos)
        chunk = raw[pos + 8:pos + 8 + ln]
        if typ == b'IHDR':
            width, height, depth, ctype, _, _, _ = struct.unpack('>IIBBBBB', chunk)
            if depth != 8 or ctype not in (2, 6):
                raise ValueError(f'{path}: unsupported PNG (depth {depth}, colour {ctype})')
        elif typ == b'IDAT':
            idat += chunk
        elif typ == b'IEND':
            break
        pos += 12 + ln
    channels = 3 if ctype == 2 else 4
    stride = width * channels
    scan = zlib.decompress(idat)
    lit = total = 0
    sample_y = lock_sample_y(height)
    locked = False
    prev = bytearray(stride)
    for y in range(height):
        base = y * (stride + 1)
        row = bytearray(scan[base + 1:base + 1 + stride])
        f = scan[base]
        if f == 1:
            for i in range(channels, stride):
                row[i] = (row[i] + row[i - channels]) & 0xff
        elif f == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xff
        elif f == 3:
            for i in range(stride):
                a = row[i - channels] if i >= channels else 0
                row[i] = (row[i] + ((a + prev[i]) >> 1)) & 0xff
        elif f == 4:
            for i in range(stride):
                a = row[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xff
        elif f != 0:
            raise ValueError(f'{path}: unknown PNG filter {f} on row {y}')
        if y == sample_y:
            locked = lock_screen_row(row, width, channels)
        if y % step == 0:
            for x in range(0, width, step):
                o = x * channels
                if row[o] > threshold or row[o + 1] > threshold or row[o + 2] > threshold:
                    lit += 1
                total += 1
        prev = row
    return locked, 100.0 * lit / max(1, total)
