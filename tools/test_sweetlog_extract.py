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
  21.    an empty ring file exits 2, no traceback;
  22-23. the same non-UTF-8 and unicode rings under a cp1252 stdout
         (the Windows console encoding, issue #9): the tool writes
         UTF-8 bytes, so the U+FFFD / Arabic / check-mark text still
         comes back instead of dying with UnicodeEncodeError.
  24.    file output to a non-ASCII path under a cp1252 child
         reports the path exactly on stderr (issue #17).
  25.    a handler-only PYTHONIOENCODING (':replace', no codec
         named) still decodes the file-output status line (issue #23).
  26.    the same non-ASCII file output with the child running
         under a temp directory whose name cp1252 cannot spell
         (issue #24): the status line names the relative path, so
         the temp directory's spelling never reaches stderr.

Run: python tools/test_sweetlog_extract.py
"""
import locale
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
    # Details can hold U+FFFD / Arabic / check-mark text from the tool's
    # output; print them ASCII-escaped, or the suite itself dies writing
    # to a cp1252 console on Windows (the old sweet-log suite's print
    # died exactly this way, issue #9).
    safe = detail.encode('ascii', 'backslashreplace').decode('ascii')
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{safe}]' if safe else ''))


def child_text_encoding(env):
    """The encoding the child's text stderr uses.

    PYTHONIOENCODING wins when it names a codec (it may carry an
    error handler after a colon, e.g. 'cp1252:replace') — a named
    codec beats PYTHONUTF8=1 for the standard streams. A
    handler-only setting like ':replace' names no codec at all, so
    only use the explicit name when it is nonempty — splitting it
    and decoding with '' dies with LookupError (issue #23).

    With no codec named, PYTHONUTF8=1 forces UTF-8; otherwise the
    child uses its locale encoding — not the parent's
    sys.stderr.encoding, which reflects the parent's own
    PYTHONIOENCODING override. When the parent runs under
    PYTHONIOENCODING=cp1252:replace and the child under ':replace',
    the child's stderr is UTF-8 (the C.UTF-8 locale) while the
    parent's is cp1252, so decoding the child's status line as cp1252
    turns 'café' into 'cafÃ©' and the exact-match check fails
    (issue #29). The child is always captured through a pipe here,
    so the locale encoding is what its text stderr uses on Windows
    too — a captured stream never sees the console code page.
    """
    override = env.get('PYTHONIOENCODING')
    if override:
        codec = override.split(':')[0]
        if codec:
            return codec
    if env.get('PYTHONUTF8') == '1':
        return 'utf-8'
    return locale.getpreferredencoding(False) or 'utf-8'


def as_stderr_renders(text, env):
    """How a path appears in the child's text stderr.

    Python writes sys.stderr with errors='backslashreplace', so a path holding
    characters the console code page cannot represent arrives as \u062a-style
    escapes rather than the characters themselves. Comparing the raw path against
    that stream can only fail (issue #24: a non-Western temp directory).
    """
    enc = child_text_encoding(env)
    return text.encode(enc, 'backslashreplace').decode(enc)


def run_cli(args, env=None, cwd=None):
    """Run the tool; return a CompletedProcess with str stdout/stderr.

    The two streams are different protocols and must be decoded
    separately. The tool writes UTF-8 bytes to stdout, so decode that
    as UTF-8 always: under a cp1252 locale the default decode would
    turn the U+FFFD the tool emits into mojibake and the replacement
    check would fail even with the tool fixed. The file-output status
    goes through Python's text stderr, so it arrives in the child's
    text-stream encoding (the console code page on Windows, or
    PYTHONIOENCODING when set) — decode stderr with that encoding, or
    a cp1252 byte like the e-acute in an accented path decodes to
    U+FFFD and the exact-match check falsely fails (issue #17).
    """
    run_env = dict(os.environ)
    if env:
        run_env.update(env)
    r = subprocess.run([sys.executable, TOOL] + args,
                       capture_output=True, timeout=60, env=run_env, cwd=cwd)
    r.stdout = r.stdout.decode('utf-8', 'replace')
    r.stderr = r.stderr.decode(child_text_encoding(run_env), 'replace')
    return r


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
              r.stderr.strip() == as_stderr_renders(
                  f'{out}: 8 bytes from ring offset 4 (total 12)', os.environ),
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

        # 22-23: the same invalid-UTF-8 and unicode rings under a Windows
        # stdout encoding — the tool writes UTF-8 bytes, so the text still
        # comes back instead of dying with UnicodeEncodeError (issue #9).
        ring, total = build_ring(tmp, b'A\xff\xfeB\n', 16)
        r = run_cli([ring, total], env={'PYTHONIOENCODING': 'cp1252'})
        check('non-UTF-8 bytes still decode under a cp1252 stdout',
              r.returncode == 0 and r.stdout == 'A\ufffd\ufffdB\n', repr(r.stdout))
        ring, total = build_ring(tmp, 'SpringBoard: بدء التشغيل ✓\n'.encode(), 64)
        r = run_cli([ring, total], env={'PYTHONIOENCODING': 'cp1252'})
        check('unicode text still round-trips under a cp1252 stdout',
              r.returncode == 0 and r.stdout == 'SpringBoard: بدء التشغيل ✓\n',
              repr(r.stdout))

        # 24: file output to a non-ASCII path under a cp1252 child:
        # the status line goes through text stderr, so it arrives in
        # cp1252; the suite must read the accented path back exactly
        # instead of replacing it with U+FFFD (issue #17). The out
        # path is relative to the temp dir, which is also the child
        # cwd: the tool prints argv[3] verbatim, so the status line
        # names only the relative path and never the temp directory's
        # spelling — a temp dir cp1252 cannot spell (issue #24)
        # cannot corrupt the comparison.
        cafe = os.path.join(tmp, 'café')
        os.mkdir(cafe)
        out_rel = os.path.join('café', 'out.txt')
        ring, total = build_ring(tmp, b'0123456789AB', 8)
        r = run_cli([ring, total, out_rel],
                    env={'PYTHONIOENCODING': 'cp1252'}, cwd=tmp)
        with open(os.path.join(cafe, 'out.txt'), encoding='utf-8') as f:
            text = f.read()
        check('file output to a non-ASCII path reports the path under cp1252',
              r.returncode == 0 and text == '456789AB'
              and r.stderr.strip() == as_stderr_renders(
                  f'{out_rel}: 8 bytes from ring offset 4 (total 12)',
                  {**os.environ, 'PYTHONIOENCODING': 'cp1252'}),
              r.stderr.strip())

        # 25: a handler-only PYTHONIOENCODING (':replace', no codec
        # named) must not kill the suite: the child falls back to the
        # locale encoding and the file-output status line still
        # decodes exactly (issue #23). That fallback is the locale,
        # not the parent's stream encoding: under a cp1252 parent the
        # child still writes UTF-8, so decoding as cp1252 turned
        # 'café' into mojibake and this check failed (issue #29).
        out25 = os.path.join(tmp, 'out25.txt')
        ring, total = build_ring(tmp, b'0123456789AB', 8)
        r = run_cli([ring, total, out25],
                    env={'PYTHONIOENCODING': ':replace'})
        with open(out25, encoding='utf-8') as f:
            text = f.read()
        check('a handler-only PYTHONIOENCODING still decodes the status line',
              r.returncode == 0 and text == '456789AB'
              and r.stderr.strip() == as_stderr_renders(
                  f'{out25}: 8 bytes from ring offset 4 (total 12)',
                  {**os.environ, 'PYTHONIOENCODING': ':replace'}),
              r.stderr.strip())

        # 26: the #24 repro shape, pinned: the child runs under a
        # temp directory whose name cp1252 cannot spell (東京), and
        # the out path is still the relative café path. The status
        # line must name exactly that relative path — the parent
        # directory's spelling never reaches the child's stderr, so
        # the exact café comparison holds whatever TMPDIR holds.
        tokyo = os.path.join(tmp, '東京')
        os.mkdir(tokyo)
        os.mkdir(os.path.join(tokyo, 'café'))
        ring, total = build_ring(tmp, b'0123456789AB', 8)
        r = run_cli([ring, total, out_rel],
                    env={'PYTHONIOENCODING': 'cp1252'}, cwd=tokyo)
        with open(os.path.join(tokyo, 'café', 'out.txt'), encoding='utf-8') as f:
            text = f.read()
        check('file output under a non-Western temp dir still reports the café path',
              r.returncode == 0 and text == '456789AB'
              and r.stderr.strip() == f'{out_rel}: 8 bytes from ring offset 4 (total 12)',
              r.stderr.strip())

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
