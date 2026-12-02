#!/usr/bin/env python3
"""Tests for tools/sweetlog-extract.py (W7 kernel ring dump).

The ring dump is what rootfs.yml turns into the readable console log
after a smoke run, and the boot report reads that log next, so the
wraparound reconstruction has to be exactly right: the valid span is
the last min(total, size) bytes ending at total, ring byte n lives at
n % size. No guest is needed: every check builds a small fake ring in
a temp dir and runs the CLI against it.

Checks:
  1.     a short log with no wrap comes back unchanged;
  2.     total == size returns the whole ring in order;
  3.     a once-wrapped ring returns the tail then the head;
  4.     a many-times-wrapped ring returns the last size bytes;
  5.     total 0 prints nothing and still exits 0;
  6.     total == size + 1 returns all but the oldest byte;
  7.     a size-1 ring returns the newest byte only;
  8-9.   file output writes the text and reports bytes/offset/total
         on stderr;
  10.    file output overwrites an existing file;
  11-12. no args / too many args print usage and exit nonzero;
  13-14. a missing ring / total file exits 2 with no traceback;
  15.    a truncated total file (< 8 bytes) exits 2, no traceback;
  16.    a total file longer than 8 bytes uses only the first 8;
  17.    non-UTF-8 bytes decode with replacement, no crash;
  18.    unicode text survives the round trip;
  19.    stdout mode prints nothing to stderr;
  20.    a 4 MiB ring (the real size) reconstructs its tail;
  21.    an empty ring file exits 2, no traceback.

Run: python tools/test_sweetlog_extract.py
"""
import os
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweetlog-extract.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def run_cli(args):
    return subprocess.run([sys.executable, TOOL] + args,
                          capture_output=True, text=True, timeout=60)


def build_ring(tmp, data, size):
    """Write a physical ring that holds `data` as its logical stream."""
    ring = bytearray(size)
    for n, b in enumerate(data):
        ring[n % size] = b
    ring_path = os.path.join(tmp, 'ring.bin')
    with open(ring_path, 'wb') as f:
        f.write(bytes(ring))
    total_path = os.path.join(tmp, 'total.bin')
    with open(total_path, 'wb') as f:
        f.write(struct.pack('<Q', len(data)))
    return ring_path, total_path


