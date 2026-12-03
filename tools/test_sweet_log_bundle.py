#!/usr/bin/env python3
"""Tests for tools/sweet-log-bundle.py (W7, PLAN-V2 section 6, R10).

sweet-log-bundle.py zips a run dir into one log bundle for a bug
report: the kernel ring dump, the QEMU log, screenshots, metrics.json
and config, plus a MANIFEST.txt with sizes and sha256s. Until now it
had no suite at all - it only ever ran on the author's host, once
against a stubbed stage in rootfs.yml and once end to end from the
runner prototype. These checks pin the rules that matter:

  * every included extension is collected (.log .txt .png .ppm .json
    .yml .yaml .adt, case-insensitive) and the two ring .bin files
    are collected while every other .bin, .img, .qcow2 and .gz is
    left out, as are files with no extension and subdirectories;
  * a file over 64 MiB is skipped with a note on stderr, a file
    exactly 64 MiB is still included;
  * the manifest lists each included file with its byte size and
    sha256, and names the expected files that are missing - and has
    no missing section at all when everything expected is present;
  * the zip holds MANIFEST.txt first plus every included file byte
    for byte, and nothing excluded;
  * the exit codes: 0 on success with the "(N files)" line, 1 when
    the rundir is missing, 2 when it holds no log files at all.

Run: python tools/test_sweet_log_bundle.py
Exit status is 0 when every check passes. No guest, no QEMU, no
socket - fake run dirs only, so it runs on Windows too.
"""
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import zipfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-log-bundle.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def make_rundir(files):
    """Build a fake run dir: {name: bytes} (None value = subdirectory)."""
    tmp = tempfile.mkdtemp()
    for name, data in files.items():
        path = os.path.join(tmp, name)
        if data is None:
            os.makedirs(path, exist_ok=True)
            with open(os.path.join(path, 'inside.txt'), 'wb') as f:
                f.write(b'must not be collected\n')
        else:
            with open(path, 'wb') as f:
                f.write(data)
    return tmp


def big_file(tmp, name, size):
    """Create a file of `size` bytes with a single write at the end,
    so it is sparse on filesystems that support it."""
    path = os.path.join(tmp, name)
    with open(path, 'wb') as f:
        f.seek(size - 1)
        f.write(b'x')
    return path


