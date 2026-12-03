#!/usr/bin/env python3
"""Tests for tools/check-exports.py (W9).

check-exports.py reproduces xnu's check_all_exports / symbolset check
offline: every entry of <Set>.exports, <Set>.arm64.exports and
<Set>.arm64.<PLATFORM>.exports under XNU_SRC/config must name a symbol
in ALLSYMBOLS (an `nm -gj` dump of the linked kernel). Until now it had
no suite at all - it only ever ran by hand during kernel patch work.
These checks pin the rules that matter:

  * a clean tree exits 0 and reports '0 missing';
  * a missing symbol exits 1 and is printed as '<file>: <entry>';
  * 'exported:sym' entries check the part after the colon;
  * a trailing '*' is a prefix match (and a non-matching prefix fails);
  * '#' comments and blank lines are ignored, including a trailing
    comment on an entry line;
  * the .arm64.exports file is read, and the platform file only for
    the requested platform (default MacOSX);
  * missing entries across several files are all reported and counted;
  * duplicate missing lines count twice;
  * a bare '*' matches any non-empty symbol list;
  * no config files at all passes (nothing to check);
  * a missing ALLSYMBOLS file exits nonzero;
  * no arguments (or one) exits 2 with a usage line instead of an
    IndexError traceback.

Run: python tools/test_sweet_check_exports.py
Exit status is 0 when every check passes. No guest, no QEMU, no
socket - temp files only, so it runs on Windows too.
"""
import os
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'check-exports.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def run_tool(src=None, allsyms=None, extra=None, allsyms_text=None,
             files=None, raw_args=None):
    """Build a fake xnu tree + allsymbols file, run the tool.

    files maps a config file name to its text. Returns (rc, stdout, stderr).
    With raw_args set, src/allsyms are ignored and the tool is run with
    exactly those arguments.
    """
    tmp = tempfile.mkdtemp()
    if raw_args is not None:
        r = subprocess.run([sys.executable, TOOL] + raw_args,
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        return r.returncode, r.stdout, r.stderr
    src = os.path.join(tmp, 'xnu')
    os.makedirs(os.path.join(src, 'config'))
    for name, text in (files or {}).items():
        with open(os.path.join(src, 'config', name), 'w') as f:
            f.write(text)
    allsyms = os.path.join(tmp, 'allsyms.txt')
    with open(allsyms, 'w') as f:
        f.write(allsyms_text if allsyms_text is not None else '')
    args = [sys.executable, TOOL, src, allsyms]
    if extra:
        args += extra
    r = subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout, r.stderr


def main():
    # 1. a clean tree exits 0 and reports '0 missing'
    rc, out, err = run_tool(
        files={'Mach.exports': '_mach_msg\n_vm_allocate\n'},
        allsyms_text='_mach_msg\n_vm_allocate\n')
    check('a clean tree exits 0 and reports 0 missing',
          rc == 0 and '0 missing' in err, f'rc={rc} err={err!r}')

    # 2. a missing symbol exits 1 and is printed as '<file>: <entry>'
    rc, out, err = run_tool(
        files={'Mach.exports': '_mach_msg\n_missing_sym\n'},
        allsyms_text='_mach_msg\n')
    check('a missing symbol exits 1 and is printed per file',
          rc == 1 and 'Mach.exports: _missing_sym' in out
          and '1 missing' in err, f'rc={rc} out={out!r}')

    # 3. 'exported:sym' checks the part after the colon
    rc, out, err = run_tool(
        files={'IOKit.exports': 'exported:_IORegistryEntry\n'},
        allsyms_text='_IORegistryEntry\n')
    check("'exported:sym' passes when the target is present",
          rc == 0 and '0 missing' in err, f'rc={rc}')

    # 4. 'exported:sym' with a missing target is reported with the entry
    rc, out, err = run_tool(
        files={'IOKit.exports': 'exported:_gone\n'},
        allsyms_text='_other\n')
    check("'exported:sym' reports the full entry when missing",
          rc == 1 and 'IOKit.exports: exported:_gone' in out,
          f'rc={rc} out={out!r}')

    # 5. a trailing '*' is a prefix match
    rc, out, err = run_tool(
        files={'Libkern.exports': '_lck_*\n'},
        allsyms_text='_lck_mtx_lock\n_lck_mtx_unlock\n')
    check("a trailing '*' matches a symbol with that prefix",
          rc == 0 and '0 missing' in err, f'rc={rc}')

    # 6. a non-matching prefix fails
    rc, out, err = run_tool(
        files={'Libkern.exports': '_nope_*\n'},
        allsyms_text='_lck_mtx_lock\n')
    check('a non-matching prefix is reported missing',
          rc == 1 and 'Libkern.exports: _nope_*' in out
          and '1 missing' in err, f'rc={rc} out={out!r}')

    # 7. '#' comments and blank lines are ignored
    rc, out, err = run_tool(
        files={'BSDKernel.exports': '# a comment\n\n_mach_msg\n'},
        allsyms_text='_mach_msg\n')
    check('comment and blank lines are ignored',
          rc == 0 and '0 missing' in err, f'rc={rc}')

    # 8. a trailing comment on an entry line is stripped
    rc, out, err = run_tool(
        files={'BSDKernel.exports': '_mach_msg # since forever\n'},
        allsyms_text='_mach_msg\n')
    check('a trailing comment on an entry line is stripped',
          rc == 0 and '0 missing' in err, f'rc={rc}')

    # 9. the .arm64.exports file is read too
    rc, out, err = run_tool(
        files={'Mach.arm64.exports': '_arm64_only\n'},
        allsyms_text='_mach_msg\n')
    check('the .arm64.exports file is checked',
          rc == 1 and 'Mach.arm64.exports: _arm64_only' in out,
          f'rc={rc} out={out!r}')

    # 10. the platform file is read for the requested platform
    rc, out, err = run_tool(
        files={'Mach.arm64.iPhoneOS.exports': '_iphone_only\n'},
        allsyms_text='_mach_msg\n', extra=['iPhoneOS'])
    check('the platform file is checked for that platform',
          rc == 1 and 'Mach.arm64.iPhoneOS.exports: _iphone_only' in out,
          f'rc={rc} out={out!r}')

    # 11. the platform file is NOT read under the default platform
    rc, out, err = run_tool(
        files={'Mach.arm64.iPhoneOS.exports': '_iphone_only\n'},
        allsyms_text='_mach_msg\n')
    check('the platform file is ignored under the default platform',
          rc == 0 and '0 missing' in err, f'rc={rc}')

    # 12. missing entries across several files are all reported
    rc, out, err = run_tool(
        files={'Mach.exports': '_gone_a\n',
               'IOKit.exports': '_gone_b\n'},
        allsyms_text='_mach_msg\n')
    check('missing entries in several files are all reported',
          rc == 1 and 'Mach.exports: _gone_a' in out
          and 'IOKit.exports: _gone_b' in out
          and '2 missing' in err, f'rc={rc} out={out!r} err={err!r}')

    # 13. duplicate missing lines count twice
    rc, out, err = run_tool(
        files={'Mach.exports': '_gone\n_gone\n'},
        allsyms_text='_mach_msg\n')
    check('duplicate missing lines count twice',
          rc == 1 and '2 missing' in err
          and out.count('Mach.exports: _gone') == 2,
          f'rc={rc} out={out!r} err={err!r}')

    # 14. a bare '*' matches any non-empty symbol list
    rc, out, err = run_tool(
        files={'Private.exports': '*\n'},
        allsyms_text='_anything\n')
    check("a bare '*' matches a non-empty symbol list",
          rc == 0 and '0 missing' in err, f'rc={rc}')

    # 15. no config files at all passes
    rc, out, err = run_tool(files={}, allsyms_text='_mach_msg\n')
    check('no config files at all passes',
          rc == 0 and '0 missing' in err, f'rc={rc}')

    # 16. a missing ALLSYMBOLS file exits nonzero
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, 'xnu')
    os.makedirs(os.path.join(src, 'config'))
    with open(os.path.join(src, 'config', 'Mach.exports'), 'w') as f:
        f.write('_mach_msg\n')
    r = subprocess.run([sys.executable, TOOL, src,
                        os.path.join(tmp, 'no-such-allsyms.txt')],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    check('a missing ALLSYMBOLS file exits nonzero',
          r.returncode != 0, f'rc={r.returncode}')

    # 17. no arguments exits 2 with a usage line, not a traceback
    rc, out, err = run_tool(raw_args=[])
    check('no arguments exits 2 with a usage line',
          rc == 2 and 'usage:' in err and 'Traceback' not in err,
          f'rc={rc} err={err!r}')

    # 18. one argument also exits 2 with a usage line
    rc, out, err = run_tool(raw_args=['/tmp'])
    check('one argument exits 2 with a usage line',
          rc == 2 and 'usage:' in err and 'Traceback' not in err,
          f'rc={rc} err={err!r}')

    # 19. surrounding whitespace on an entry is stripped
    rc, out, err = run_tool(
        files={'Mach.exports': '  _mach_msg  \n'},
        allsyms_text='_mach_msg\n')
    check('surrounding whitespace on an entry is stripped',
          rc == 0 and '0 missing' in err, f'rc={rc}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
