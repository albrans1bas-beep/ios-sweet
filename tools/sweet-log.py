#!/usr/bin/env python3
"""Decode the SWEET persistent console log (kernel patch 0047).

  sweet-log.py AREA.bin [OUT.txt]

AREA.bin is the last (1 + ring/4096) device blocks of the userdata
partition as read by tools/sweet-log-pull.sh: block 0 is the header
("SWEETLOG", u32 version, u32 ring size, u64 total bytes, u64 flush seq),
the ring follows. Byte n of the console stream is at ring offset n % size.

The decoded text is always written as UTF-8 - to stdout and to OUT.txt.
OUT.txt is opened with newline='\n', so its bytes are identical to the
stdout bytes: the platform default would translate '\n' to '\r\n' on
Windows and break that parity (issue #15).
The ring can hold invalid UTF-8, which the decoder replaces with U+FFFD,
and on Windows stdout and open() default to cp1252, which cannot encode
U+FFFD: a plain write died with UnicodeEncodeError on exactly the log
this tool exists to decode (issue #9, Windows sweep).
"""
import struct, sys

data = open(sys.argv[1], 'rb').read()
magic, version, size, total, seq = struct.unpack_from('<8sIIQQ', data, 0)
if magic != b'SWEETLOG':
    sys.exit('no SWEETLOG header (log never flushed, or wrong area)')
ring = data[4096:4096 + size]
if total <= size:
    text = ring[:total]
else:
    start = total % size
    text = ring[start:] + ring[:start]
out = text.decode('utf-8', 'replace').replace('\r', '')
print(f'# version {version}, ring {size}, total {total} bytes, flush #{seq}'
      f'{" (wrapped: oldest bytes lost)" if total > size else ""}', file=sys.stderr)
if len(sys.argv) > 2:
    # newline='\n': OUT.txt must hold the same bytes stdout gets. The
    # platform default translates '\n' to '\r\n' on Windows, which broke
    # the byte-for-byte parity the suite checks (issue #15).
    open(sys.argv[2], 'w', encoding='utf-8', newline='\n').write(out)
else:
    # Write bytes, not str: stdout's encoding is the console code page on
    # Windows (cp1252), which cannot encode the U+FFFD the decoder emits.
    sys.stdout.buffer.write(out.encode('utf-8'))
