#!/usr/bin/env python3
"""Reconstruct the SWEET console log from a QEMU pmemsave of the kernel ring.

qemu-sweet.py --dump-symbol sweet_log_ring:0x400000 --dump-symbol sweet_log_total:8
writes sweet_log_ring.bin (the 4 MiB ring, patch 0047 sweet_ufs.c) and
sweet_log_total.bin (the u64 byte counter). ring byte n lives at n % size,
so the valid span is the last min(total, size) bytes ending at total.

  sweetlog-extract.py RING.bin TOTAL.bin [OUT.txt]

Prints the log to stdout when OUT.txt is omitted. The decoded text is
always written as UTF-8 — to stdout and to OUT.txt. The ring can hold
invalid UTF-8, which the decoder replaces with U+FFFD, and on Windows
stdout defaults to cp1252, which cannot encode U+FFFD: a plain write
died with UnicodeEncodeError on exactly the log this tool exists to
decode (issue #9, Windows sweep)."""
import struct
import sys


def main():
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    try:
        with open(sys.argv[1], 'rb') as f:
            ring = f.read()
        with open(sys.argv[2], 'rb') as f:
            total_bytes = f.read(8)
        if len(total_bytes) < 8:
            raise ValueError('total file is shorter than 8 bytes')
        total = struct.unpack('<Q', total_bytes)[0]
    except OSError as e:
        print(f'sweetlog-extract: {e}', file=sys.stderr)
        sys.exit(2)
    except (struct.error, ValueError) as e:
        print(f'sweetlog-extract: bad total file: {e}', file=sys.stderr)
        sys.exit(2)
    size = len(ring)
    if size == 0:
        print('sweetlog-extract: empty ring file', file=sys.stderr)
        sys.exit(2)
    span = min(total, size)
    start = (total - span) % size
    data = ring[start:start + span]
    if len(data) < span:
        data += ring[:span - len(data)]
    text = data.decode('utf-8', 'replace')
    if len(sys.argv) == 4:
        open(sys.argv[3], 'w', encoding='utf-8').write(text)
        print(f'{sys.argv[3]}: {span} bytes from ring offset {start} (total {total})',
              file=sys.stderr)
    else:
        # Write bytes, not str: stdout's encoding is the console code page on
        # Windows (cp1252), which cannot encode the U+FFFD the decoder emits.
        sys.stdout.buffer.write(text.encode('utf-8'))


if __name__ == '__main__':
    main()
