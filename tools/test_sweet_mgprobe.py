#!/usr/bin/env python3
"""Tests for tools/mgprobe.c (guest-side MobileGestalt probe).

mgprobe.c is the one live tool with no suite: it only builds on the macOS
runner (iphoneos SDK, Mach/XPC/CoreFoundation headers), so nothing here
compiles it. Instead this suite pins the contract the probe keeps with the
rest of the repo, all by reading the source: the two output paths rootfs.yml
reads back after the smoke, the 12 MGCopyAnswer keys, the fsync-after-every-
line discipline that keeps the log alive when QEMU is SIGKILLed, the
no-shell / no-fork rules the guest enforces (no /bin/sh on the image, fork
children hang, posix_spawn children never reach main), the probe window
(240 s warm-up, 12 x 60 s iterations), and the CI wiring that builds the
helper and installs it at /usr/local/bin/mgprobe. A drift in any of those
shows up here instead of as a silent empty mgprobe.txt after a smoke run.

Checks:
 1. OUT is the mobile Caches path rootfs.yml reads back;
 2. the system-domain log is /private/var/log/mgprobe-root.txt;
 3. GESTDIR is the mobilegestaltcache SystemGroup path;
 4. GESTPLIST is GESTDIR plus /Library/Caches/com.apple.MobileGestalt.plist;
 5. N_MG_KEYS is 12 and the mg_keys array holds exactly 12 keys;
 6. the 12 keys are distinct;
 7. the identity keys are present (ProductType, UniqueDeviceID,
    SerialNumber, HardwareModel);
 8. line() fsyncs after every line it writes;
 9. no fork / posix_spawn / system / popen / exec call in the code;
 10. no /bin/sh reference in the code (the guest image has no shell);
 11. the XPC probe targets com.apple.mobilegestalt.xpc;
 12. the control probe targets com.apple.cfprefsd.xpc.daemon;
 13. the XPC wait is 15 s;
 14. main() sleeps 240 s before the first iteration;
 15. main() runs 12 iterations of 60 s;
 16. dump_file caps a dump at 65536 bytes;
 17. dump_tree depths are 3 (SystemGroup), 4 (gestalt container),
     2 (Bundle dirs);
 18. the --system branch opens the root log fresh and writes start/done;
 19. a numeric argument runs one MGCopyAnswer call in-process;
 20. try_mg dlopens libMobileGestalt and dlsyms MGCopyAnswer;
 21. mgprobe.yml builds tools/mgprobe.c with the iphoneos clang;
 22. rootfs.yml reads back both logs and the installed binary;
 23. mkiosroot.sh installs the helper at /usr/local/bin/mgprobe and
     wires both launchd jobs (plain and --system).

Run: python tools/test_sweet_mgprobe.py
Exit status is 0 when every check passes. Static checks only, so it
runs on Windows too.
"""
import os
import re
import sys

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MGPROBE = os.path.join(HERE, 'mgprobe.c')
MGPROBE_YML = os.path.join(ROOT, '.github', 'workflows', 'mgprobe.yml')
ROOTFS_YML = os.path.join(ROOT, '.github', 'workflows', 'rootfs.yml')
MKIOSROOT = os.path.join(HERE, 'mkiosroot.sh')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def strip_comments(src):
    """Remove /* */ and // comments so the no-shell/no-fork checks
    read code and string literals only."""
    src = re.sub(r'/\*.*?\*/', '', src, flags=re.DOTALL)
    src = re.sub(r'//[^\n]*', '', src)
    return src


def func_body(src, signature):
    """Body of a function, from its signature to the closing brace
    at column 0."""
    m = re.search(re.escape(signature), src)
    if m is None:
        return None
    tail = src[m.end():]
    end = re.search(r'\n\}', tail)
    return tail[:end.start()] if end else tail