def run_tool(rundir, out_name='log-bundle.zip'):
    """Run the tool on a rundir; return (rc, stdout, stderr, zip path)."""
    out_path = os.path.join(tempfile.mkdtemp(), out_name)
    r = subprocess.run([sys.executable, TOOL, '--rundir', rundir,
                        '--out', out_path],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout, r.stderr, out_path


def read_zip(out_path):
    with zipfile.ZipFile(out_path) as z:
        return z.namelist(), {n: z.read(n) for n in z.namelist()}


def main():
    # 1. every included extension is collected
    files = {
        'qemu.log': b'qemu log\n',
        'sweetlog.txt': b'ring dump\n',
        'fb.png': b'\x89PNG fake\n',
        'shot.ppm': b'P6 fake\n',
        'metrics.json': b'{"boot_to_home": 1}\n',
        'config.yml': b'panel: 750x1334\n',
        'other.yaml': b'key: value\n',
        'payload.adt': b'ADT fake\n',
    }
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    check('all eight included extensions are collected',
          rc == 0 and all(n in names for n in files),
          f'rc={rc} names={sorted(names)}')

    # 2. disk images, archives and other .bin files are excluded
    files = {
        'qemu.log': b'keep me\n',
        'rootfs.img': b'disk\n',
        'overlay.qcow2': b'overlay\n',
        'rootfs.img.gz': b'compressed\n',
        'kernel.bin': b'binary\n',
        'payload.bin': b'binary\n',
    }
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    check('img/qcow2/gz/bin files are excluded',
          rc == 0 and names == ['MANIFEST.txt', 'qemu.log'],
          f'rc={rc} names={sorted(names)}')

    # 3. the two ring .bin files are the exception to the .bin rule
    files = {
        'qemu.log': b'keep me\n',
        'sweet_log_ring.bin': b'ring bytes\n',
        'sweet_log_total.bin': b'\x0b\x00\x00\x00\x00\x00\x00\x00',
        'kernel.bin': b'not a ring\n',
    }
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    check('ring .bin files are included, other .bin files are not',
          rc == 0 and 'sweet_log_ring.bin' in names
          and 'sweet_log_total.bin' in names and 'kernel.bin' not in names,
          f'rc={rc} names={sorted(names)}')

    # 4. subdirectories are skipped, not walked into
    files = {
        'qemu.log': b'keep me\n',
        'notes.txt': None,  # a directory, with inside.txt in it
    }
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    check('subdirectories are skipped',
          rc == 0 and names == ['MANIFEST.txt', 'qemu.log'],
          f'rc={rc} names={sorted(names)}')

    # 5. a file with no extension is excluded
    files = {'qemu.log': b'keep me\n', 'README': b'no extension\n'}
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    check('extensionless files are excluded',
          rc == 0 and 'README' not in names,
          f'rc={rc} names={sorted(names)}')

    # 6. extensions match case-insensitively
    files = {'QEMU.LOG': b'upper case\n', 'notes.TXT': b'upper case\n'}
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    check('uppercase extensions are collected',
          rc == 0 and 'QEMU.LOG' in names and 'notes.TXT' in names,
          f'rc={rc} names={sorted(names)}')

    # 7. a file over 64 MiB is skipped with a note, the rest still bundle
    tmp = tempfile.mkdtemp()
    with open(os.path.join(tmp, 'qemu.log'), 'wb') as f:
        f.write(b'keep me\n')
    big_file(tmp, 'huge.log', 64 * 1024 * 1024 + 1)
    rc, out, err, zpath = run_tool(tmp)
    names, contents = read_zip(zpath)
    check('file over 64 MiB is skipped with a stderr note',
          rc == 0 and 'huge.log' not in names and 'qemu.log' in names
          and 'skipping huge.log' in err and '64.0 MiB' in err,
          f'rc={rc} names={sorted(names)} err={err.strip()!r}')

    # 8. a file exactly 64 MiB is still included (the boundary)
    tmp = tempfile.mkdtemp()
    big_file(tmp, 'edge.log', 64 * 1024 * 1024)
    rc, out, err, zpath = run_tool(tmp)
    names, contents = read_zip(zpath)
    check('file exactly 64 MiB is included',
          rc == 0 and 'edge.log' in names and 'skipping' not in err,
          f'rc={rc} names={sorted(names)}')

    # 9. the manifest lists each file with its size and sha256
    files = {'qemu.log': b'qemu log\n', 'metrics.json': b'{}\n'}
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    manifest = contents['MANIFEST.txt'].decode()
    want = hashlib.sha256(b'qemu log\n').hexdigest()
    check('manifest lists size and sha256 per file',
          'qemu.log  9 bytes  sha256:' + want in manifest
          and 'metrics.json  3 bytes  sha256:' in manifest,
          f'manifest={manifest!r}')

    # 10. the manifest names the expected files that are missing
    files = {'qemu.log': b'only this one\n'}
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    manifest = contents['MANIFEST.txt'].decode()
    check('manifest lists missing expected files',
          'missing (expected, not present):' in manifest
          and '  sweetlog.txt' in manifest
          and '  metrics.json' in manifest
          and '  fb.png' in manifest,
          f'manifest={manifest!r}')

    # 11. no missing section when everything expected is present
    files = {
        'sweetlog.txt': b'ring\n',
        'sweet_log_ring.bin': b'ring\n',
        'sweet_log_total.bin': b'\x05\x00\x00\x00\x00\x00\x00\x00',
        'qemu.log': b'log\n',
        'mon.txt': b'mon\n',
        'metrics.json': b'{}\n',
        'fb.png': b'\x89PNG\n',
    }
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    manifest = contents['MANIFEST.txt'].decode()
    check('no missing section when all expected files are present',
          rc == 0 and 'missing' not in manifest and 'missing' not in err,
          f'manifest={manifest!r} err={err.strip()!r}')

    # 12. zip contents are byte-identical to the source files
    files = {'qemu.log': b'byte exact \x00\xff\n', 'fb.png': b'\x89PNG\r\n'}
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    names, contents = read_zip(zpath)
    check('zip contents are byte-identical to the sources',
          contents['qemu.log'] == b'byte exact \x00\xff\n'
          and contents['fb.png'] == b'\x89PNG\r\n',
          f'contents={contents!r}')

    # 13. MANIFEST.txt is the first entry in the zip
    check('MANIFEST.txt is the first zip entry',
          names[0] == 'MANIFEST.txt', f'names={names}')

    # 14. success prints the file count on stdout
    files = {'qemu.log': b'a\n', 'mon.txt': b'b\n', 'metrics.json': b'{}\n'}
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    check('success reports "(N files)" on stdout',
          rc == 0 and '(3 files)' in out,
          f'rc={rc} out={out.strip()!r}')

    # 15. a missing rundir exits 1 and names the rundir
    missing = os.path.join(tempfile.mkdtemp(), 'no-such-dir')
    rc, out, err, zpath = run_tool(missing)
    check('missing rundir exits 1 naming the rundir',
          rc == 1 and 'rundir not found' in err and 'no-such-dir' in err,
          f'rc={rc} err={err.strip()!r}')

    # 16. a rundir with only excluded files exits 2
    rundir = make_rundir({'rootfs.img': b'disk\n'})
    rc, out, err, zpath = run_tool(rundir)
    check('rundir with no log files exits 2',
          rc == 2 and 'no log files found' in err,
          f'rc={rc} err={err.strip()!r}')

    # 17. an empty rundir exits 2 too
    rundir = tempfile.mkdtemp()
    rc, out, err, zpath = run_tool(rundir)
    check('empty rundir exits 2',
          rc == 2 and 'no log files found' in err,
          f'rc={rc} err={err.strip()!r}')

    # 18. missing expected files are also named on stderr
    files = {'qemu.log': b'only this one\n'}
    rundir = make_rundir(files)
    rc, out, err, zpath = run_tool(rundir)
    check('missing expected files are named on stderr',
          rc == 0 and 'log-bundle: missing:' in err
          and 'sweetlog.txt' in err and 'metrics.json' in err,
          f'rc={rc} err={err.strip()!r}')

    # 19. the sha256 helper returns the known digest
    spec = importlib.util.spec_from_file_location('sweet_log_bundle', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, 'known.txt')
    with open(path, 'wb') as f:
        f.write(b'abc')
    check('sha256 helper matches the known digest of "abc"',
          mod.sha256(path) == hashlib.sha256(b'abc').hexdigest(),
          f'got={mod.sha256(path)}')

    # 20. --help exits 0
    r = subprocess.run([sys.executable, TOOL, '--help'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    check('--help exits 0', r.returncode == 0 and 'rundir' in r.stdout,
          f'rc={r.returncode}')

    # 21. re-running overwrites the old zip instead of failing
    files = {'qemu.log': b'first\n'}
    rundir = make_rundir(files)
    out_dir = tempfile.mkdtemp()
    out_path = os.path.join(out_dir, 'log-bundle.zip')
    r1 = subprocess.run([sys.executable, TOOL, '--rundir', rundir,
                         '--out', out_path], capture_output=True, text=True, encoding='utf-8', errors='replace')
    with open(os.path.join(rundir, 'qemu.log'), 'wb') as f:
        f.write(b'second\n')
    r2 = subprocess.run([sys.executable, TOOL, '--rundir', rundir,
                         '--out', out_path], capture_output=True, text=True, encoding='utf-8', errors='replace')
    names, contents = read_zip(out_path)
    check('re-running overwrites the old zip',
          r1.returncode == 0 and r2.returncode == 0
          and contents['qemu.log'] == b'second\n',
          f'rc1={r1.returncode} rc2={r2.returncode}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
