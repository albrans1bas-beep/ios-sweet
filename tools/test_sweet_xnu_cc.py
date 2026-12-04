#!/usr/bin/env python3
"""Tests for tools/xnu-cc.py (re-run xnu compile commands from a CI log).

The tool is the local loop for the W1 kernel work: take a VERBOSE=YES
xnu.yml log, recover the compile commands, fill the gaps from the
generated Makefiles, and re-run them against the local Apple-fork
clang so a patch can be checked before it is pushed. Until now it
had no suite at all: it only ever ran on the author's host against a
real log and a real build tree. These checks pin the parts that can
be proven without a compiler, a log, or a build tree:

  1.  commands parses a plain clang -c line (kind clang, args kept);
  2.  commands parses a clang++ line as kind clang++;
  3.  commands strips the 'build Build <target>' prefix GitHub adds;
  4.  a line with no '/clang' in it is ignored;
  5.  a line with '/clang' but no ' -c ' is ignored;
  6.  a line whose args have unbalanced quotes is ignored;
  7.  a line naming two sources is ignored;
  8.  a source outside the CI build tree is ignored;
  9.  a source with no '/xnu/' in its path is ignored;
  10. a duplicate source keeps the later command, not the first;
  11. a .s source is a compile command too;
  12. makefile_sources reads CFILES / CXXFILES / SFILES;
  13. makefile_sources substitutes $(SOURCE_DIR) with the xnu tree;
  14. makefile_sources resolves a './' generated file against its
      build dir, and joins backslash-continued lines;
  15. a Makefile in a dir with no meta_features.h is ignored;
  16. makefile_sources on a tree with no build/xnu.obj is empty;
  17. template_for borrows the flags of the same component and
      language, with the new source substituted in;
  18. template_for returns None for a different component;
  19. template_for returns None for a different language;
  20. component_dirs maps each component that has a meta_features.h;
  21. a dir with no meta_features.h maps to no component;
  22. run drops -c / -g / -MD / -MMD and -MF / -MT / -o / -arch with
      their arguments, adds -target + -fsyntax-only + the xnu
      builtins, rewrites the CI tree path and the SDK platform path
      to the local build tree, and runs in the component dir;
  23. run returns the clang return code and stderr unchanged;
  24. run with no build dir for the component returns 1 and never
      calls the compiler;
  25. XNU_CC_OBJDIR switches run to -c -o with the mangled object
      name under that dir;
  26. XNU_CC_EXTRA flags are appended after the builtins;
  27. run uses CLANG++ for a clang++ command;
  28. the CLI with no arguments prints usage and exits 2 with no
      traceback;
  29. the CLI with a log that has no compile commands exits 1
      saying so;
  30. the CLI with a command but no build dir for its component
      exits 1 naming the failure, without ever running a compiler.
  31. a generated './' source is a clean CI path — forward slashes
      on every OS, so it can match a compile-command key from the
      log (the old spelling carried the host separator and never
      matched on Windows);
  32. a generated './' source borrows a template from a
      same-component command, which is what the clean path makes
      possible.

Run: python tools/test_sweet_xnu_cc.py
Exit status is 0 when every check passes. No compiler, no guest,
no QEMU, no socket - fake logs and fake build trees only, so it
runs on Windows too.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'xnu-cc.py')

DXB = '/Users/runner/work/ios-sweet/ios-sweet/dxb'
SDK_ARG = ('/Applications/Xcode.app/Contents/Developer/Platforms/'
           'MacOSX.platform/Developer/SDKs/MacOSX.sdk/System/Library/'
           'Frameworks/Kernel.framework/Versions/A/PrivateHeaders/platform')
TASK = DXB + '/xnu/osfmk/kern/task.c'
TASK_CMD = (DXB + '/usr/bin/clang -c -O2 -I' + DXB + '/xnu/headers '
            + TASK + ' -o task.o')


def load_tool():
    spec = importlib.util.spec_from_file_location('xnu_cc', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(text)


def make_tree(base, components=('osfmk', 'bsd')):
    """Fake build tree: build/xnu.obj/<cfg>/<comp>/ with a Makefile
    and a meta_features.h per component."""
    root = os.path.join(base, 'build', 'xnu.obj', 'DEBUG', 'arm64')
    for comp in components:
        d = os.path.join(root, comp)
        write(os.path.join(d, 'meta_features.h'), '/* fake */\n')
        write(os.path.join(d, 'Makefile'),
              'CFILES=foo.c $(SOURCE_DIR)/baz.c \\\n qux.c\n'
              'CXXFILES=alpha.cpp\n'
              'SFILES=./gen.c\n')
    return root


def run_cli(*args, cwd=None):
    return subprocess.run([sys.executable, TOOL, *args],
                          encoding='utf-8', errors='replace', capture_output=True, text=True, cwd=cwd)


def main():
    results = []

    def check(name, cond, detail=''):
        results.append((name, bool(cond)))
        print(('PASS ' if cond else 'FAIL ') + name
              + ('' if cond else f' -- {detail}'))

    mod = load_tool()
    tmp = tempfile.mkdtemp()

    # --- commands() -------------------------------------------------
    log = os.path.join(tmp, 'log.txt')
    write(log, '\n'.join([
        TASK_CMD,
        DXB + '/usr/bin/clang++ -c -O2 ' + DXB + '/xnu/bsd/kern/foo.cpp -o foo.o',
        'build Build xnu ' + TASK_CMD.replace('-O2', '-O0'),
        'ld -o kernel ' + TASK,
        DXB + '/usr/bin/clang -v',
        DXB + '/usr/bin/clang -c -DMSG="unterminated ' + TASK,
        DXB + '/usr/bin/clang -c ' + TASK + ' ' + DXB + '/xnu/osfmk/kern/other.c',
        DXB + '/usr/bin/clang -c /tmp/outside.c',
        DXB + '/usr/bin/clang -c ' + DXB + '/other/foo.c',
        DXB + '/usr/bin/clang -c ' + DXB + '/xnu/osfmk/arm64/start.s',
        '',
    ]) + '\n')
    cmds = mod.commands(log)

    check('1. commands parses a plain clang -c line',
          cmds.get(TASK, (None,))[0] == 'clang'
          and TASK in cmds[TASK][1],
          f'keys={sorted(cmds)}')
    foo = DXB + '/xnu/bsd/kern/foo.cpp'
    check('2. commands parses a clang++ line as clang++',
          cmds.get(foo, (None,))[0] == 'clang++',
          f'keys={sorted(cmds)}')
    check('3. commands strips the build Build prefix',
          cmds.get(TASK) is not None and '-O0' in cmds[TASK][1],
          f'args={cmds.get(TASK, (None, []))[1]}')
    check('4. a line with no /clang is ignored',
          all('ld' not in k for k in cmds),
          f'keys={sorted(cmds)}')
    check('5. a line with /clang but no -c is ignored',
          len(cmds) == 3,
          f'keys={sorted(cmds)}')
    check('6. a line with unbalanced quotes is ignored',
          all('unterminated' not in ' '.join(a) for _, a in cmds.values()),
          f'keys={sorted(cmds)}')
    check('7. a line naming two sources is ignored',
          DXB + '/xnu/osfmk/kern/other.c' not in cmds,
          f'keys={sorted(cmds)}')
    check('8. a source outside the CI tree is ignored',
          '/tmp/outside.c' not in cmds,
          f'keys={sorted(cmds)}')
    check('9. a source with no /xnu/ in its path is ignored',
          DXB + '/other/foo.c' not in cmds,
          f'keys={sorted(cmds)}')
    check('10. a duplicate source keeps the later command',
          '-O0' in cmds[TASK][1] and '-O2' not in cmds[TASK][1],
          f'args={cmds[TASK][1]}')
    start = DXB + '/xnu/osfmk/arm64/start.s'
    check('11. a .s source is a compile command too',
          cmds.get(start, (None,))[0] == 'clang',
          f'keys={sorted(cmds)}')

    # --- makefile_sources() -----------------------------------------
    bt = os.path.join(tmp, 'bt')
    root = make_tree(bt)
    srcs = mod.makefile_sources(bt)
    check('12. makefile_sources reads CFILES / CXXFILES / SFILES',
          'foo.c' in srcs and 'alpha.cpp' in srcs and 'qux.c' in srcs,
          f'srcs={srcs}')
    check('13. makefile_sources substitutes $(SOURCE_DIR)',
          DXB + '/xnu/baz.c' in srcs,
          f'srcs={srcs}')
    # The expected path is a clean CI path, written with forward
    # slashes — not os.path.join(DXB, 'build/xnu.obj/...'), which on
    # Windows spells the join with a backslash and re-encodes the
    # mixed-separator trap this fix removes from the tool.
    gen = DXB + '/build/xnu.obj/DEBUG/arm64/osfmk/gen.c'
    check('14. makefile_sources resolves ./ files and joins continuations',
          gen in srcs,
          f'srcs={srcs}')
    check('31. a generated ./ source is a clean CI path',
          all('\\' not in s for s in srcs if s.endswith('/gen.c')),
          f'srcs={srcs}')
    no_meta = os.path.join(tmp, 'bt2')
    write(os.path.join(no_meta, 'build', 'xnu.obj', 'DEBUG', 'arm64',
                       'osfmk', 'Makefile'), 'CFILES=lonely.c\n')
    check('15. a Makefile with no meta_features.h is ignored',
          mod.makefile_sources(no_meta) == [],
          f'srcs={mod.makefile_sources(no_meta)}')
    check('16. makefile_sources on a tree with no build dir is empty',
          mod.makefile_sources(os.path.join(tmp, 'bt3')) == [])

    # --- template_for() ---------------------------------------------
    template_cmds = {TASK: ('clang', ['-c', '-O2', TASK])}
    other = DXB + '/xnu/osfmk/kern/other.c'
    t = mod.template_for(other, template_cmds)
    check('17. template_for borrows same-component flags, source swapped',
          t is not None and t[0] == 'clang' and t[1][2] == other
          and '-O2' in t[1],
          f't={t}')
    check('18. template_for returns None for a different component',
          mod.template_for(DXB + '/xnu/bsd/kern/x.c', template_cmds) is None)
    check('19. template_for returns None for a different language',
          mod.template_for(DXB + '/xnu/osfmk/kern/x.cpp',
                           template_cmds) is None)
    # The clean CI path from check 14 is what lets a generated source
    # find its component at all: with a backslash spelling
    # template_for saw no '/osfmk/' in it and returned None.
    gen_t = mod.template_for(gen, template_cmds)
    check('32. a generated ./ source borrows a same-component template',
          gen_t is not None and gen_t[0] == 'clang'
          and gen_t[1][2] == gen and '-O2' in gen_t[1],
          f't={gen_t}')

    # --- component_dirs() -------------------------------------------
    cdirs = mod.component_dirs(bt)
    check('20. component_dirs maps each component with meta_features.h',
          cdirs.get('osfmk') == os.path.join(root, 'osfmk')
          and cdirs.get('bsd') == os.path.join(root, 'bsd'),
          f'cdirs={cdirs}')
    write(os.path.join(bt, 'build', 'xnu.obj', 'DEBUG', 'arm64',
                       'libkern', 'Makefile'), 'CFILES=z.c\n')
    check('21. a dir with no meta_features.h maps to no component',
          'libkern' not in mod.component_dirs(bt),
          f'cdirs={mod.component_dirs(bt)}')

    # --- run() with a mocked compiler --------------------------------
    mod.CLANG = '/fake/clang'
    args = ['-c', '-g', '-MD', '-MF', 'task.d', '-o', 'task.o',
            '-arch', 'arm64', '-O2', TASK, '-I' + DXB + '/xnu/headers',
            SDK_ARG]
    with mock.patch('subprocess.run') as mrun:
        mrun.return_value = subprocess.CompletedProcess(
            args=[], returncode=0, stderr='')
        _, rc, err = mod.run((TASK, ('clang', args)), bt,
                             {'osfmk': os.path.join(root, 'osfmk')})
    got = mrun.call_args
    new = got.args[0] if got else []
    check('22. run drops dead flags, adds -target/-fsyntax-only, '
          'rewrites paths, runs in the component dir',
          rc == 0 and err == ''
          and new[:7] == ['/fake/clang', '-target',
                          'arm64-apple-macos14.0', '-fsyntax-only',
                          '-D__builtin_xnu_type_signature(...)=\"\"',
                          '-D__builtin_xnu_type_summary(...)=0',
                          '-D__builtin_xnu_types_compatible(...)=1']
          and '-c' not in new[7:] and '-g' not in new
          and '-MD' not in new and 'task.d' not in new
          and 'task.o' not in new and 'arm64' not in new
          and '-O2' in new and bt + '/xnu/osfmk/kern/task.c' in new
          and '-I' + bt + '/xnu/headers' in new
          and os.path.join(bt, 'sdk-kernel-platform', 'platform') in new
          and DXB not in ' '.join(new)
          and got.kwargs.get('cwd') == os.path.join(root, 'osfmk')
          and got.kwargs.get('capture_output') is True
          and got.kwargs.get('text') is True,
          f'new={new}')
    with mock.patch('subprocess.run') as mrun:
        mrun.return_value = subprocess.CompletedProcess(
            args=[], returncode=3, stderr='task.c:1: error: boom\n')
        _, rc, err = mod.run((TASK, ('clang', args)), bt,
                             {'osfmk': os.path.join(root, 'osfmk')})
    check('23. run returns the compiler return code and stderr',
          (rc, err) == (3, 'task.c:1: error: boom\n'),
          f'rc={rc} err={err!r}')
    with mock.patch('subprocess.run') as mrun:
        _, rc, err = mod.run((TASK, ('clang', args)), bt, {})
    check('24. run with no build dir returns 1 and never compiles',
          rc == 1 and 'no build dir for component osfmk' in err
          and not mrun.called,
          f'rc={rc} err={err!r}')
    objdir = os.path.join(tmp, 'obj')
    with mock.patch.dict(os.environ, {'XNU_CC_OBJDIR': objdir}):
        with mock.patch('subprocess.run') as mrun:
            mrun.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stderr='')
            mod.run((TASK, ('clang', args)), bt,
                    {'osfmk': os.path.join(root, 'osfmk')})
    new = mrun.call_args.args[0]
    want_obj = os.path.join(objdir, 'osfmk__kern__task.c.o')
    check('25. XNU_CC_OBJDIR switches run to -c -o with the mangled name',
          new[3:6] == ['-c', '-o', want_obj]
          and '-fsyntax-only' not in new,
          f'new={new}')
    with mock.patch.dict(os.environ, {'XNU_CC_EXTRA': '-DFOO -DBAR=1'}):
        with mock.patch('subprocess.run') as mrun:
            mrun.return_value = subprocess.CompletedProcess(
                args=[], returncode=0, stderr='')
            mod.run((TASK, ('clang', args)), bt,
                    {'osfmk': os.path.join(root, 'osfmk')})
    new = mrun.call_args.args[0]
    check('26. XNU_CC_EXTRA flags land after the builtins',
          new[7:9] == ['-DFOO', '-DBAR=1'],
          f'new={new}')
    with mock.patch('subprocess.run') as mrun:
        mrun.return_value = subprocess.CompletedProcess(
            args=[], returncode=0, stderr='')
        mod.run((TASK, ('clang++', args)), bt,
                {'osfmk': os.path.join(root, 'osfmk')})
    check('27. run uses CLANG++ for a clang++ command',
          mrun.call_args.args[0][0] == '/fake/clang++',
          f'new={mrun.call_args.args[0][:1]}')

    # --- CLI end to end ---------------------------------------------
    r = run_cli()
    check('28. the CLI with no arguments prints usage and exits 2',
          r.returncode == 2 and 'usage: xnu-cc.py' in r.stderr
          and 'Traceback' not in r.stderr,
          f'rc={r.returncode} err={r.stderr[:200]!r}')
    empty_log = os.path.join(tmp, 'empty.txt')
    write(empty_log, 'nothing to compile here\n')
    r = run_cli(empty_log, os.path.join(tmp, 'bt4'))
    check('29. the CLI with no compile commands exits 1 saying so',
          r.returncode == 1
          and 'no compile commands matched' in r.stderr,
          f'rc={r.returncode} err={r.stderr[:200]!r}')
    one_log = os.path.join(tmp, 'one.txt')
    write(one_log, TASK_CMD + '\n')
    r = run_cli(one_log, os.path.join(tmp, 'bt5'))
    check('30. the CLI with a command but no build dir exits 1',
          r.returncode == 1 and '1 of 1 files failed' in r.stderr,
          f'rc={r.returncode} err={r.stderr[:200]!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