def main():
    src = open(MGPROBE, encoding='utf-8').read()
    code = strip_comments(src)

    # 1-4: the output paths and the gestalt cache paths.
    m = re.search(r'#define OUT "([^"]+)"', src)
    check('OUT is the mobile Caches path rootfs.yml reads back',
          m is not None and m.group(1) ==
          '/private/var/mobile/Library/Caches/mgprobe.txt',
          m.group(1) if m else 'no OUT define')
    check('the system-domain log is /private/var/log/mgprobe-root.txt',
          '"/private/var/log/mgprobe-root.txt"' in src)
    m = re.search(r'#define GESTDIR "([^"]+)"', src)
    check('GESTDIR is the mobilegestaltcache SystemGroup path',
          m is not None and m.group(1) ==
          '/private/var/containers/Shared/SystemGroup/'
          'systemgroup.com.apple.mobilegestaltcache',
          m.group(1) if m else 'no GESTDIR define')
    check('GESTPLIST is GESTDIR plus the cache plist path',
          '#define GESTPLIST GESTDIR '
          '"/Library/Caches/com.apple.MobileGestalt.plist"' in src)

    # 5-7: the 12 MGCopyAnswer keys.
    m = re.search(r'#define N_MG_KEYS (\d+)', src)
    n_keys = int(m.group(1)) if m else None
    m = re.search(r'static const char \*mg_keys\[\] = \{(.*?)\};',
                  src, re.DOTALL)
    keys = re.findall(r'"([^"]+)"', m.group(1)) if m else []
    check('N_MG_KEYS is 12 and the mg_keys array holds exactly 12 keys',
          n_keys == 12 and len(keys) == 12,
          f'N_MG_KEYS={n_keys}, keys={len(keys)}')
    check('the 12 keys are distinct', len(set(keys)) == len(keys) == 12,
          f'{len(keys)} keys, {len(set(keys))} distinct')
    check('the identity keys are present (ProductType, UniqueDeviceID, '
          'SerialNumber, HardwareModel)',
          all(k in keys for k in ('ProductType', 'UniqueDeviceID',
                                  'SerialNumber', 'HardwareModel')))

    # 8: every line is fsynced, so a SIGKILLed QEMU still leaves a log.
    body = func_body(code, 'static void line(')
    check('line() fsyncs after every line it writes',
          body is not None and 'fsync(fileno(out))' in body)

    # 9-10: the guest has no shell, and the spawn paths are all broken
    # there (fork children hang, posix_spawn children never reach main).
    bad = re.findall(r'\b(?:fork|posix_spawn|system|popen|execl|execle|'
                     r'execlp|execv|execve|execvp)\s*\(', code)
    check('no fork / posix_spawn / system / popen / exec call in the code',
          not bad, f'found: {bad}' if bad else '')
    check('no /bin/sh reference in the code',
          '/bin/sh' not in code)

    # 11-13: the XPC probes and their 15 s wait.
    check('the XPC probe targets com.apple.mobilegestalt.xpc',
          '"com.apple.mobilegestalt.xpc"' in src)
    check('the control probe targets com.apple.cfprefsd.xpc.daemon',
          '"com.apple.cfprefsd.xpc.daemon"' in src)
    check('the XPC wait is 15 s',
          'for (i = 0; i < 15 && !done; i++)' in code)

    # 14-15: the probe window — 240 s warm-up, 12 x 60 s iterations.
    main_body = func_body(code, 'int main(')
    check('main() sleeps 240 s before the first iteration',
          main_body is not None and 'sleep(240);' in main_body)
    check('main() runs 12 iterations of 60 s',
          main_body is not None and 'for (i = 0; i < 12; i++)' in main_body
          and 'sleep(60);' in main_body)

    # 16-17: the dump caps and depths.
    check('dump_file caps a dump at 65536 bytes',
          'total < 65536' in code)
    check('dump_tree depths are 3 (SystemGroup), 4 (gestalt container), '
          '2 (Bundle dirs)',
          'dump_tree("/private/var/containers/Shared/SystemGroup", 3)'
          in code
          and 'dump_tree(GESTDIR, 4)' in code
          and 'dump_tree("/private/var/containers/Bundle/Application", 2)'
          in code)

    # 18-19: the two alternate modes.
    check('the --system branch opens the root log fresh and writes '
          'start/done',
          'strcmp(argv[1], "--system") == 0' in code
          and 'fopen("/private/var/log/mgprobe-root.txt", "w")' in code
          and 'mgprobe --system start' in src
          and 'mgprobe --system done' in src)
    check('a numeric argument runs one MGCopyAnswer call in-process',
          'try_mg(atoi(argv[1]))' in code)

    # 20: the MGCopyAnswer lookup itself.
    check('try_mg dlopens libMobileGestalt and dlsyms MGCopyAnswer',
          'dlopen("/usr/lib/libMobileGestalt.dylib", RTLD_NOW)' in code
          and 'dlsym(h, "MGCopyAnswer")' in code)

    # 21-23: the CI wiring — build, read-back, install.
    yml = open(MGPROBE_YML, encoding='utf-8').read()
    check('mgprobe.yml builds tools/mgprobe.c with the iphoneos clang',
          'tools/mgprobe.c' in yml
          and 'xcrun -sdk iphoneos clang' in yml)
    yml = open(ROOTFS_YML, encoding='utf-8').read()
    check('rootfs.yml reads back both logs and the installed binary',
          '/mnt/post/private/var/mobile/Library/Caches/mgprobe.txt'
          in yml
          and '/mnt/post/private/var/log/mgprobe-root.txt' in yml
          and '/mnt/post/usr/local/bin/mgprobe' in yml)
    sh = open(MKIOSROOT, encoding='utf-8').read()
    check('mkiosroot.sh installs the helper at /usr/local/bin/mgprobe '
          'and wires both launchd jobs',
          'install -m 755 "$mgprobe_bin" '
          '"$work/root/usr/local/bin/mgprobe"' in sh
          and "'/usr/local/bin/mgprobe'" in sh
          and "'/usr/local/bin/mgprobe', '--system'" in sh)

    passed = sum(1 for _, ok in results if ok)
    print(f'\n{passed}/{len(results)} checks passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
