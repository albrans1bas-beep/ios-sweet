#!/usr/bin/env python3
"""Tests for tools/sweet-log.py (W7, PLAN-V2 section 9).

sweet-log.py decodes the SWEET persistent console log (kernel patch
0047): AREA.bin is the last device blocks of the userdata partition
as read by tools/sweet-log-pull.sh - block 0 is the header
("SWEETLOG", u32 version, u32 ring size, u64 total bytes, u64 flush
seq), the ring follows at offset 4096, and byte n of the console
stream lives at ring offset n % size. Until now it had no suite at
all - it only ever ran on the author's host against a real pulled
area. These checks pin the rules that matter:

  * the header line on stderr reports version, ring size, total
    bytes and flush seq, and the "(wrapped: oldest bytes lost)"
    note appears only when total exceeds the ring size;
  * a log shorter than the ring decodes verbatim, a log exactly
    the ring size decodes whole with no wrapped note;
  * a wrapped log decodes the last `size` bytes in stream order,
    including the total % size == 0 edge case;
  * carriage returns are stripped, invalid UTF-8 is replaced
    instead of crashing, an empty log decodes to nothing;
  * OUT.txt mode writes the file and keeps stdout clean, and
    overwrites an existing file;
  * a bad magic exits non-zero with the "no SWEETLOG header"
    message, and a file too short for a header fails instead of
    decoding garbage.
  * the decoded text is UTF-8 whatever the console code page is:
    the tool writes bytes to stdout and opens OUT.txt as UTF-8,
    and this suite reads the tool's output as UTF-8 - on Windows
    stdout defaults to cp1252, which cannot encode the U+FFFD the
    decoder emits for invalid UTF-8, so the old tool died with
    UnicodeEncodeError on exactly that log (issue #9). The last
    two checks run the tool under PYTHONIOENCODING=cp1252, the
    Windows stdout spelling: the first fails on the old tool, and
    the second pins the OUT.txt bytes (it fails on the old tool
    under a non-UTF-8 locale, i.e. on Windows itself).
  * the suite's own verdict lines print on a cp1252 console too:
    check() escapes non-ASCII in its diagnostics, so a U+FFFD in
    a detail never aborts the run the way it did at check 8
    (issue #15);
  * OUT.txt holds the same bytes stdout gets: the tool opens it
    with newline='\n', and the last check runs it under emulated
    Windows newline translation to prove the file still has LF
    only (issue #15).

Run: python tools/test_sweet_log.py
Exit status is 0 when every check passes. No guest, no QEMU, no
socket - synthetic AREA.bin files only, so it runs on Windows too.
"""
import os
import struct
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-log.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    line = (f'{"PASS" if ok else "FAIL"} - {name}'
            + (f'  [{detail}]' if detail else ''))
    # A detail can hold the U+FFFD the decoder emits for invalid UTF-8,
    # and on Windows this suite's own stdout is cp1252, which cannot
    # encode it: printing the raw line aborted the whole run at check 8
    # (issue #15). Escape non-ASCII so every verdict prints, on any
    # code page, with the evidence still readable as \ufffd.
    print(line.encode('ascii', 'backslashreplace').decode('ascii'))


def area_bytes(ring, total, version=1, seq=1):
    """Build a synthetic AREA.bin: header + pad to 4096 + ring."""
    header = struct.pack('<8sIIQQ', b'SWEETLOG', version, len(ring), total, seq)
    return header + b'\x00' * (4096 - len(header)) + ring


def ring_for(stream, total, size):
    """Build the ring as the kernel would: byte n lives at offset n % size."""
    ring = bytearray(size)
    for n in range(total - size, total):
        ring[n % size] = stream[n]
    return bytes(ring)


