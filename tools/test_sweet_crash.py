#!/usr/bin/env python3
"""Tests for tools/sweet-crash.py (W7, PLAN-V2 section 6).

sweet-crash.py symbolicates SWEET console crash reports typed in from a
photo: it reads the slide/mh header, unslides addresses inside the dyld
shared cache and resolves them with `ipsw dyld a2s`, and shows addresses
in the main binary as offsets from its Mach-O header. Until now it had
no suite at all - it only ever ran on the author's host, once against a
real typed-in report and never against a fake `ipsw`. These checks pin
the rules that matter:

  * the slide/mh header is echoed verbatim and never annotated, and a
    later header overrides an earlier one; with no header the slide is
    0 and the main binary is never annotated (mh 0);
  * a cache address is unslid (addr - slide) and handed to `ipsw dyld
    a2s` as hex, and the symbol printed is the LAST 0x line the tool
    returns - when it returns no 0x line the symbol is '?';
  * the cache range is [0x180000000, 0x300000000) on the unslid
    address, both edges pinned, and a main-binary address is shown as
    addr - mh + 0x100000000 over [mh, mh + 0x10000000), both edges
    pinned;
  * every address on a bt line gets its own annotation, and addresses
    on pc/lr/sp/fp lines are matched too (the sp/fp ones through the
    bare-space arm of the pattern); a bare address at the start of a
    line, an uppercase-hex address and an address under 6 hex digits
    are all left alone, and non-CRASH lines pass through unchanged;
  * the report comes from stdin or from the file named as the third
    argument, with the same output either way; a normal run exits 0,
    no arguments and a missing report file both exit nonzero;
  * on Windows the `ipsw` helper goes through cmd /c when it resolves
    to a .bat/.cmd - CreateProcess cannot execute a .bat at all, which
    is why every a2s check failed on the windows-latest sweep (the tool
    died with FileNotFoundError and the fake was never called); a real
    .exe helper is left alone, and a2s() itself takes the Windows branch.

Run: python tools/test_sweet_crash.py
Exit status is 0 when every check passes. No guest, no QEMU - a fake
`ipsw` on PATH answers the a2s calls, so it runs on Windows too (the
fake ships as both a POSIX script and an ipsw.bat).
"""
import ast
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-crash.py')

_spec = importlib.util.spec_from_file_location('sweet_crash', TOOL)
sweet_crash = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sweet_crash)

CACHE = '/nonexistent/dyld_shared_cache_arm64'
ROOT = '/nonexistent/root'
SLIDE = 0x100000000
MH = 0x102000000
HEADER = (f'CRASH SpringBoard[123] sig 6 code 0x0 sub 0x0 '
          f'slide 0x{SLIDE:x} mh 0x{MH:x}')

FAKE_IPSW_PY = '''\
#!/usr/bin/env python3
"""Fake `ipsw dyld a2s`: records argv, prints two 0x lines so the last
one wins - unless the address ends in 500, when it prints no 0x line
at all and the tool must answer '?'.
"""
import os
import sys

log = os.environ.get('FAKE_IPSW_LOG')
if log:
    with open(log, 'a') as f:
        f.write(repr(sys.argv) + '\\n')
addr = sys.argv[4] if len(sys.argv) > 4 else '0x0'
if addr.endswith('500'):
    print('no symbols here')
else:
    print(f'{addr}: first_symbol')
    print(f'{addr}: sym_{addr}')
'''

FAKE_IPSW_BAT = '@python "%~dp0ipsw.py" %*\r\n'

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


class FakeIpsw:
    """A temp dir on PATH holding the fake `ipsw` (POSIX + .bat)."""

    def __init__(self):
        self.dir = tempfile.mkdtemp()
        self.log = os.path.join(self.dir, 'calls.log')
        py = os.path.join(self.dir, 'ipsw.py')
        with open(py, 'w') as f:
            f.write(FAKE_IPSW_PY)
        with open(os.path.join(self.dir, 'ipsw.bat'), 'w', newline='') as f:
            f.write(FAKE_IPSW_BAT)
        posix = os.path.join(self.dir, 'ipsw')
        shutil.copy(py, posix)
        os.chmod(posix, 0o755)
        self.env = dict(os.environ)
        self.env['PATH'] = self.dir + os.pathsep + self.env.get('PATH', '')
        self.env['FAKE_IPSW_LOG'] = self.log

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [ast.literal_eval(line) for line in f if line.strip()]

    def reset(self):
        if os.path.exists(self.log):
            os.remove(self.log)


