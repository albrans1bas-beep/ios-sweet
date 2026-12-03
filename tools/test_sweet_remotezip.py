#!/usr/bin/env python3
"""Tests for tools/remotezip.py (W9; the IPSW member fetcher).

remotezip.py is what pulls single members out of a multi-GB IPSW over
HTTP range requests without ever holding the whole file in RAM, so the
central-directory parsing (plain and zip64) and the extract / resume /
CRC rules have to be exactly right. No network is needed: every check
serves a small fake zip from memory, either by monkeypatching
remotezip.curl in-process or, for the CLI end to end, by putting a fake
`curl` on PATH (a POSIX shim plus a .bat, like the crash suite's fake
`ipsw`, so it runs on Windows too).

Checks:
  1.    size_of parses Content-Length from a HEAD reply;
  2.    size_of without Content-Length raises RuntimeError;
  3.    get returns exactly the requested byte range;
  4.    get refuses a server that ignores Range (whole file back);
  5.    central_dir lists stored + deflated members with the right
        name, method, sizes, offset and CRC;
  6.    central_dir lists a directory entry and a nested path;
  7.    central_dir skips a member comment (clen advance);
  8.    central_dir on an empty zip returns [];
  9.    central_dir without an EOCD raises AssertionError;
  10.   central_dir resolves zip64 sizes/offsets from the extra field;
  11.   central_dir resolves a zip64 extra carrying only the size;
  12.   extract writes a stored member byte-identical;
  13.   extract writes a deflated member byte-identical;
  14.   extract creates subdirectories for a nested path;
  15.   extract creates a directory entry and no file;
  16.   extract skips a download when the file is already complete;
  17.   extract resumes a stored member from a partial .part;
  18.   extract restarts a deflated member with a stale .part;
  19.   extract refuses a member whose CRC-32 does not match;
  20.   extract of a zip64 member writes the right bytes;
  21.   CLI list mode prints the stored member with its size;
  22.   CLI list mode prints the deflated member with its size;
  23.   CLI extract mode writes the file end to end;
  24.   CLI with no args prints usage and exits 2, no traceback;
  25.   CLI with a pattern but no outdir exits 2, no traceback;
  26.   CLI list with no EOCD exits 1 with one line, no traceback;
  27.   CLI list with no Content-Length exits 1, no traceback;
  28.   CLI extract with a CRC mismatch exits 1, no traceback;
  29.   CLI with a failing curl exits 1, no traceback;
  30.   CLI list of an empty zip prints nothing and exits 0.
  31.   _windows_batch routes a .bat helper through cmd /c;
  32.   _windows_batch leaves a real .exe helper alone;
  33.   _windows_batch leaves argv alone when no helper is found;
  34.   curl() on Windows routes a .bat helper through cmd /c.

Run: python tools/test_sweet_remotezip.py
"""
import io
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'remotezip.py')

sys.path.insert(0, HERE)
import remotezip

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

# main() monkeypatches remotezip.curl with a FakeServer for checks 1-20
# and never restores it; keep the real one so check 34 can call it.
REAL_CURL = remotezip.curl

URL = 'http://example.invalid/x.zip'

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


class FakeServer:
    """Serves `blob` the way remotezip's curl calls expect."""

    def __init__(self, blob, mode='ok'):
        self.blob = blob
        self.mode = mode
        self.calls = []  # ('I',) or ('r', start, end)

    def curl(self, *args):
        if self.mode == 'fail':
            raise subprocess.CalledProcessError(22, ['curl'] + list(args))
        if '-I' in args:
            self.calls.append(('I',))
            if self.mode == 'no-length':
                return b'HTTP/1.1 200 OK\r\nContent-Type: application/zip\r\n\r\n'
            return ('HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n'
                    % len(self.blob)).encode()
        i = args.index('-r')
        start, end = args[i + 1].split('-', 1)
        start, end = int(start), int(end)
        self.calls.append(('r', start, end))
        if self.mode == 'bad-range':
            return self.blob
        return self.blob[start:end + 1]


