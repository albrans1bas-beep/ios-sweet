#!/usr/bin/env python3
"""Make selected launchd jobs log to the console (SWEET bring-up debugging).

  patch-launchd-plist.py IN.plist OUT.plist LABEL [LABEL ...]

IN is /System/Library/xpc/launchd.plist (binary plist, read by launchd when
booted with launchd_unsecure_cache=1). For every job whose Label is given,
stdout/stderr go to /dev/console (mode 0622, writable by the mobile user)
and the environment asks Apple's frameworks to mirror their logs there:
OS_ACTIVITY_DT_MODE=YES copies os_log to stderr (as under Xcode),
CFLOG_FORCE_STDERR=1 does the same for CFLog/NSLog. Uncaught exception
reasons and the frameworks' own error messages then show on screen.

Every job's _PanicOnCrash key is also renamed (_PanicOnCrasX), so a crashing
daemon does not panic the system during bring-up.

Usage errors, an unreadable or non-plist input, and an unwritable output
fail loudly with one line on stderr and exit 2, never a traceback. A
label with no matching job exits 1 and names it, and writes no output.
"""
import plistlib, sys

LOG_ENV = {'OS_ACTIVITY_DT_MODE': 'YES', 'CFLOG_FORCE_STDERR': '1'}
USAGE = 'usage: patch-launchd-plist.py IN.plist OUT.plist LABEL [LABEL ...]'


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def main():
    if len(sys.argv) < 4:
        fail(USAGE)
    src, dst, labels = sys.argv[1], sys.argv[2], set(sys.argv[3:])
    try:
        with open(src, 'rb') as f:
            plist = plistlib.load(f)
    except OSError as e:
        fail(f'cannot read {src}: {e.strerror or e}')
    except plistlib.InvalidFileException:
        fail(f'not a plist: {src}')
    found = set()
    for job in plist.get('LaunchDaemons', {}).values():
        if '_PanicOnCrash' in job:
            job['_PanicOnCrasX'] = job.pop('_PanicOnCrash')
        label = job.get('Label')
        if label in labels:
            job['StandardOutPath'] = '/dev/console'
            job['StandardErrorPath'] = '/dev/console'
            job.setdefault('EnvironmentVariables', {}).update(LOG_ENV)
            found.add(label)
    missing = labels - found
    if missing:
        sys.exit(f'jobs not found: {", ".join(sorted(missing))}')
    try:
        with open(dst, 'wb') as f:
            plistlib.dump(plist, f, fmt=plistlib.FMT_BINARY)
    except OSError as e:
        fail(f'cannot write {dst}: {e.strerror or e}')
    print(f'{dst}: console logging for {", ".join(sorted(found))}')


if __name__ == '__main__':
    main()
