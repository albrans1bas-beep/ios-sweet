#!/usr/bin/env python3
"""Tests for tools/sparsediff.py (Android sparse diff writer).

The diff is what turns an edited partition image into a small file
`fastboot flash` can push instead of the whole image, so the chunks
have to be exactly right: differing blocks become RAW chunks holding
the NEW bytes, everything else is DONT_CARE, runs merge, and the
header carries the real block size, block count and chunk count. No
guest is needed: every check builds small fake images in a temp dir
and runs the CLI against them, with a tiny --block so the images stay
small.

Checks:
  1.     identical images give one DONT_CARE chunk and report 0 changed;
  2.     a changed middle block gives DC, RAW, DC with the NEW bytes;
  3.     all blocks changed give a single RAW chunk holding NEW;
  4.     alternating changes give one chunk per run and count 2 runs;
  5.     only the first block changed gives RAW then DONT_CARE;
  6.     only the last block changed gives DONT_CARE then RAW;
  7.     --block is honoured in the header;
  8.     the header fields are exact (magic, version, sizes, checksum);
  9.     chunk total sizes are 12 + payload for RAW, 12 for DONT_CARE;
  10.    applying the RAW chunks to OLD rebuilds NEW byte for byte;
  11.    empty images give a header-only file with 0 chunks;
  12.    a changed single-block image gives one RAW chunk;
  13.    an identical single-block image gives one DONT_CARE chunk;
  14.    the MiB figure in the report uses the changed blocks;
  15-16. size mismatch / size not a multiple of the block fail with
         a message and no traceback;
  17-18. a missing OLD / NEW file exits 2 with a one-line message
         and no traceback;
  19.    --block 0 exits nonzero with no traceback;
  20.    no args prints usage and exits nonzero;
  21.    the chunk stream ends exactly at the end of the file.

Run: python tools/test_sparsediff.py
"""
import os
import struct
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sparsediff.py')

MAGIC = 0xed26ff3a
RAW, DONT_CARE = 0xcac1, 0xcac3
BLOCK = 16

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def run_cli(args):
    return subprocess.run([sys.executable, TOOL] + args,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)


def write_image(path, blocks):
    with open(path, 'wb') as f:
        for b in blocks:
            f.write(bytes([b]) * BLOCK)