def build_zip():
    """A small zip: stored + deflated + commented + directory members."""
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, 'w') as z:
        z.writestr('a.txt', b'hello remotezip\n',
                   compress_type=zipfile.ZIP_STORED)
        z.writestr('dir/b.bin', bytes(range(256)) * 4,
                   compress_type=zipfile.ZIP_DEFLATED)
        info = zipfile.ZipInfo('c.txt')
        info.comment = b'note'
        info.compress_type = zipfile.ZIP_STORED
        z.writestr(info, b'commented\n')
        z.writestr('empty-dir/', b'')
    return bio.getvalue()


def build_zip64(zip64_fields):
    """One stored member whose central sizes/offsets are 0xffffffff and
    resolved from a zip64 extra field carrying exactly the fields in
    `zip64_fields` (a subset of {'usize', 'csize', 'lho'}, in that order)."""
    name = b'big.bin'
    data = bytes(range(256)) * 2
    crc = zlib.crc32(data) & 0xffffffff
    usize, csize, lho = len(data), len(data), 0
    lh = struct.pack('<IHHHHHIIIHH', 0x04034b50, 45, 0, 0, 0, 0,
                     crc, csize, usize, len(name), 0) + name + data
    cd_off = len(lh)
    vals = [v for k, v in (('usize', usize), ('csize', csize), ('lho', lho))
            if k in zip64_fields]
    extra = struct.pack('<HH', 1, 8 * len(vals))
    extra += b''.join(struct.pack('<Q', v) for v in vals)
    cd = struct.pack('<IHHHHHHIIIHHHHHII', 0x02014b50, 45, 45, 0, 0, 0, 0,
                     crc,
                     0xffffffff if 'csize' in zip64_fields else csize,
                     0xffffffff if 'usize' in zip64_fields else usize,
                     len(name), len(extra), 0, 0, 0, 0,
                     0xffffffff if 'lho' in zip64_fields else lho)
    cd += name + extra
    z64eocd = struct.pack('<IQHHIIQQQQ', 0x06064b50, 44, 45, 45, 0, 0,
                          1, 1, len(cd), cd_off)
    z64loc = struct.pack('<IIQI', 0x07064b50, 0, cd_off + len(cd), 1)
    eocd = struct.pack('<IHHHHIIH', 0x06054b50, 0, 0, 1, 1,
                       0xffffffff, 0xffffffff, 0)
    return lh + cd + z64eocd + z64loc + eocd


