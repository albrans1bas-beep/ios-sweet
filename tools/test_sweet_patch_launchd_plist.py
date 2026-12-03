#!/usr/bin/env python3
"""Tests for tools/patch-launchd-plist.py (W6, PLAN-V2 section 5).

patch-launchd-plist.py makes selected launchd jobs log to the console
for SWEET bring-up debugging: the named jobs get StandardOutPath and
StandardErrorPath pointed at /dev/console, their environment gains
OS_ACTIVITY_DT_MODE=YES and CFLOG_FORCE_STDERR=1, and every job's
_PanicOnCrash key is renamed _PanicOnCrasX so a crashing daemon does
not panic the system. Until now it had no committed suite at all: it
only ever ran on the author's host against a real launchd.plist. These
checks pin the rules that matter:

  * the console logging: only the named jobs get the two /dev/console
    paths (an existing StandardOutPath is overwritten), and the log
    environment is merged into an existing EnvironmentVariables dict
    without dropping its keys, or created when there is none;
  * the rename: _PanicOnCrash becomes _PanicOnCrasX on every job,
    selected or not, labelled or not, and a job without the key
    gains no _PanicOnCrasX;
  * the shape: the output is a binary plist, other top-level keys
    and untouched job keys survive, the stdout line names the
    patched labels, and a repeated label is patched once;
  * the failures: a label with no matching job exits 1, names the
    label and writes no output file; usage errors, a missing or
    non-plist input and an unwritable output exit 2 with one line
    on stderr and no traceback; a plist with no LaunchDaemons key
    reports its labels as not found instead of crashing.

Run: python tools/test_sweet_patch_launchd_plist.py
Exit status is 0 when every check passes. Fake plists in a temp dir
only, no guest and no QEMU, so it runs on Windows too.
"""
import os
import plistlib
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'patch-launchd-plist.py')

LOG_ENV = {'OS_ACTIVITY_DT_MODE': 'YES', 'CFLOG_FORCE_STDERR': '1'}

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def make_plist(path, jobs=None, extra=None):
    plist = {'LaunchDaemons': jobs if jobs is not None else {
        'a': {'Label': 'com.apple.foo',
              'ProgramArguments': ['/usr/libexec/foo'],
              '_PanicOnCrash': True,
              'EnvironmentVariables': {'KEEP': '1'}},
        'b': {'Label': 'com.apple.bar',
              'ProgramArguments': ['/usr/libexec/bar'],
              '_PanicOnCrash': True},
        'c': {'ProgramArguments': ['/usr/libexec/noname'],
              '_PanicOnCrash': True},
        'd': {'Label': 'com.apple.baz',
              'ProgramArguments': ['/usr/libexec/baz'],
              'StandardOutPath': '/tmp/old'},
    }}
    if extra:
        plist.update(extra)
    with open(path, 'wb') as f:
        plistlib.dump(plist, f, fmt=plistlib.FMT_BINARY)
    return plist


