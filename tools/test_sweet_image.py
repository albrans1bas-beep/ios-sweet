#!/usr/bin/env python3
"""Tests for tools/sweet-image.py (fetch the CI-built iOS root image).

The tool is the wizard's path B (docs/IPSW-WIZARD.md): download the
CI-built image first, build under WSL2 second. Until now it had no suite
at all - it only ever ran on the author's Windows host, against real
15 GB downloads. These checks pin the behaviour that decides whether
that download works, without any network: `gh` is stubbed, the signed
URL is stubbed, and the transfer runs against in-memory byte strings.

Checks:
  1. find_artifact picks the newest successful run with a live
     ios-rootfs artifact, skipping failed runs, runs with no such
     artifact, and expired artifacts;
  2. find_artifact with a --run id only considers that run;
  3. find_artifact returns (None, None) when no run has a live image;
  4. find_artifact exits when `gh run list` fails;
  5. signed_url returns the Location header on a 302;
  6. signed_url returns the URL itself on a 200 (no redirect);
  7. signed_url exits on a non-redirect HTTP error;
  8. fetch_resumable downloads fully in one pass;
  9. fetch_resumable resumes after a short read, sending
     `Range: bytes=N-` for exactly the bytes already on disk;
 10. fetch_resumable resumes after a stalled read (exception) the
     same way;
 11. fetch_resumable restarts from zero when the server ignores Range;
 12. fetch_resumable discards a partial file bigger than the artifact;
 13. fetch_resumable gives up after `tries` stalls;
 14. unpack_zip unpacks a plain .img member byte for byte;
 15. unpack_zip gunzips a .gz member on the fly;
 16. unpack_zip picks the image member out of a mixed zip;
 17. unpack_zip exits when the zip has no .gz/.img member;
 18. default_repo returns the repo from `gh repo view`;
 19. default_repo exits when gh fails;
 20. token returns the token from `gh auth token`;
 21. token exits when gh fails;
 22. --help exits 0 (the CLI parses before any network is touched).

Run: python tools/test_sweet_image.py
Exit status is 0 when every check passes. No network, no guest, no
QEMU, so it runs on Windows too.
"""
import contextlib
import gzip
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-image.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_tool():
    spec = importlib.util.spec_from_file_location('sweet_image', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@contextlib.contextmanager
def patched(obj, name, value):
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


class FakeResult:
    def __init__(self, returncode=0, stdout='', stderr=''):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeResp:
    """A readable stream over fixed bytes, with a status and a URL."""

    def __init__(self, data, status=200, url='https://example.invalid/blob'):
        self._data = data
        self._pos = 0
        self.status = status
        self._url = url

    def read(self, n=-1):
        if self._pos >= len(self._data):
            return b''
        chunk = self._data[self._pos:self._pos + n] if n > 0 else self._data[self._pos:]
        self._pos += len(chunk)
        return chunk

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


RUNS_JSON = json.dumps([
    {'databaseId': 111, 'status': 'completed', 'conclusion': 'failure',
     'createdAt': '2026-12-02T10:00:00Z'},
    {'databaseId': 222, 'status': 'completed', 'conclusion': 'success',
     'createdAt': '2026-12-02T11:00:00Z'},
    {'databaseId': 333, 'status': 'completed', 'conclusion': 'success',
     'createdAt': '2026-12-02T12:00:00Z'},
    {'databaseId': 444, 'status': 'completed', 'conclusion': 'success',
     'createdAt': '2026-12-02T13:00:00Z'},
])

ARTS = {
    222: {'artifacts': [{'id': 1, 'name': 'rootfs-logs', 'expired': False}]},
    333: {'artifacts': [{'id': 2, 'name': 'ios-rootfs', 'expired': True,
                         'size_in_bytes': 10}]},
    444: {'artifacts': [{'id': 3, 'name': 'ios-rootfs', 'expired': False,
                         'size_in_bytes': 10}]},
}


def fake_gh_ok(*args):
    if args[0] == 'run':
        return FakeResult(0, RUNS_JSON)
    if args[0] == 'api':
        run_id = int(args[1].split('/runs/')[1].split('/')[0])
        return FakeResult(0, json.dumps(ARTS.get(run_id, {'artifacts': []})))
    raise AssertionError(f'unexpected gh call: {args}')


def fake_gh_list_fails(*args):
    return FakeResult(1, '', 'boom')


def fake_gh_repo(*args):
    if args[:2] == ('repo', 'view'):
        return FakeResult(0, '{"nameWithOwner": "albrans1bas-beep/ios-sweet"}\n')
    if args[:2] == ('auth', 'token'):
        return FakeResult(0, 'ghp_fake\n')
    raise AssertionError(f'unexpected gh call: {args}')


def make_zip(path, members):
    with zipfile.ZipFile(path, 'w') as z:
        for name, data in members:
            z.writestr(name, data)


def main():
    mod = load_tool()
    tmp = tempfile.mkdtemp()
    full = bytes(range(10))          # the "image" the stubs pretend to serve
    first, rest = full[:4], full[4:]

    # 1-4: find_artifact
    with patched(mod, 'gh', fake_gh_ok):
        run, art = mod.find_artifact('albrans1bas-beep/ios-sweet', None)
        check('find_artifact picks the newest live ios-rootfs run',
              run == 444 and art['id'] == 3, f'run={run} art={art}')
        run, art = mod.find_artifact('albrans1bas-beep/ios-sweet', 222)
        check('find_artifact --run only considers that run',
              (run, art) == (None, None), f'run={run}')
        run, art = mod.find_artifact('albrans1bas-beep/ios-sweet', 333)
        check('find_artifact --run on an expired artifact finds nothing',
              (run, art) == (None, None), f'run={run}')
    with patched(mod, 'gh', fake_gh_list_fails):
        try:
            mod.find_artifact('albrans1bas-beep/ios-sweet', None)
            exited = False
        except SystemExit:
            exited = True
        check('find_artifact exits when gh run list fails', exited)

    # 5-7: signed_url
    signed = 'https://example.invalid/blob?sig=abc'

    class FakeOpener:
        def __init__(self, mode):
            self.mode = mode

        def open(self, req):
            if self.mode == 'redirect':
                raise urllib.error.HTTPError(req.full_url, 302, 'Found',
                                             {'Location': signed}, None)
            if self.mode == 'ok':
                return FakeResp(b'', 200, req.full_url)
            raise urllib.error.HTTPError(req.full_url, 404, 'Not Found', {}, None)

    def opener_for(mode):
        return lambda *a, **k: FakeOpener(mode)

    for mode, want in (('redirect', signed), ('ok', None)):
        with patched(mod.urllib.request, 'build_opener', opener_for(mode)):
            got = mod.signed_url('albrans1bas-beep/ios-sweet', 3, 'tok')
            check(f'signed_url returns the {"Location" if want else "URL itself"} '
                  f'on {302 if want else 200}',
                  got == (want or 'https://api.github.com/repos/'
                          'albrans1bas-beep/ios-sweet/actions/artifacts/3/zip'),
                  f'got={got}')
    with patched(mod.urllib.request, 'build_opener',
                 lambda *a, **k: FakeOpener('notfound')):
        try:
            mod.signed_url('albrans1bas-beep/ios-sweet', 3, 'tok')
            exited = False
        except SystemExit:
            exited = True
        check('signed_url exits on a non-redirect HTTP error', exited)

    # 8-13: fetch_resumable
    art = {'id': 3, 'name': 'ios-rootfs', 'expired': False,
           'size_in_bytes': len(full)}

    def run_fetch(dest, urlopen_fake, tries=40, pre=None):
        if pre is not None:
            with open(dest, 'wb') as f:
                f.write(pre)
        with patched(mod, 'signed_url', lambda *a: signed), \
                patched(mod.urllib.request, 'urlopen', urlopen_fake), \
                patched(mod.time, 'sleep', lambda s: None):
            return mod.fetch_resumable('albrans1bas-beep/ios-sweet', art,
                                       'tok', dest, tries=tries)

    dest = os.path.join(tmp, 'a.zip')
    seen = []
    run_fetch(dest, lambda req, timeout=None: FakeResp(full, 200))
    with open(dest, 'rb') as f:
        got = f.read()
    check('fetch_resumable downloads fully in one pass', got == full,
          f'got={got!r}')

    dest = os.path.join(tmp, 'b.zip')

    def short_then_range(req, timeout=None):
        seen.append(req.get_header('Range'))
        if len(seen) == 1:
            return FakeResp(first, 200)
        return FakeResp(rest, 206)

    run_fetch(dest, short_then_range)
    with open(dest, 'rb') as f:
        got = f.read()
    check('fetch_resumable resumes after a short read with Range',
          got == full and seen[1] == f'bytes={len(first)}-',
          f'got={got!r} ranges={seen}')

    dest = os.path.join(tmp, 'c.zip')
    seen.clear()

    def stall_then_range(req, timeout=None):
        seen.append(req.get_header('Range'))
        if len(seen) == 1:
            raise TimeoutError('stalled socket')
        return FakeResp(full, 200)

    run_fetch(dest, stall_then_range)
    with open(dest, 'rb') as f:
        got = f.read()
    check('fetch_resumable resumes after a stalled read',
          got == full and seen[1] is None, f'got={got!r} ranges={seen}')

    dest = os.path.join(tmp, 'd.zip')
    run_fetch(dest, lambda req, timeout=None: FakeResp(full, 200),
              pre=first)
    with open(dest, 'rb') as f:
        got = f.read()
    check('fetch_resumable restarts from zero when Range is ignored',
          got == full, f'got={got!r}')

    dest = os.path.join(tmp, 'e.zip')
    run_fetch(dest, lambda req, timeout=None: FakeResp(full, 200),
              pre=full + b'EXTRA')
    with open(dest, 'rb') as f:
        got = f.read()
    check('fetch_resumable discards a partial file bigger than the artifact',
          got == full, f'got={got!r}')

    dest = os.path.join(tmp, 'f.zip')

    def always_stall(req, timeout=None):
        raise TimeoutError('stalled socket')

    try:
        run_fetch(dest, always_stall, tries=2)
        exited = False
    except SystemExit as e:
        exited = 'gave up after 2 stalls' in str(e)
    check('fetch_resumable gives up after tries stalls', exited)

    # 14-17: unpack_zip
    out = os.path.join(tmp, 'rootfs.img')
    zpath = os.path.join(tmp, 'plain.zip')
    make_zip(zpath, [('rootfs.img', full)])
    total = mod.unpack_zip(zpath, out)
    with open(out, 'rb') as f:
        got = f.read()
    check('unpack_zip unpacks a plain .img member byte for byte',
          total == len(full) and got == full, f'total={total}')

    zpath = os.path.join(tmp, 'gz.zip')
    make_zip(zpath, [('rootfs.img.gz', gzip.compress(full))])
    total = mod.unpack_zip(zpath, out)
    with open(out, 'rb') as f:
        got = f.read()
    check('unpack_zip gunzips a .gz member on the fly',
          total == len(full) and got == full, f'total={total}')

    zpath = os.path.join(tmp, 'mixed.zip')
    make_zip(zpath, [('README.txt', b'notes'), ('rootfs.img.gz', gzip.compress(full))])
    total = mod.unpack_zip(zpath, out)
    with open(out, 'rb') as f:
        got = f.read()
    check('unpack_zip picks the image member out of a mixed zip',
          total == len(full) and got == full, f'total={total}')

    zpath = os.path.join(tmp, 'none.zip')
    make_zip(zpath, [('notes.txt', b'nothing here')])
    try:
        mod.unpack_zip(zpath, out)
        exited = False
    except SystemExit:
        exited = True
    check('unpack_zip exits when the zip has no .gz/.img member', exited)

    # 18-20: default_repo / token
    with patched(mod, 'gh', fake_gh_repo):
        check('default_repo returns the repo from gh repo view',
              mod.default_repo() == 'albrans1bas-beep/ios-sweet')
        check('token returns the token from gh auth token',
              mod.token() == 'ghp_fake')
    with patched(mod, 'gh', fake_gh_list_fails):
        for fn, name in ((mod.default_repo, 'default_repo'),
                         (mod.token, 'token')):
            try:
                fn()
                exited = False
            except SystemExit:
                exited = True
            check(f'{name} exits when gh fails', exited)

    # 21: --help
    r = subprocess.run([sys.executable, TOOL, '--help'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    check('--help exits 0', r.returncode == 0, f'rc={r.returncode}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