def parse_sparse(path):
    """Return (header tuple, [(type, blocks, total_sz, payload)], end, size)."""
    with open(path, 'rb') as f:
        data = f.read()
    header = struct.unpack_from('<IHHHHIIII', data, 0)
    _magic, _major, _minor, fhsz, chsz, _blk, _nblks, nchunks, _cksum = header
    chunks = []
    off = fhsz
    for _ in range(nchunks):
        ctype, _res, csz, tsz = struct.unpack_from('<HHII', data, off)
        payload = data[off + chsz:off + tsz] if ctype == RAW else b''
        chunks.append((ctype, csz, tsz, payload))
        off += tsz
    return header, chunks, off, len(data)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        old = os.path.join(tmp, 'old.bin')
        new = os.path.join(tmp, 'new.bin')
        out = os.path.join(tmp, 'out.simg')

        # 1: identical images -> one DONT_CARE chunk, 0 changed.
        write_image(old, [0x41, 0x42, 0x43, 0x44])
        write_image(new, [0x41, 0x42, 0x43, 0x44])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        header, chunks, end, size = parse_sparse(out)
        check('identical images give one DONT_CARE chunk',
              r.returncode == 0 and chunks == [(DONT_CARE, 4, 12, b'')]
              and r.stdout.strip() == f'{out}: 0 of 4 blocks changed (0 MiB) in 0 runs'
              and r.stderr == '' and size == 40,
              f'rc={r.returncode} chunks={chunks} stdout={r.stdout.strip()!r}')

        # 2: one changed middle block -> DC, RAW, DC with the NEW bytes.
        write_image(new, [0x41, 0x42, 0x99, 0x44])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        header, chunks, end, size = parse_sparse(out)
        check('a changed middle block gives DC, RAW, DC with the NEW bytes',
              r.returncode == 0
              and [(c, n) for c, n, _t, _p in chunks] ==
                  [(DONT_CARE, 2), (RAW, 1), (DONT_CARE, 1)]
              and chunks[1][3] == bytes([0x99]) * BLOCK
              and r.stdout.strip() == f'{out}: 1 of 4 blocks changed (0 MiB) in 1 runs',
              f'chunks={[(c, n) for c, n, _t, _p in chunks]} stdout={r.stdout.strip()!r}')

        # 3: all blocks changed -> a single RAW chunk holding NEW.
        write_image(new, [0x51, 0x52, 0x53, 0x54])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        header, chunks, end, size = parse_sparse(out)
        check('all blocks changed give a single RAW chunk holding NEW',
              r.returncode == 0 and chunks == [(RAW, 4, 12 + 4 * BLOCK,
                                                 open(new, 'rb').read())]
              and 'in 1 runs' in r.stdout,
              f'chunks={[(c, n) for c, n, _t, _p in chunks]}')

        # 4: alternating changes -> one chunk per run, 2 runs.
        write_image(new, [0x91, 0x42, 0x93, 0x44])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        header, chunks, end, size = parse_sparse(out)
        check('alternating changes give one chunk per run and count 2 runs',
              r.returncode == 0
              and [(c, n) for c, n, _t, _p in chunks] ==
                  [(RAW, 1), (DONT_CARE, 1), (RAW, 1), (DONT_CARE, 1)]
              and header[7] == 4
              and r.stdout.strip() == f'{out}: 2 of 4 blocks changed (0 MiB) in 2 runs',
              f'chunks={[(c, n) for c, n, _t, _p in chunks]} stdout={r.stdout.strip()!r}')

        # 5: only the first block changed.
        write_image(new, [0x91, 0x42, 0x43, 0x44])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        _h, chunks, _e, _s = parse_sparse(out)
        check('only the first block changed gives RAW then DONT_CARE',
              [(c, n) for c, n, _t, _p in chunks] == [(RAW, 1), (DONT_CARE, 3)],
              f'chunks={[(c, n) for c, n, _t, _p in chunks]}')

        # 6: only the last block changed.
        write_image(new, [0x41, 0x42, 0x43, 0x94])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        _h, chunks, _e, _s = parse_sparse(out)
        check('only the last block changed gives DONT_CARE then RAW',
              [(c, n) for c, n, _t, _p in chunks] == [(DONT_CARE, 3), (RAW, 1)],
              f'chunks={[(c, n) for c, n, _t, _p in chunks]}')

        # 7: --block is honoured in the header.
        r = run_cli([old, new, out, '--block', '8'])
        header, _c, _e, _s = parse_sparse(out)
        check('--block is honoured in the header',
              r.returncode == 0 and header[5] == 8 and header[6] == 8,
              f'blk_sz={header[5]} total_blks={header[6]}')

        # 8: the header fields are exact.
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        header, _c, _e, _s = parse_sparse(out)
        check('the header fields are exact',
              header == (MAGIC, 1, 0, 28, 12, BLOCK, 4, 2, 0),
              f'header={header}')

        # 9: chunk total sizes are 12 + payload for RAW, 12 for DONT_CARE.
        _h, chunks, _e, _s = parse_sparse(out)
        check('chunk total sizes are 12 + payload for RAW, 12 for DONT_CARE',
              all((tsz == 12 + n * BLOCK) if c == RAW else (tsz == 12)
                  for c, n, tsz, _p in chunks),
              f'chunks={[(c, n, t) for c, n, t, _p in chunks]}')

        # 10: applying the RAW chunks to OLD rebuilds NEW byte for byte.
        write_image(new, [0x91, 0x42, 0x93, 0x94])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        _h, chunks, _e, _s = parse_sparse(out)
        rebuilt = bytearray(open(old, 'rb').read())
        pos = 0
        for ctype, count, _tsz, payload in chunks:
            if ctype == RAW:
                rebuilt[pos * BLOCK:(pos + count) * BLOCK] = payload
            pos += count
        check('applying the RAW chunks to OLD rebuilds NEW byte for byte',
              bytes(rebuilt) == open(new, 'rb').read(),
              f'rebuilt {len(rebuilt)} bytes')

        # 11: empty images give a header-only file with 0 chunks.
        empty_old = os.path.join(tmp, 'empty-old.bin')
        empty_new = os.path.join(tmp, 'empty-new.bin')
        open(empty_old, 'wb').close()
        open(empty_new, 'wb').close()
        r = run_cli([empty_old, empty_new, out, '--block', str(BLOCK)])
        header, chunks, end, size = parse_sparse(out)
        check('empty images give a header-only file with 0 chunks',
              r.returncode == 0 and header[6] == 0 and header[7] == 0
              and chunks == [] and size == 28
              and r.stdout.strip() == f'{out}: 0 of 0 blocks changed (0 MiB) in 0 runs',
              f'rc={r.returncode} size={size} stdout={r.stdout.strip()!r}')

        # 12: a changed single-block image gives one RAW chunk.
        write_image(old, [0x41])
        write_image(new, [0x42])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        _h, chunks, _e, _s = parse_sparse(out)
        check('a changed single-block image gives one RAW chunk',
              chunks == [(RAW, 1, 12 + BLOCK, bytes([0x42]) * BLOCK)],
              f'chunks={chunks}')

        # 13: an identical single-block image gives one DONT_CARE chunk.
        write_image(new, [0x41])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        _h, chunks, _e, _s = parse_sparse(out)
        check('an identical single-block image gives one DONT_CARE chunk',
              chunks == [(DONT_CARE, 1, 12, b'')],
              f'chunks={chunks}')

        # 14: the MiB figure uses the changed blocks.
        big_old = os.path.join(tmp, 'big-old.bin')
        big_new = os.path.join(tmp, 'big-new.bin')
        with open(big_old, 'wb') as f:
            f.write(b'\x00' * (4 * 1048576))
        with open(big_new, 'wb') as f:
            f.write(b'\x00' * 1048576 + b'\x01' * 1048576
                    + b'\x00' * 1048576 + b'\x02' * 1048576)
        r = run_cli([big_old, big_new, out, '--block', '1048576'])
        check('the MiB figure in the report uses the changed blocks',
              r.returncode == 0
              and r.stdout.strip() == f'{out}: 2 of 4 blocks changed (2 MiB) in 2 runs',
              f'stdout={r.stdout.strip()!r}')

        # 15: size mismatch fails with a message and no traceback.
        short = os.path.join(tmp, 'short.bin')
        write_image(old, [0x41, 0x42, 0x43, 0x44])
        with open(short, 'wb') as f:
            f.write(b'\x41' * 48)
        r = run_cli([old, short, out, '--block', str(BLOCK)])
        check('size mismatch fails with a message and no traceback',
              r.returncode != 0 and 'same size' in r.stderr
              and 'Traceback' not in r.stderr,
              f'rc={r.returncode} stderr={r.stderr.strip()!r}')

        # 16: size not a multiple of the block fails the same way.
        odd = os.path.join(tmp, 'odd.bin')
        with open(odd, 'wb') as f:
            f.write(b'\x41' * 40)
        r = run_cli([old, odd, out, '--block', str(BLOCK)])
        check('size not a multiple of the block fails with no traceback',
              r.returncode != 0 and 'same size' in r.stderr
              and 'Traceback' not in r.stderr,
              f'rc={r.returncode} stderr={r.stderr.strip()!r}')

        # 17: a missing OLD file exits 2 with a one-line message, no traceback.
        r = run_cli([os.path.join(tmp, 'no-such-old.bin'), new, out,
                     '--block', str(BLOCK)])
        check('a missing OLD file exits 2 with a one-line message, no traceback',
              r.returncode == 2 and 'no-such-old.bin' in r.stderr
              and 'Traceback' not in r.stderr and r.stderr.count('\n') == 1,
              f'rc={r.returncode} stderr={r.stderr.strip()!r}')

        # 18: a missing NEW file exits 2 the same way.
        r = run_cli([old, os.path.join(tmp, 'no-such-new.bin'), out,
                     '--block', str(BLOCK)])
        check('a missing NEW file exits 2 with a one-line message, no traceback',
              r.returncode == 2 and 'no-such-new.bin' in r.stderr
              and 'Traceback' not in r.stderr and r.stderr.count('\n') == 1,
              f'rc={r.returncode} stderr={r.stderr.strip()!r}')

        # 19: --block 0 exits nonzero with no traceback.
        r = run_cli([old, new, out, '--block', '0'])
        check('--block 0 exits nonzero with no traceback',
              r.returncode != 0 and 'Traceback' not in r.stderr,
              f'rc={r.returncode} stderr={r.stderr.strip()!r}')

        # 20: no args prints usage and exits nonzero.
        r = run_cli([])
        check('no args prints usage and exits nonzero',
              r.returncode != 0 and 'usage' in r.stderr.lower(),
              f'rc={r.returncode}')

        # 21: the chunk stream ends exactly at the end of the file.
        write_image(new, [0x91, 0x42, 0x93, 0x44])
        r = run_cli([old, new, out, '--block', str(BLOCK)])
        _h, _c, end, size = parse_sparse(out)
        check('the chunk stream ends exactly at the end of the file',
              r.returncode == 0 and end == size,
              f'end={end} size={size}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