def run_tool(data, out_name=None, env=None):
    """Run the tool on a temp AREA.bin; return (rc, stdout, stderr).

    The tool writes UTF-8 bytes to stdout, so decode as UTF-8 here:
    under a cp1252 locale the default decode would turn the U+FFFD
    the tool emits into mojibake and the replacement check would fail
    even with the tool fixed.
    """
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, 'area.bin')
    with open(path, 'wb') as f:
        f.write(data)
    args = [sys.executable, TOOL, path]
    out_path = None
    if out_name:
        out_path = os.path.join(tmp, out_name)
        args.append(out_path)
    run_env = dict(os.environ)
    if env:
        run_env.update(env)
    r = subprocess.run(args, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', env=run_env)
    out_text = None
    if out_path and os.path.exists(out_path):
        with open(out_path, encoding='utf-8') as f:
            out_text = f.read()
    return r.returncode, r.stdout, r.stderr, out_text


def main():
    # 1. header line reports version, ring size, total and flush seq
    rc, out, err, _ = run_tool(area_bytes(b'hello\n', 6, version=3, seq=7))
    check('header line reports version/ring/total/seq',
          rc == 0 and '# version 3, ring 6, total 6 bytes, flush #7' in err,
          f'rc={rc} err={err.strip()!r}')

    # 2. a log shorter than the ring decodes verbatim
    rc, out, err, _ = run_tool(area_bytes(b'boot ok\n', 8))
    check('short log decodes verbatim',
          rc == 0 and out == 'boot ok\n', f'rc={rc} out={out!r}')

    # 3. a log exactly the ring size decodes whole, no wrapped note
    rc, out, err, _ = run_tool(area_bytes(b'0123456789abcdef', 16))
    check('total == size decodes whole without wrapped note',
          rc == 0 and out == '0123456789abcdef' and 'wrapped' not in err,
          f'rc={rc} out={out!r}')

    # 4. a wrapped log decodes the last `size` bytes in stream order
    size = 16
    stream = bytes((ord('a') + (i % 26)) for i in range(40))
    ring = ring_for(stream, 40, size)
    rc, out, err, _ = run_tool(area_bytes(ring, 40))
    check('wrapped log decodes the last ring-size bytes in order',
          rc == 0 and out.encode() == stream[24:], f'rc={rc} out={out!r}')

    # 5. the wrapped note appears only when total exceeds the ring
    check('wrapped note appears when total > size',
          'wrapped: oldest bytes lost' in err, f'err={err.strip()!r}')

    # 6. total % size == 0 wraps cleanly: whole ring in order
    stream = b'ABCDEFGHIJKLMNOP' * 3  # 48 bytes, ring 16
    ring = stream[:16]
    rc, out, err, _ = run_tool(area_bytes(ring, 48))
    check('total % size == 0 decodes the whole ring in order',
          rc == 0 and out == 'ABCDEFGHIJKLMNOP', f'rc={rc} out={out!r}')

    # 7. carriage returns are stripped
    rc, out, err, _ = run_tool(area_bytes(b'line1\r\nline2\r\n', 14))
    check('CRLF becomes LF', rc == 0 and out == 'line1\nline2\n',
          f'rc={rc} out={out!r}')

    # 8. invalid UTF-8 is replaced, not a crash
    rc, out, err, _ = run_tool(area_bytes(b'ok \xff\xfe end\n', 10))
    check('invalid UTF-8 replaced instead of crashing',
          rc == 0 and 'ok ' in out and 'end' in out and '\ufffd' in out,
          f'rc={rc} out={out!r}')

    # 9. an empty log decodes to nothing
    rc, out, err, _ = run_tool(area_bytes(b'', 0))
    check('empty log decodes to empty output',
          rc == 0 and out == '', f'rc={rc} out={out!r}')

    # 10. OUT.txt mode writes the file and keeps stdout clean
    rc, out, err, file_text = run_tool(
        area_bytes(b'written to file\n', 16), out_name='out.txt')
    check('OUT.txt mode writes the file, stdout stays empty',
          rc == 0 and out == '' and file_text == 'written to file\n',
          f'rc={rc} out={out!r} file={file_text!r}')

    # 11. OUT.txt mode overwrites an existing file
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, 'area.bin')
    with open(path, 'wb') as f:
        f.write(area_bytes(b'new\n', 4))
    out_path = os.path.join(tmp, 'out.txt')
    with open(out_path, 'w') as f:
        f.write('stale content that must go\n')
    r = subprocess.run([sys.executable, TOOL, path, out_path],
                       capture_output=True, text=True,
                       encoding='utf-8', errors='replace')
    with open(out_path) as f:
        file_text = f.read()
    check('OUT.txt mode overwrites a stale file',
          r.returncode == 0 and file_text == 'new\n',
          f'rc={r.returncode} file={file_text!r}')

    # 12. the header line goes to stderr, the log text to stdout
    rc, out, err, _ = run_tool(area_bytes(b'log line\n', 9))
    check('header on stderr, log text on stdout',
          out == 'log line\n' and '# version' in err and '# version' not in out,
          f'out={out!r} err={err.strip()!r}')

    # 13. a bad magic exits non-zero with the header message
    bad = b'NOTSWEET' + b'\x00' * (4096 - 8) + b'x' * 16
    rc, out, err, _ = run_tool(bad)
    check('bad magic exits non-zero with no-SWEETLOG message',
          rc != 0 and 'no SWEETLOG header' in err,
          f'rc={rc} err={err.strip()!r}')

    # 14. a file too short for a header fails instead of decoding
    rc, out, err, _ = run_tool(b'SWE')
    check('truncated header fails instead of decoding garbage',
          rc != 0, f'rc={rc} err={err.strip()[-80:]!r}')

    # 15. a truncated ring still decodes what is there, no crash
    full = area_bytes(b'abcdefgh', 8)
    rc, out, err, _ = run_tool(full[:4100])  # header + 4 ring bytes
    check('truncated ring decodes the bytes present',
          rc == 0 and out == 'abcd', f'rc={rc} out={out!r}')

    # 16. a wrapped multi-KB ring keeps order across the seam
    size = 4096
    stream = bytes(ord('a') + (i % 26) for i in range(9000))
    ring = ring_for(stream, 9000, size)
    rc, out, err, _ = run_tool(area_bytes(ring, 9000))
    check('4 KiB wrapped ring decodes the last 4096 bytes in order',
          rc == 0 and out.encode() == stream[9000 - size:],
          f'rc={rc} len={len(out)}')

    # 17. flush seq and version are echoed, not just defaults
    rc, out, err, _ = run_tool(area_bytes(b'x\n', 2, version=9, seq=42))
    check('non-default version and seq are echoed',
          '# version 9' in err and 'flush #42' in err,
          f'err={err.strip()!r}')

    # 18. a wrapped log with a partial first line still starts mid-stream
    size = 8
    stream = b'0123456789ABCDEF0123456789'  # 26 bytes
    ring = ring_for(stream, 26, size)
    rc, out, err, _ = run_tool(area_bytes(ring, 26))
    check('wrapped log starts mid-stream at the right byte',
          rc == 0 and out == stream[18:].decode(), f'rc={rc} out={out!r}')

    # 19. the same invalid UTF-8 log under a Windows stdout encoding
    rc, out, err, _ = run_tool(area_bytes(b'ok \xff\xfe end\n', 10),
                               env={'PYTHONIOENCODING': 'cp1252'})
    check('invalid UTF-8 still decodes under a cp1252 stdout',
          rc == 0 and 'ok ' in out and 'end' in out and '\ufffd' in out,
          f'rc={rc} out={out!r} err={err.strip()[-100:]!r}')

    # 20. OUT.txt mode under a Windows stdout encoding writes UTF-8 bytes
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, 'area.bin')
    with open(path, 'wb') as f:
        f.write(area_bytes(b'ok \xff\xfe end\n', 10))
    out_path = os.path.join(tmp, 'out.txt')
    run_env = dict(os.environ, PYTHONIOENCODING='cp1252')
    r = subprocess.run([sys.executable, TOOL, path, out_path],
                       capture_output=True, text=True,
                       encoding='utf-8', errors='replace', env=run_env)
    file_bytes = open(out_path, 'rb').read() if os.path.exists(out_path) else b''
    check('OUT.txt mode writes UTF-8 bytes under a cp1252 stdout',
          r.returncode == 0 and r.stdout == ''
          and file_bytes.decode('utf-8') == 'ok \ufffd\ufffd end\n',
          f'rc={r.returncode} file={file_bytes!r}')

    # 21. OUT.txt keeps LF even where the platform translates newlines.
    # Windows text mode turns '\n' into '\r\n' on write; the tool pins
    # newline='\n' so the file bytes match stdout byte for byte. This
    # runs the tool under a sitecustomize that forces '\r\n' translation
    # on any text-mode open that does not pass an explicit newline - the
    # Windows behaviour, emulated on Linux - so the old tool fails here
    # and the fixed one passes.
    tmp = tempfile.mkdtemp()
    shim = os.path.join(tmp, 'sitecustomize.py')
    with open(shim, 'w') as f:
        f.write(
            'import builtins\n'
            '_real_open = builtins.open\n'
            'def _open(file, mode="r", *args, **kwargs):\n'
            '    if "w" in mode and "b" not in mode and kwargs.get("newline") is None:\n'
            '        kwargs["newline"] = "\\r\\n"\n'
            '    return _real_open(file, mode, *args, **kwargs)\n'
            'builtins.open = _open\n')
    path = os.path.join(tmp, 'area.bin')
    with open(path, 'wb') as f:
        f.write(area_bytes(b'line1\nline2\n', 12))
    out_path = os.path.join(tmp, 'out.txt')
    run_env = dict(os.environ, PYTHONPATH=tmp)
    r = subprocess.run([sys.executable, TOOL, path, out_path],
                       capture_output=True, text=True,
                       encoding='utf-8', errors='replace', env=run_env)
    file_bytes = open(out_path, 'rb').read() if os.path.exists(out_path) else b''
    check('OUT.txt keeps LF under Windows-style newline translation',
          r.returncode == 0 and file_bytes == b'line1\nline2\n',
          f'rc={r.returncode} file={file_bytes!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