def corrupt_stored(blob):
    """Flip one byte inside the stored member's data, leaving the
    central directory (and its CRC-32) untouched."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        info = z.getinfo('a.txt')
    off = info.header_offset + 30 + len('a.txt')
    bad = bytearray(blob)
    bad[off] ^= 0xff
    return bytes(bad)


FAKE_CURL_PY = '''\
import os, sys
blob = open(os.environ['FAKEZIP_BLOB'], 'rb').read()
mode = os.environ.get('FAKEZIP_MODE', 'ok')
args = sys.argv[1:]
if mode == 'fail':
    sys.exit(22)
if '-I' in args:
    if mode == 'no-length':
        sys.stdout.write('HTTP/1.1 200 OK\\r\\nContent-Type: application/zip\\r\\n\\r\\n')
    else:
        sys.stdout.write('HTTP/1.1 200 OK\\r\\nContent-Length: %d\\r\\n\\r\\n' % len(blob))
    sys.exit(0)
i = args.index('-r')
start, end = args[i + 1].split('-', 1)
start, end = int(start), int(end)
if mode == 'bad-range':
    sys.stdout.buffer.write(blob)
else:
    sys.stdout.buffer.write(blob[start:end + 1])
'''


def install_fake_curl(tmp):
    """Write fake_curl.py plus a `curl` shim on PATH; returns the env
    additions the CLI runs need."""
    with open(os.path.join(tmp, 'fake_curl.py'), 'w') as f:
        f.write(FAKE_CURL_PY)
    shim = os.path.join(tmp, 'curl')
    with open(shim, 'w') as f:
        f.write('#!/bin/sh\nexec python3 "$(dirname "$0")/fake_curl.py" "$@"\n')
    os.chmod(shim, 0o755)
    with open(os.path.join(tmp, 'curl.bat'), 'w') as f:
        f.write('@echo off\r\npython "%~dp0fake_curl.py" %*\r\n')
    env = dict(os.environ)
    env['PATH'] = tmp + os.pathsep + env.get('PATH', '')
    return env


def run_cli(args, env):
    return subprocess.run([sys.executable, TOOL] + args,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60,
                          env=env)


def main():
    blob = build_zip()
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        infos = {i.filename: i for i in z.infolist()}

    # 1-2. size_of
    server = FakeServer(blob)
    remotezip.curl = server.curl
    check('size_of parses Content-Length', remotezip.size_of(URL) == len(blob),
          f'{len(blob)} bytes')
    server = FakeServer(blob, mode='no-length')
    remotezip.curl = server.curl
    try:
        remotezip.size_of(URL)
        check('size_of without Content-Length raises', False)
    except RuntimeError as e:
        check('size_of without Content-Length raises', str(e) == 'no Content-Length')

    # 3-4. get
    server = FakeServer(blob)
    remotezip.curl = server.curl
    check('get returns the exact range',
          remotezip.get(URL, 10, 19) == blob[10:20])
    server = FakeServer(blob, mode='bad-range')
    remotezip.curl = server.curl
    try:
        remotezip.get(URL, 10, 19)
        check('get refuses a server ignoring Range', False)
    except AssertionError:
        check('get refuses a server ignoring Range', True)

    # 5-9. central_dir on the plain zip
    server = FakeServer(blob)
    remotezip.curl = server.curl
    entries = remotezip.central_dir(URL)
    by_name = {e[0]: e for e in entries}
    a, b = by_name['a.txt'], by_name['dir/b.bin']
    check('central_dir lists members with right fields',
          a == ('a.txt', 0, infos['a.txt'].compress_size,
                infos['a.txt'].file_size, infos['a.txt'].header_offset,
                infos['a.txt'].CRC)
          and b[1] == 8 and b[3] == 1024 and b[5] == infos['dir/b.bin'].CRC,
          f'{len(entries)} entries')
    check('central_dir lists directory + nested path',
          'empty-dir/' in by_name and 'dir/b.bin' in by_name)
    check('central_dir skips a member comment', by_name['c.txt'][0] == 'c.txt'
          and by_name['c.txt'][3] == 10 and len(entries) == 4)
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, 'w'):
        pass
    server = FakeServer(empty.getvalue())
    remotezip.curl = server.curl
    check('central_dir on an empty zip returns []',
          remotezip.central_dir(URL) == [])
    server = FakeServer(b'garbage' * 10)
    remotezip.curl = server.curl
    try:
        remotezip.central_dir(URL)
        check('central_dir without EOCD raises', False)
    except AssertionError as e:
        check('central_dir without EOCD raises', str(e) == 'no EOCD')

    # 10-11. zip64
    z64 = build_zip64({'usize', 'csize', 'lho'})
    server = FakeServer(z64)
    remotezip.curl = server.curl
    entries = remotezip.central_dir(URL)
    check('central_dir resolves zip64 sizes/offsets',
          entries == [('big.bin', 0, 512, 512, 0,
                       zlib.crc32(bytes(range(256)) * 2) & 0xffffffff)],
          f'{entries}')
    z64part = build_zip64({'usize'})
    server = FakeServer(z64part)
    remotezip.curl = server.curl
    entries = remotezip.central_dir(URL)
    check('central_dir resolves a zip64 extra with only the size',
          entries[0][3] == 512 and entries[0][2] == 512
          and entries[0][4] == 0)

    # 12-20. extract, in-process against the fake server
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'out')
        server = FakeServer(blob)
        remotezip.curl = server.curl
        entries = remotezip.central_dir(URL)
        by_name = {e[0]: e for e in entries}
        remotezip.extract(URL, by_name['a.txt'], out)
        with open(os.path.join(out, 'a.txt'), 'rb') as f:
            check('extract writes a stored member byte-identical',
                  f.read() == b'hello remotezip\n')
        remotezip.extract(URL, by_name['dir/b.bin'], out)
        with open(os.path.join(out, 'dir', 'b.bin'), 'rb') as f:
            check('extract writes a deflated member byte-identical',
                  f.read() == bytes(range(256)) * 4)
        check('extract creates subdirectories for a nested path',
              os.path.isdir(os.path.join(out, 'dir')))
        remotezip.extract(URL, by_name['empty-dir/'], out)
        check('extract creates a directory entry and no file',
              os.path.isdir(os.path.join(out, 'empty-dir'))
              and not os.path.isfile(os.path.join(out, 'empty-dir')))
        # already complete: no further range requests
        server.calls = []
        remotezip.extract(URL, by_name['a.txt'], out)
        check('extract skips a download when already complete',
              server.calls == [])
        # resume a stored member from a partial .part
        part = os.path.join(out, 'a.txt.part')
        with open(os.path.join(out, 'a.txt'), 'wb') as f:
            f.write(b'')
        os.remove(os.path.join(out, 'a.txt'))
        with open(part, 'wb') as f:
            f.write(b'hello ')
        server.calls = []
        remotezip.extract(URL, by_name['a.txt'], out)
        with open(os.path.join(out, 'a.txt'), 'rb') as f:
            data = f.read()
        check('extract resumes a stored member from a partial .part',
              data == b'hello remotezip\n' and not os.path.exists(part)
              and server.calls == [('r', 0, 29), ('r', 41, 50)],
              f'calls={server.calls}')
        # a stale .part for a deflated member restarts from scratch
        with open(os.path.join(out, 'dir', 'b.bin.part'), 'wb') as f:
            f.write(b'garbage-part')
        os.remove(os.path.join(out, 'dir', 'b.bin'))
        remotezip.extract(URL, by_name['dir/b.bin'], out)
        with open(os.path.join(out, 'dir', 'b.bin'), 'rb') as f:
            check('extract restarts a deflated member with a stale .part',
                  f.read() == bytes(range(256)) * 4
                  and not os.path.exists(os.path.join(out, 'dir', 'b.bin.part')))
        # CRC mismatch
        bad = corrupt_stored(blob)
        server = FakeServer(bad)
        remotezip.curl = server.curl
        entries = remotezip.central_dir(URL)
        by_name = {e[0]: e for e in entries}
        out2 = os.path.join(tmp, 'out2')
        try:
            remotezip.extract(URL, by_name['a.txt'], out2)
            check('extract refuses a CRC-32 mismatch', False)
        except AssertionError as e:
            check('extract refuses a CRC-32 mismatch', 'CRC-32' in str(e))
        # zip64 member
        server = FakeServer(z64)
        remotezip.curl = server.curl
        entries = remotezip.central_dir(URL)
        out3 = os.path.join(tmp, 'out3')
        remotezip.extract(URL, entries[0], out3)
        with open(os.path.join(out3, 'big.bin'), 'rb') as f:
            check('extract of a zip64 member writes the right bytes',
                  f.read() == bytes(range(256)) * 2)

    # 21-30. CLI end to end against the fake curl on PATH
    with tempfile.TemporaryDirectory() as tmp:
        env = install_fake_curl(tmp)
        blob_path = os.path.join(tmp, 'x.zip')
        with open(blob_path, 'wb') as f:
            f.write(blob)
        env['FAKEZIP_BLOB'] = blob_path
        env['FAKEZIP_MODE'] = 'ok'
        out = os.path.join(tmp, 'cli-out')
        r = run_cli([URL], env)
        lines = r.stdout.splitlines()
        check('CLI list prints the stored member with its size',
              r.returncode == 0
              and any(l.strip().startswith('16 ') and l.endswith('a.txt')
                      for l in lines),
              repr(r.stdout))
        check('CLI list prints the deflated member with its size',
              any(l.strip().startswith('1024 ') and l.endswith('dir/b.bin')
                  for l in lines))
        r = run_cli([URL, 'b.bin', out], env)
        with open(os.path.join(out, 'dir', 'b.bin'), 'rb') as f:
            data = f.read()
        check('CLI extract writes the file end to end',
              r.returncode == 0 and data == bytes(range(256)) * 4)
        r = run_cli([], env)
        check('CLI with no args prints usage, exits 2, no traceback',
              r.returncode == 2 and 'usage:' in r.stderr
              and 'Traceback' not in r.stderr)
        r = run_cli([URL, 'a.txt'], env)
        check('CLI with a pattern but no outdir exits 2, no traceback',
              r.returncode == 2 and 'usage:' in r.stderr
              and 'Traceback' not in r.stderr)
        with open(blob_path, 'wb') as f:
            f.write(b'garbage' * 10)
        r = run_cli([URL], env)
        check('CLI list with no EOCD exits 1, one line, no traceback',
              r.returncode == 1 and 'Traceback' not in r.stderr
              and r.stderr.count('\n') == 1 and 'no EOCD' in r.stderr,
              repr(r.stderr))
        with open(blob_path, 'wb') as f:
            f.write(blob)
        env['FAKEZIP_MODE'] = 'no-length'
        r = run_cli([URL], env)
        check('CLI list with no Content-Length exits 1, no traceback',
              r.returncode == 1 and 'Traceback' not in r.stderr
              and 'no Content-Length' in r.stderr)
        env['FAKEZIP_MODE'] = 'ok'
        with open(blob_path, 'wb') as f:
            f.write(corrupt_stored(blob))
        r = run_cli([URL, 'a.txt', os.path.join(tmp, 'cli-bad')], env)
        check('CLI extract with a CRC mismatch exits 1, no traceback',
              r.returncode == 1 and 'Traceback' not in r.stderr
              and 'CRC-32' in r.stderr, repr(r.stderr))
        env['FAKEZIP_MODE'] = 'fail'
        r = run_cli([URL], env)
        check('CLI with a failing curl exits 1, no traceback',
              r.returncode == 1 and 'Traceback' not in r.stderr,
              repr(r.stderr))
        env['FAKEZIP_MODE'] = 'ok'
        empty = io.BytesIO()
        with zipfile.ZipFile(empty, 'w'):
            pass
        with open(blob_path, 'wb') as f:
            f.write(empty.getvalue())
        r = run_cli([URL], env)
        check('CLI list of an empty zip prints nothing, exits 0',
              r.returncode == 0 and r.stdout == '')

    # 31-34. Windows: a helper that resolves to a .bat/.cmd runs through
    # cmd /c (host-tools-windows run 46989974896: the CLI list checks
    # failed with empty output because CreateProcess finds System32's
    # real curl.exe before PATH and cannot run a .bat at all).
    batch = getattr(remotezip, '_windows_batch', None)
    real_which = shutil.which
    try:
        shutil.which = lambda name: 'C:\\fake\\curl.bat'
        check('_windows_batch routes a .bat helper through cmd /c',
              batch is not None and batch(['curl', '-sfL', 'x']) ==
              ['cmd', '/c', 'C:\\fake\\curl.bat', '-sfL', 'x'])
        shutil.which = lambda name: 'C:\\Windows\\System32\\curl.exe'
        check('_windows_batch leaves a real .exe helper alone',
              batch is not None and batch(['curl', '-sfL', 'x']) ==
              ['curl', '-sfL', 'x'])
        shutil.which = lambda name: None
        check('_windows_batch leaves argv alone when no helper is found',
              batch is not None and batch(['curl', '-sfL', 'x']) ==
              ['curl', '-sfL', 'x'])
    finally:
        shutil.which = real_which
    # Wiring: curl() itself takes the Windows branch. remotezip.curl is
    # still the FakeServer from checks 1-20, so call the real one saved
    # at import time and restore it afterwards.
    old_name, old_run = os.name, remotezip.subprocess.run
    seen = {}

    def fake_run(argv, **kw):
        seen['argv'] = argv

        class R:
            stdout = b''
        return R()

    try:
        os.name = 'nt'
        shutil.which = lambda name: 'C:\\fake\\curl.bat'
        remotezip.subprocess.run = fake_run
        remotezip.curl = REAL_CURL
        try:
            remotezip.curl('http://example.invalid/x.zip')
            wired = seen.get('argv') == ['cmd', '/c', 'C:\\fake\\curl.bat',
                                          '-sfL', '--max-time', '300',
                                          'http://example.invalid/x.zip']
        except Exception:
            wired = False
        check('curl() on Windows routes a .bat helper through cmd /c', wired,
              repr(seen.get('argv')))
    finally:
        os.name = old_name
        remotezip.subprocess.run = old_run
        shutil.which = real_which
        remotezip.curl = REAL_CURL

    failed = [n for n, ok in results if not ok]
    print(f'\n{len(results) - len(failed)}/{len(results)} checks passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