def run_tool(fake, report, use_file=False):
    """Run sweet-crash.py on report (stdin, or a file as argv[3]).

    Returns (returncode, stdout, stderr, ipsw calls made).
    """
    fake.reset()
    args = [sys.executable, TOOL, CACHE, ROOT]
    stdin_text = report
    if use_file:
        fd, path = tempfile.mkstemp(suffix='.txt')
        with os.fdopen(fd, 'w') as f:
            f.write(report)
        args.append(path)
        stdin_text = None
        try:
            r = subprocess.run(args, input=stdin_text, capture_output=True,
                               text=True, encoding='utf-8', errors='replace', env=fake.env)
        finally:
            os.remove(path)
    else:
        r = subprocess.run(args, input=stdin_text, capture_output=True,
                           text=True, encoding='utf-8', errors='replace', env=fake.env)
    return r.returncode, r.stdout, r.stderr, fake.calls()


def main():
    fake = FakeIpsw()
    try:
        # 1. the header is echoed verbatim and never annotated
        rc, out, _, calls = run_tool(fake, HEADER + '\n')
        check('header line echoed verbatim, no annotation, exit 0',
              rc == 0 and out == HEADER + '\n' and calls == [],
              f'rc={rc} out={out!r} calls={calls}')

        # 2. a cache pc address is unslid and resolved (last 0x line wins)
        report = HEADER + '\nCRASH SpringBoard pc 0x280000100\n'
        rc, out, _, calls = run_tool(fake, report)
        check('pc in cache range unslid and resolved to the last 0x line',
              rc == 0 and out == report +
              '    0x280000100 = cache 0x180000100 sym_0x180000100\n',
              f'rc={rc} out={out!r}')

        # 3. the fake ipsw got the exact arguments
        check('ipsw called as: ipsw dyld a2s CACHE hex(unslid)',
              len(calls) == 1 and calls[0][1:] == ['dyld', 'a2s', CACHE, '0x180000100']
              and os.path.basename(calls[0][0]).startswith('ipsw'),
              f'calls={calls}')

        # 4. lr in the cache range resolves the same way
        report = HEADER + '\nCRASH SpringBoard lr 0x280000200\n'
        _, out, _, _ = run_tool(fake, report)
        check('lr in cache range resolves like pc',
              out == report + '    0x280000200 = cache 0x180000200 sym_0x180000200\n',
              f'out={out!r}')

        # 5. a2s with no 0x line answers '?'
        report = HEADER + '\nCRASH SpringBoard pc 0x280000500\n'
        _, out, _, _ = run_tool(fake, report)
        check('a2s with no 0x line prints ?',
              out == report + '    0x280000500 = cache 0x180000500 ?\n',
              f'out={out!r}')

        # 6. a main-binary address is shown as an offset from 0x100000000
        report = HEADER + '\nCRASH SpringBoard pc 0x102000100\n'
        _, out, _, calls = run_tool(fake, report)
        check('main-binary address shown as addr - mh + 0x100000000',
              out == report + '    0x102000100 = main binary 0x100000100\n'
              and calls == [], f'out={out!r} calls={calls}')

        # 7. main-binary low edge: v == mh is annotated
        report = HEADER + '\nCRASH SpringBoard pc 0x102000000\n'
        _, out, _, _ = run_tool(fake, report)
        check('main-binary low edge (v == mh) is annotated',
              out == report + '    0x102000000 = main binary 0x100000000\n',
              f'out={out!r}')

        # 8. main-binary high edge: v == mh + 0x10000000 is not
        report = HEADER + '\nCRASH SpringBoard pc 0x112000000\n'
        _, out, _, _ = run_tool(fake, report)
        check('main-binary high edge (v == mh + 0x10000000) is not annotated',
              out == report, f'out={out!r}')

        # 9. cache low edge: v - slide == 0x180000000 is annotated
        report = HEADER + '\nCRASH SpringBoard pc 0x280000000\n'
        _, out, _, _ = run_tool(fake, report)
        check('cache low edge (unslid == 0x180000000) is annotated',
              out == report + '    0x280000000 = cache 0x180000000 sym_0x180000000\n',
              f'out={out!r}')

        # 10. cache high edge: v - slide == 0x300000000 is not
        report = HEADER + '\nCRASH SpringBoard pc 0x400000000\n'
        _, out, _, calls = run_tool(fake, report)
        check('cache high edge (unslid == 0x300000000) is not annotated',
              out == report and calls == [], f'out={out!r} calls={calls}')

        # 11. a bt line annotates every address on it
        report = HEADER + '\nCRASH SpringBoard bt 0x280000300 0x102000100 0x16fd00000\n'
        _, out, _, _ = run_tool(fake, report)
        check('bt line annotates each address (cache, main, out-of-range none)',
              out == report +
              '    0x280000300 = cache 0x180000300 sym_0x180000300\n'
              '    0x102000100 = main binary 0x100000100\n',
              f'out={out!r}')

        # 12. sp/fp addresses out of range stay unannotated, line echoed
        report = HEADER + '\nCRASH SpringBoard pc 0x280000100 sp 0x16fd00000 fp 0x16fd00000 far 0x0\n'
        _, out, _, _ = run_tool(fake, report)
        check('sp/fp out-of-range addresses get no annotation',
              out == report + '    0x280000100 = cache 0x180000100 sym_0x180000100\n',
              f'out={out!r}')

        # 13. a non-CRASH line passes through unchanged
        report = HEADER + '\nplain line, no crash\n'
        _, out, _, _ = run_tool(fake, report)
        check('non-CRASH line passes through unchanged',
              out == report, f'out={out!r}')

        # 14. a bare address at the start of a line is not annotated
        report = HEADER + '\n0x280000400\n'
        _, out, _, calls = run_tool(fake, report)
        check('bare address at line start is not annotated',
              out == report and calls == [], f'out={out!r} calls={calls}')

        # 15. uppercase hex is not matched
        report = HEADER + '\nCRASH SpringBoard pc 0xABCDEF123456\n'
        _, out, _, calls = run_tool(fake, report)
        check('uppercase-hex address is not annotated',
              out == report and calls == [], f'out={out!r} calls={calls}')

        # 16. an address under 6 hex digits is not matched
        report = HEADER + '\nCRASH SpringBoard pc 0x12345\n'
        _, out, _, calls = run_tool(fake, report)
        check('address under 6 hex digits is not annotated',
              out == report and calls == [], f'out={out!r} calls={calls}')

        # 17. the report from a file reads the same as from stdin
        report = HEADER + '\nCRASH SpringBoard pc 0x280000100 lr 0x102000100\n'
        _, out_stdin, _, _ = run_tool(fake, report)
        _, out_file, _, _ = run_tool(fake, report, use_file=True)
        check('report file (argv[3]) gives the same output as stdin',
              out_stdin == out_file and out_stdin == report +
              '    0x280000100 = cache 0x180000100 sym_0x180000100\n'
              '    0x102000100 = main binary 0x100000100\n',
              f'stdin={out_stdin!r} file={out_file!r}')

        # 18. a later header overrides the earlier slide/mh
        second = ('CRASH SpringBoard[123] sig 6 code 0x0 sub 0x0 '
                  'slide 0x200000000 mh 0x202000000')
        report = (HEADER + '\n' + second + '\n'
                  'CRASH SpringBoard pc 0x380000100\n'
                  'CRASH SpringBoard pc 0x280000100\n')
        _, out, _, _ = run_tool(fake, report)
        check('later header wins: new slide annotates, old slide does not',
              out == (HEADER + '\n' + second + '\n'
                      'CRASH SpringBoard pc 0x380000100\n'
                      '    0x380000100 = cache 0x180000100 sym_0x180000100\n'
                      'CRASH SpringBoard pc 0x280000100\n'),
              f'out={out!r}')

        # 19. no header: slide 0, so a cache address still resolves, mh 0
        #     means no main-binary annotation at all
        report = ('CRASH SpringBoard pc 0x180000100\n'
                  'CRASH SpringBoard pc 0x102000100\n')
        _, out, _, _ = run_tool(fake, report)
        check('no header: slide 0 resolves cache, mh 0 never annotates main',
              out == ('CRASH SpringBoard pc 0x180000100\n'
                      '    0x180000100 = cache 0x180000100 sym_0x180000100\n'
                      'CRASH SpringBoard pc 0x102000100\n'),
              f'out={out!r}')

        # 20. no arguments exits nonzero
        r = subprocess.run([sys.executable, TOOL], capture_output=True,
                           text=True, encoding='utf-8', errors='replace', env=fake.env)
        check('no arguments exits nonzero', r.returncode != 0,
              f'rc={r.returncode}')

        # 21. a missing report file exits nonzero
        r = subprocess.run([sys.executable, TOOL, CACHE, ROOT,
                            '/nonexistent/report.txt'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', env=fake.env)
        check('missing report file exits nonzero', r.returncode != 0,
              f'rc={r.returncode}')

        # 22-25. On Windows the `ipsw` helper must go through cmd /c when
        # it resolves to a .bat/.cmd: CreateProcess cannot execute a .bat
        # at all, so the fake ipsw.bat on PATH was never called (the
        # host-tools-windows sweep showed every a2s check failing with
        # calls=[] and the tool dying with FileNotFoundError).
        batch = getattr(sweet_crash, '_windows_batch', None)
        real_which = shutil.which
        try:
            shutil.which = lambda name: 'C:\\fake\\ipsw.bat'
            check('_windows_batch routes a .bat helper through cmd /c',
                  batch is not None and batch(['ipsw', 'dyld', 'a2s', 'c', '0x1']) ==
                  ['cmd', '/c', 'C:\\fake\\ipsw.bat', 'dyld', 'a2s', 'c', '0x1'])
            shutil.which = lambda name: 'C:\\tools\\ipsw.exe'
            check('_windows_batch leaves a real .exe helper alone',
                  batch is not None and batch(['ipsw', 'dyld', 'a2s', 'c', '0x1']) ==
                  ['ipsw', 'dyld', 'a2s', 'c', '0x1'])
            shutil.which = lambda name: None
            check('_windows_batch leaves argv alone when no helper is found',
                  batch is not None and batch(['ipsw', 'dyld', 'a2s', 'c', '0x1']) ==
                  ['ipsw', 'dyld', 'a2s', 'c', '0x1'])
        finally:
            shutil.which = real_which
        # Wiring: a2s() itself takes the Windows branch.
        old_name, old_run = os.name, sweet_crash.subprocess.run
        seen = {}

        def fake_run(argv, **kw):
            seen['argv'] = argv

            class R:
                stdout = '0x180000100: sym_0x180000100\n'
            return R()

        try:
            os.name = 'nt'
            shutil.which = lambda name: 'C:\\fake\\ipsw.bat'
            sweet_crash.subprocess.run = fake_run
            try:
                sym = sweet_crash.a2s(CACHE, 0x180000100)
                wired = (seen.get('argv') ==
                         ['cmd', '/c', 'C:\\fake\\ipsw.bat', 'dyld', 'a2s',
                          CACHE, '0x180000100'] and sym == 'sym_0x180000100')
            except Exception:
                wired = False
            check('a2s() on Windows routes a .bat helper through cmd /c',
                  wired, repr(seen.get('argv')))
        finally:
            os.name = old_name
            sweet_crash.subprocess.run = old_run
            shutil.which = real_which
    finally:
        fake.cleanup()

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