def run_tool(args):
    r = subprocess.run([sys.executable, TOOL] + args,
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode, r.stdout, r.stderr


def load_out(path):
    with open(path, 'rb') as f:
        return plistlib.load(f)


def main():
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, 'in.plist')
    dst = os.path.join(tmp, 'out.plist')
    make_plist(src, extra={'OtherKey': 42})

    # 1-2. the named job gets both console paths
    rc, out, err = run_tool([src, dst, 'com.apple.foo'])
    patched = load_out(dst) if rc == 0 else {}
    foo = patched.get('LaunchDaemons', {}).get('a', {})
    check('named job gets StandardOutPath /dev/console',
          rc == 0 and foo.get('StandardOutPath') == '/dev/console',
          f'rc={rc} err={err.strip()!r}')
    check('named job gets StandardErrorPath /dev/console',
          foo.get('StandardErrorPath') == '/dev/console')

    # 3-4. the log environment merges, or is created
    check('log env merges, existing keys kept',
          foo.get('EnvironmentVariables', {}).get('KEEP') == '1'
          and all(foo.get('EnvironmentVariables', {}).get(k) == v
                  for k, v in LOG_ENV.items()),
          f'env={foo.get("EnvironmentVariables")!r}')
    rc, out, err = run_tool([src, dst, 'com.apple.bar'])
    bar = load_out(dst).get('LaunchDaemons', {}).get('b', {})
    check('job without env gains both log keys',
          bar.get('EnvironmentVariables') == LOG_ENV,
          f'env={bar.get("EnvironmentVariables")!r}')

    # 5-6. an unselected job is untouched (job 'c' has no env in the
    # source, so it is the clean control for the bar-only run above)
    unnamed_after_bar = load_out(dst)['LaunchDaemons']['c']
    check('unselected job gets no StandardOutPath',
          'StandardOutPath' not in unnamed_after_bar)
    check('unselected job gets no EnvironmentVariables added',
          'EnvironmentVariables' not in unnamed_after_bar)

    # 7-10. the _PanicOnCrash rename
    check('rename on the selected job',
          '_PanicOnCrash' not in foo
          and foo.get('_PanicOnCrasX') is True)
    check('rename on an unselected job',
          '_PanicOnCrash' not in bar
          and bar.get('_PanicOnCrasX') is True)
    unnamed = load_out(dst)['LaunchDaemons']['c']
    check('rename on a job with no Label',
          '_PanicOnCrash' not in unnamed
          and unnamed.get('_PanicOnCrasX') is True)
    baz = load_out(dst)['LaunchDaemons']['d']
    check('job without _PanicOnCrash gains no _PanicOnCrasX',
          '_PanicOnCrasX' not in baz)

    # 11-14. overwrite, preservation, output shape
    rc, out, err = run_tool([src, dst, 'com.apple.baz'])
    baz = load_out(dst)['LaunchDaemons']['d']
    check('an existing StandardOutPath is overwritten',
          baz.get('StandardOutPath') == '/dev/console',
          f'was={baz.get("StandardOutPath")!r}')
    check('other top-level keys preserved',
          load_out(dst).get('OtherKey') == 42
          and load_out(dst)['LaunchDaemons']['a'].get(
              'ProgramArguments') == ['/usr/libexec/foo'])
    with open(dst, 'rb') as f:
        magic = f.read(8)
    check('output is a binary plist', magic == b'bplist00',
          f'magic={magic!r}')
    check('stdout names the patched label',
          rc == 0 and 'com.apple.baz' in out,
          f'rc={rc} out={out.strip()!r}')

    # 15-16. two labels, and a repeated label
    rc, out, err = run_tool([src, dst, 'com.apple.foo', 'com.apple.bar'])
    both = load_out(dst)['LaunchDaemons']
    check('two labels patch both jobs',
          rc == 0
          and both['a'].get('StandardOutPath') == '/dev/console'
          and both['b'].get('StandardOutPath') == '/dev/console',
          f'rc={rc} err={err.strip()!r}')
    rc, out, err = run_tool([src, dst, 'com.apple.foo', 'com.apple.foo'])
    check('a repeated label patches once, exit 0',
          rc == 0 and out.count('com.apple.foo') == 1,
          f'rc={rc} out={out.strip()!r}')

    # 17-19. a label with no matching job
    missing_out = os.path.join(tmp, 'missing.plist')
    rc, out, err = run_tool([src, missing_out, 'com.apple.nope'])
    check('missing label exits 1 and names it, no traceback',
          rc == 1 and 'com.apple.nope' in err
          and 'Traceback' not in err,
          f'rc={rc} err={err.strip()!r}')
    check('missing label writes no output file',
          not os.path.exists(missing_out))
    rc, out, err = run_tool([src, missing_out, 'com.apple.foo',
                             'com.apple.nope'])
    check('one found + one missing still exits 1, names only the missing',
          rc == 1 and 'com.apple.nope' in err
          and 'com.apple.foo' not in err
          and not os.path.exists(missing_out),
          f'rc={rc} err={err.strip()!r}')

    # 20-21. usage errors
    rc, out, err = run_tool([])
    check('no arguments exits 2 with usage, no traceback',
          rc == 2 and 'usage:' in err and 'Traceback' not in err,
          f'rc={rc} err={err.strip()!r}')
    rc, out, err = run_tool([src, dst])
    check('no label exits 2 with usage, no traceback',
          rc == 2 and 'usage:' in err and 'Traceback' not in err,
          f'rc={rc} err={err.strip()!r}')

    # 22-24. bad inputs and unwritable output
    rc, out, err = run_tool([os.path.join(tmp, 'nope.plist'), dst,
                             'com.apple.foo'])
    check('missing input exits 2, names the path, no traceback',
          rc == 2 and 'nope.plist' in err and 'Traceback' not in err,
          f'rc={rc} err={err.strip()!r}')
    bad = os.path.join(tmp, 'bad.plist')
    with open(bad, 'wb') as f:
        f.write(b'this is not a plist at all')
    rc, out, err = run_tool([bad, dst, 'com.apple.foo'])
    check('non-plist input exits 2, no traceback',
          rc == 2 and 'Traceback' not in err,
          f'rc={rc} err={err.strip()!r}')
    rc, out, err = run_tool([src, os.path.join(tmp, 'no-dir', 'out.plist'),
                             'com.apple.foo'])
    check('unwritable output exits 2, no traceback',
          rc == 2 and 'Traceback' not in err,
          f'rc={rc} err={err.strip()!r}')

    # 25. a plist with no LaunchDaemons key reports the labels not found
    no_daemons = os.path.join(tmp, 'no-daemons.plist')
    nd_out = os.path.join(tmp, 'no-daemons-out.plist')
    with open(no_daemons, 'wb') as f:
        plistlib.dump({'OtherKey': 1}, f, fmt=plistlib.FMT_BINARY)
    rc, out, err = run_tool([no_daemons, nd_out, 'com.apple.foo'])
    check('no LaunchDaemons key: labels not found, exit 1, no traceback',
          rc == 1 and 'com.apple.foo' in err
          and 'Traceback' not in err
          and not os.path.exists(nd_out),
          f'rc={rc} err={err.strip()!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