def main():
    with tempfile.TemporaryDirectory() as tmp:
        # 1: short log, no wrap
        ring, total = build_ring(tmp, b'hello\n', 16)
        r = run_cli([ring, total])
        check('a short log with no wrap comes back unchanged',
              r.returncode == 0 and r.stdout == 'hello\n', f'rc={r.returncode}')

        # 2: total == size
        ring, total = build_ring(tmp, b'ABCDEFGH', 8)
        r = run_cli([ring, total])
        check('total == size returns the whole ring in order',
              r.returncode == 0 and r.stdout == 'ABCDEFGH', repr(r.stdout))

        # 3: wrapped once
        ring, total = build_ring(tmp, b'0123456789AB', 8)
        r = run_cli([ring, total])
        check('a once-wrapped ring returns the tail then the head',
              r.returncode == 0 and r.stdout == '456789AB', repr(r.stdout))

        # 4: wrapped many times
        ring, total = build_ring(tmp, b'0123456789', 4)
        r = run_cli([ring, total])
        check('a many-times-wrapped ring returns the last size bytes',
              r.returncode == 0 and r.stdout == '6789', repr(r.stdout))

        # 5: total 0
        ring, total = build_ring(tmp, b'', 8)
        r = run_cli([ring, total])
        check('total 0 prints nothing and still exits 0',
              r.returncode == 0 and r.stdout == '', f'rc={r.returncode}')

        # 6: total == size + 1
        ring, total = build_ring(tmp, b'ABCDE', 4)
        r = run_cli([ring, total])
        check('total == size + 1 returns all but the oldest byte',
              r.returncode == 0 and r.stdout == 'BCDE', repr(r.stdout))

        # 7: size-1 ring
        ring, total = build_ring(tmp, b'ABCDE', 1)
        r = run_cli([ring, total])
        check('a size-1 ring returns the newest byte only',
              r.returncode == 0 and r.stdout == 'E', repr(r.stdout))

        # 8-9: file output
        out = os.path.join(tmp, 'out.txt')
        ring, total = build_ring(tmp, b'0123456789AB', 8)
        r = run_cli([ring, total, out])
        with open(out, encoding='utf-8') as f:
            text = f.read()
        check('file output writes the reconstructed text',
              r.returncode == 0 and text == '456789AB', repr(text))
        check('file output reports bytes, offset and total on stderr',
              r.stderr.strip() == f'{out}: 8 bytes from ring offset 4 (total 12)',
              r.stderr.strip())

        # 10: file output overwrites
        with open(out, 'w', encoding='utf-8') as f:
            f.write('stale content that is much longer than the log')
        r = run_cli([ring, total, out])
        with open(out, encoding='utf-8') as f:
            text = f.read()
        check('file output overwrites an existing file',
              r.returncode == 0 and text == '456789AB', repr(text))

        # 11-12: usage
        r = run_cli([])
        check('no args prints usage and exits nonzero',
              r.returncode != 0 and 'RING.bin' in r.stderr, f'rc={r.returncode}')
        r = run_cli([ring, total, out, 'extra'])
        check('too many args prints usage and exits nonzero',
              r.returncode != 0 and 'RING.bin' in r.stderr, f'rc={r.returncode}')

        # 13-14: missing inputs exit 2, no traceback
        r = run_cli([os.path.join(tmp, 'nope.bin'), total])
        check('a missing ring file exits 2 with no traceback',
              r.returncode == 2 and 'Traceback' not in r.stderr, f'rc={r.returncode}')
        r = run_cli([ring, os.path.join(tmp, 'nope.bin')])
        check('a missing total file exits 2 with no traceback',
              r.returncode == 2 and 'Traceback' not in r.stderr, f'rc={r.returncode}')

        # 15: truncated total file
        short = os.path.join(tmp, 'short.bin')
        with open(short, 'wb') as f:
            f.write(b'\x05\x00\x00')
        r = run_cli([ring, short])
        check('a truncated total file exits 2, no traceback',
              r.returncode == 2 and 'Traceback' not in r.stderr, f'rc={r.returncode}')

        # 16: total file longer than 8 bytes
        long_total = os.path.join(tmp, 'long.bin')
        with open(long_total, 'wb') as f:
            f.write(struct.pack('<Q', 5) + b'junkjunk')
        ring5 = os.path.join(tmp, 'ring5.bin')
        with open(ring5, 'wb') as f:
            f.write(b'ABCDE')
        r = run_cli([ring5, long_total])
        check('a total file longer than 8 bytes uses only the first 8',
              r.returncode == 0 and r.stdout == 'ABCDE', repr(r.stdout))

        # 17: non-UTF-8 bytes
        ring, total = build_ring(tmp, b'A\xff\xfeB\n', 16)
        r = run_cli([ring, total])
        check('non-UTF-8 bytes decode with replacement, no crash',
              r.returncode == 0 and r.stdout == 'A\ufffd\ufffdB\n', repr(r.stdout))

        # 18: unicode text
        ring, total = build_ring(tmp, 'SpringBoard: بدء التشغيل ✓\n'.encode(), 64)
        r = run_cli([ring, total])
        check('unicode text survives the round trip',
              r.returncode == 0 and r.stdout == 'SpringBoard: بدء التشغيل ✓\n',
              repr(r.stdout))

        # 19: stdout mode prints nothing to stderr
        ring, total = build_ring(tmp, b'quiet\n', 16)
        r = run_cli([ring, total])
        check('stdout mode prints nothing to stderr',
              r.returncode == 0 and r.stderr == '', repr(r.stderr))

        # 20: real-size ring
        data = (b'Darwin Kernel Version 21.0.0\n' * 100
                + b'last line\n')
        ring, total = build_ring(tmp, data, 4 * 1024 * 1024)
        r = run_cli([ring, total])
        check('a 4 MiB ring (the real size) reconstructs its tail',
              r.returncode == 0 and r.stdout.encode() == data,
              f'rc={r.returncode} len={len(r.stdout)}')

        # 21: empty ring file
        empty = os.path.join(tmp, 'empty.bin')
        with open(empty, 'wb') as f:
            pass
        total8 = os.path.join(tmp, 'total8.bin')
        with open(total8, 'wb') as f:
            f.write(struct.pack('<Q', 3))
        r = run_cli([empty, total8])
        check('an empty ring file exits 2, no traceback',
              r.returncode == 2 and 'Traceback' not in r.stderr, f'rc={r.returncode}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
