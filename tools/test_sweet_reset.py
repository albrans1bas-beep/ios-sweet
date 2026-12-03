#!/usr/bin/env python3
"""Tests for tools/sweet-reset.py (W7, PLAN-V2 section 6, R9).

sweet-reset.py resets a run dir to a clean image: it deletes only
the QEMU overlay and the run's framebuffer / metrics outputs, and
never the clean root image, the payload or the kernel - those are
the inputs a fresh boot needs. Until now it had no suite at all - it
only ever ran on the author's host, once against a fake run dir and
once from the runner prototype's Reset button. These checks pin the
rules that matter:

  * dry-run lists what would be deleted and deletes nothing, and
    says so; --force deletes exactly those files and reports the
    count with "clean root image untouched";
  * the clean inputs are never deleted: rootfs.img, rootfs.img.gz,
    payload.bin, the kernel file, mon.txt, metrics.json, qemu.log
    and serial.txt all survive --force, as does any other .qcow2
    file - only rootfs-overlay.qcow2 is deleted;
  * the collection rules: the overlay name, the fb- / metrics-fb /
    sweetlog / qemu- prefixes, and the .png / .ppm / .bin
    extensions, matched case-insensitively, files only - a
    subdirectory is never walked into;
  * the run-dir guard: each of the four markers (mon.txt,
    metrics.json, sweetlog.txt, rootfs-overlay.qcow2) makes a dir a
    run dir, and a dir with none of them is refused with exit 1
    and nothing deleted;
  * the exit codes: 0 on reset or dry-run, 1 on a missing rundir
    or a dir that is not a run dir, 2 when there is nothing to
    reset.

Run: python tools/test_sweet_reset.py
Exit status is 0 when every check passes. No guest, no QEMU, no
socket - fake run dirs only, so it runs on Windows too.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-reset.py')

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
                f.write(b'must not be deleted\n')
        else:
            with open(path, 'wb') as f:
                f.write(data)
    return tmp


def run_tool(rundir, *extra):
    """Run the tool on a rundir; return (rc, stdout, stderr)."""
    r = subprocess.run([sys.executable, TOOL, '--rundir', rundir, *extra],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout, r.stderr


def remaining(rundir):
    return sorted(os.listdir(rundir))


def load_tool():
    spec = importlib.util.spec_from_file_location('sweet_reset', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    mod = load_tool()

    # 1. dry-run lists what would be deleted and deletes nothing
    files = {
        'mon.txt': b'monitor\n',
        'rootfs-overlay.qcow2': b'overlay\n',
        'fb-900s.png': b'\x89PNG fake\n',
        'metrics-fb.json': b'{}\n',
    }
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir)
    check('dry-run lists the deletions and deletes nothing',
          rc == 0 and 'would delete rootfs-overlay.qcow2' in out
          and 'would delete fb-900s.png' in out
          and 'would delete metrics-fb.json' in out
          and remaining(rundir) == sorted(files),
          f'rc={rc} out={out.strip()!r}')

    # 2. dry-run says it is a dry run
    check('dry-run says to re-run with --force',
          'dry-run only; re-run with --force to delete' in out,
          f'out={out.strip()!r}')

    # 3. --force deletes exactly the collected files
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir, '--force')
    check('--force deletes exactly the collected files',
          rc == 0 and remaining(rundir) == ['mon.txt'],
          f'rc={rc} remaining={remaining(rundir)}')

    # 4. --force reports the count and the clean image untouched
    check('--force reports the count and the clean image untouched',
          '(3 files removed)' in out and 'clean root image untouched' in out,
          f'out={out.strip()!r}')

    # 5. the clean inputs survive --force
    files = {
        'mon.txt': b'monitor\n',
        'rootfs.img': b'clean image\n',
        'rootfs.img.gz': b'compressed clean image\n',
        'payload.bin': b'payload\n',
        'kernel.development.sweet': b'kernel\n',
        'metrics.json': b'{}\n',
        'qemu.log': b'log\n',
        'serial.txt': b'serial\n',
        'rootfs-overlay.qcow2': b'overlay\n',
        'fb-900s.png': b'\x89PNG fake\n',
    }
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir, '--force')
    keep = {'mon.txt', 'rootfs.img', 'rootfs.img.gz', 'payload.bin',
            'kernel.development.sweet', 'metrics.json', 'qemu.log',
            'serial.txt'}
    check('clean image, payload, kernel and logs survive --force',
          rc == 0 and set(remaining(rundir)) == keep,
          f'rc={rc} remaining={remaining(rundir)}')

    # 6. only the overlay qcow2 is deleted, other qcow2 files stay
    files = {
        'mon.txt': b'monitor\n',
        'rootfs-overlay.qcow2': b'overlay\n',
        'other.qcow2': b'not the overlay\n',
    }
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir, '--force')
    check('only rootfs-overlay.qcow2 is deleted, other qcow2 files stay',
          rc == 0 and remaining(rundir) == ['mon.txt', 'other.qcow2'],
          f'rc={rc} remaining={remaining(rundir)}')

    # 7. the prefix rules collect fb-, metrics-fb, sweetlog and qemu-
    files = {
        'mon.txt': b'monitor\n',
        'fb-1800s.png': b'\x89PNG\n',
        'metrics-fb-2700s.json': b'{}\n',
        'sweetlog.txt': b'ring\n',
        'sweetlog-2.txt': b'ring 2\n',
        'qemu-out.txt': b'out\n',
    }
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir, '--force')
    check('fb- / metrics-fb / sweetlog / qemu- prefixes are collected',
          rc == 0 and remaining(rundir) == ['mon.txt'],
          f'rc={rc} remaining={remaining(rundir)}')

    # 8. qemu.log and metrics.json are NOT collected by the prefixes
    files = {
        'mon.txt': b'monitor\n',
        'qemu.log': b'log\n',
        'metrics.json': b'{}\n',
        'fb-900s.png': b'\x89PNG\n',
    }
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir, '--force')
    check('qemu.log and metrics.json are kept (prefix is qemu-, not qemu.)',
          rc == 0 and remaining(rundir) == ['metrics.json', 'mon.txt', 'qemu.log'],
          f'rc={rc} remaining={remaining(rundir)}')

    # 9. the extension rules collect .png / .ppm / .bin
    files = {
        'mon.txt': b'monitor\n',
        'shot.png': b'\x89PNG\n',
        'frame.ppm': b'P6\n',
        'ring.bin': b'ring bytes\n',
        'notes.txt': b'keep me\n',
    }
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir, '--force')
    check('.png / .ppm / .bin extensions are collected, .txt is kept',
          rc == 0 and remaining(rundir) == ['mon.txt', 'notes.txt'],
          f'rc={rc} remaining={remaining(rundir)}')

    # 10. extensions match case-insensitively
    files = {
        'mon.txt': b'monitor\n',
        'SHOT.PNG': b'\x89PNG\n',
        'FRAME.PPM': b'P6\n',
        'RING.BIN': b'ring bytes\n',
    }
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir, '--force')
    check('uppercase extensions are collected',
          rc == 0 and remaining(rundir) == ['mon.txt'],
          f'rc={rc} remaining={remaining(rundir)}')

    # 11. subdirectories are skipped, not walked into
    files = {
        'mon.txt': b'monitor\n',
        'fb-shots': None,  # a directory, with inside.txt in it
        'fb-900s.png': b'\x89PNG\n',
    }
    rundir = make_rundir(files)
    rc, out, err = run_tool(rundir, '--force')
    inside = os.path.join(rundir, 'fb-shots', 'inside.txt')
    check('subdirectories are skipped',
          rc == 0 and remaining(rundir) == ['fb-shots', 'mon.txt']
          and os.path.exists(inside),
          f'rc={rc} remaining={remaining(rundir)}')

    # 12. each marker on its own makes a dir a run dir
    for marker in ('mon.txt', 'metrics.json', 'sweetlog.txt',
                   'rootfs-overlay.qcow2'):
        rundir = make_rundir({marker: b'x\n'})
        check(f'{marker} alone marks a run dir',
              mod.is_run_dir(rundir), f'marker={marker}')

    # 13. a dir with no marker is not a run dir
    rundir = make_rundir({'qemu.log': b'log\n', 'notes.txt': b'notes\n'})
    check('a dir with no marker is not a run dir',
          not mod.is_run_dir(rundir), f'files={remaining(rundir)}')

    # 14. a non-run dir is refused with exit 1 and nothing deleted
    rundir = make_rundir({'qemu.log': b'log\n', 'fb-900s.png': b'\x89PNG\n'})
    rc, out, err = run_tool(rundir, '--force')
    check('non-run dir exits 1 and deletes nothing',
          rc == 1 and 'does not look like a run dir' in err
          and remaining(rundir) == ['fb-900s.png', 'qemu.log'],
          f'rc={rc} err={err.strip()!r} remaining={remaining(rundir)}')

    # 15. a missing rundir exits 1 and names the rundir
    missing = os.path.join(tempfile.mkdtemp(), 'no-such-dir')
    rc, out, err = run_tool(missing)
    check('missing rundir exits 1 naming the rundir',
          rc == 1 and 'rundir not found' in err and 'no-such-dir' in err,
          f'rc={rc} err={err.strip()!r}')

    # 16. a run dir with nothing to reset exits 2
    rundir = make_rundir({'mon.txt': b'monitor\n', 'qemu.log': b'log\n'})
    rc, out, err = run_tool(rundir)
    check('run dir with nothing to reset exits 2',
          rc == 2 and 'nothing to reset' in out,
          f'rc={rc} out={out.strip()!r}')

    # 17. --force on a nothing-to-reset dir also exits 2, deleting nothing
    rundir = make_rundir({'mon.txt': b'monitor\n'})
    rc, out, err = run_tool(rundir, '--force')
    check('--force with nothing to reset exits 2 and deletes nothing',
          rc == 2 and remaining(rundir) == ['mon.txt'],
          f'rc={rc} remaining={remaining(rundir)}')

    # 18. sweetlog.txt is itself deleted - it is a marker and a prefix hit
    rundir = make_rundir({'sweetlog.txt': b'ring\n', 'fb-900s.png': b'\x89PNG\n'})
    rc, out, err = run_tool(rundir, '--force')
    check('sweetlog.txt is deleted (marker, but also a sweetlog prefix hit)',
          rc == 0 and remaining(rundir) == [],
          f'rc={rc} remaining={remaining(rundir)}')

    # 19. collect() returns the deletable names in sorted order
    rundir = make_rundir({'mon.txt': b'monitor\n', 'z.ppm': b'P6\n',
                          'a.png': b'\x89PNG\n', 'm.bin': b'bin\n'})
    got = [name for name, _ in mod.collect(rundir)]
    check('collect() returns deletable names in sorted order',
          got == ['a.png', 'm.bin', 'z.ppm'], f'got={got}')

    # 20. dry-run then --force: the dry run leaves the files, force removes them
    files = {'mon.txt': b'monitor\n', 'rootfs-overlay.qcow2': b'overlay\n'}
    rundir = make_rundir(files)
    rc1, _, _ = run_tool(rundir)
    mid = remaining(rundir)
    rc2, out2, _ = run_tool(rundir, '--force')
    check('dry-run leaves files, the following --force removes them',
          rc1 == 0 and mid == sorted(files) and rc2 == 0
          and remaining(rundir) == ['mon.txt'],
          f'rc1={rc1} mid={mid} rc2={rc2} remaining={remaining(rundir)}')

    # 21. --help exits 0
    r = subprocess.run([sys.executable, TOOL, '--help'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    check('--help exits 0', r.returncode == 0 and 'rundir' in r.stdout,
          f'rc={r.returncode}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
