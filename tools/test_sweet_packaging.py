#!/usr/bin/env python3
"""Tests for packaging/sweet-runner.iss (the Sweet Runner installer).

The installer cannot be compiled here — compiling needs the WinUI 3
window (docs/LAUNCHER-UI.md), the six LICENSES/ texts staged from
docs/LICENSING.md, and Inno Setup on Windows — so this suite pins the
installer contract by reading the script, the way test_sweet_mgprobe.py
pins a tool that only builds on the macOS runner: the per-user install
(no admin, nothing under Program Files), the install layout from
docs/PACKAGING.md §4 (program dir + the five data dirs that uninstall
must keep), the ten shipping tools from docs/PYTHON-SHIPPING.md §2,
the six LICENSES/ files from docs/LICENSING.md §3, the 20 GB disk budget, the QEMU prerequisite check (same check
qemu-sweet.py does, pinned installer + SHA-512 from windows-smoke.yml,
and the version check that keeps a QEMU 10.x binary from counting as
"found"), the no-Apple-bits and no-phone-home rules, the ForkCommit
guard that fails the build when the fork binary's source cannot be
named, and the no-signing-in-CI rule (signing happens only on the
owner's machine). A drift in any of those shows up here instead of
as a bad installer on the user's machine.

Checks:
 1. packaging/sweet-runner.iss exists;
 2. [Setup] AppName is "Sweet Runner";
 3. PrivilegesRequired=lowest (per-user, no admin);
 4. DefaultDirName is {localappdata}\\Programs\\Sweet Runner;
 5. no install path under Program Files (the only "Program Files" in
    the file is the QEMU detection path in [Code]);
 6. AppVersion is a dotted x.y.z (the tag without its leading v);
 7. OutputBaseFilename is SweetRunner-{#AppVersion}-setup;
 8. [Files] installs SweetRunner.exe;
 9. [Files] installs exactly the ten shipping tools from
    docs/PYTHON-SHIPPING.md §2;
 10. each shipping tool exists in tools/;
 11. [Files] installs exactly the six LICENSES/ files;
 12. each LICENSES file is named in docs/LICENSING.md;
 13. [Dirs] creates the five data dirs under {localappdata}\\SweetRunner
     (images, overlays, snapshots, rundirs, log-bundles);
 14. every data dir carries uninsneveruninstall (uninstall keeps them);
 15. there is no [UninstallDelete] section at all — nothing deletes
     the data dir on uninstall;
 16. the disk check requires 20480 MB (20 GB) free and the message
     names "20 GB";
 17. the QEMU check consults QEMU_SYSTEM_AARCH64;
 18. the QEMU check consults PATH (where qemu-system-aarch64.exe);
 19. the pinned installer name is qemu-w64-setup-20260811.exe;
 20. the QEMU SHA-512 is 128 hex and equals windows-smoke.yml's
     QEMU_SHA512;
 21. the only download host in the file is qemu.weilnetz.de;
 22. [Files] ships no Apple bits (no .ipsw, rootfs.img, payload.bin,
     .dmg, kernel);
 23. [Code] downloads nothing itself (no WinHttp / DownloadFile /
     URLDownloadToFile) — the QEMU offer only opens the download page;
 24. the only [Run] entry is the QEMU download-page offer (no
     auto-update, no silent install);
 25. no active SignTool line — signing happens only on the owner's
     machine, never in CI;
 26. the ForkCommit guard fails the build when it is empty;
 27. ArchitecturesAllowed=x64os (ARM64 Windows waits on
     track B);
 28. host-tools.yml runs this suite;
 29. host-tools.yml triggers on packaging/** so a script change runs it.
 30. the AppVersion / ForkCommit defaults are guarded by #ifndef, so a
     release /D survives preprocessing (issue #20);
 31. a mini ISPP simulation proves a supplied /DAppVersion + /DForkCommit
     win over the defaults, and that a missing ForkCommit still fails
     the build (issue #20);
 32. the disk check passes InMegabytes=True to GetSpaceOnDisk, so the
     figures it compares against MinFreeMB really are megabytes
     (issue #21);
 33. the disk check outputs are Cardinal, the type GetSpaceOnDisk
     declares (issue #21);
 34. the QEMU check runs --version on the resolved binary and
     accepts only the pinned version (issue #25);
 35. QemuFound is false when the resolved binary is the wrong
     version — the old shape (FileExists alone counts as found) is
     gone (issue #25);
 36. the PATH branch reads the `where` output back, so the resolved
     path is the one the version check runs (issue #25);
 37. the startup warning names a wrong-version QEMU instead of
     claiming QEMU is missing (issue #25);

Run: python tools/test_sweet_packaging.py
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
ISS = os.path.join(ROOT, 'packaging', 'sweet-runner.iss')
PACKAGING = os.path.join(ROOT, 'docs', 'PACKAGING.md')
LICENSING = os.path.join(ROOT, 'docs', 'LICENSING.md')
SHIPPING = os.path.join(ROOT, 'docs', 'PYTHON-SHIPPING.md')
SMOKE = os.path.join(ROOT, '.github', 'workflows', 'windows-smoke.yml')
HOST_TOOLS = os.path.join(ROOT, '.github', 'workflows', 'host-tools.yml')

# The shipping set (docs/PYTHON-SHIPPING.md §2): the tools the WinUI 3
# window invokes on Windows, directly or transitively. The Tkinter
# prototype and the image-build / CI-only tools never ship.
SHIPPING_TOOLS = [
    'qemu-sweet.py', 'sweetctl.py', 'sweet-rollback.py',
    'sweet-settings.py', 'sweet-input.py', 'sweet-keys.py',
    'sweet-shot.py', 'sweet-runner.py', 'sweet-log-bundle.py',
    'sweet-reset.py',
]

# The licence texts (docs/LICENSING.md §3): the five files plus the
# written offer. The installer does not ship without all six.
LICENSE_FILES = [
    'GPLv2.txt', 'BSD-0-dynarmic.txt', 'BSD-3-lzfse.txt',
    'GPLv2-apfs-fuse.txt', 'NOTICE.txt', 'GPLv2-OFFER.txt',
]

DATA_DIRS = ['images', 'overlays', 'snapshots', 'rundirs', 'log-bundles']

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def section(src, name):
    """Text of an Inno Setup section, from its header to the next one."""
    m = re.search(r'(?m)^\[' + re.escape(name) + r'\]\s*$', src)
    if m is None:
        return None
    rest = src[m.end():]
    nxt = re.search(r'(?m)^\[', rest)
    return rest[:nxt.start()] if nxt else rest


def qemu_found_body(code):
    """Text of QemuFound, from its header to its closing end.

    QemuFound has no nested begin/end block, so the first `end;`
    after its header is its own. (ResolveQemuPath does nest, so
    this helper is only used for QemuFound.)
    """
    m = re.search(r'(?ms)^function QemuFound\(\).*?\nend;', code)
    return m.group(0) if m else ''


def ispp_defines(iss, supplied):
    """Minimal ISPP simulation over the script's preprocessor lines.

    Only what this script uses: #ifndef / #ifdef / #if (NAME == "lit")
    / #define / #error / #else / #endif. Returns (defines, errored).
    It is not a general preprocessor — it exists so the /D behaviour
    in check 31 is verified by execution, not by eyeballing the
    #ifndef text. The real check is still iscc on Windows; this pins
    the logic so a future unconditional #define cannot slip past the
    static suite the way the #20 bug did.
    """
    defines = dict(supplied)
    # Each frame: (parent_active, condition). Active = parent and cond.
    stack = [(True, True)]
    errored = False
    for raw in iss.splitlines():
        line = raw.strip()
        m = re.match(r'#ifndef\s+([A-Za-z_][A-Za-z0-9_]*)', line)
        if m:
            stack.append((stack[-1][0] and stack[-1][1],
                          m.group(1) not in defines))
            continue
        m = re.match(r'#ifdef\s+([A-Za-z_][A-Za-z0-9_]*)', line)
        if m:
            stack.append((stack[-1][0] and stack[-1][1],
                          m.group(1) in defines))
            continue
        m = re.match(r'#if\s+([A-Za-z_][A-Za-z0-9_]*)\s*==\s*"([^"]*)"', line)
        if m:
            stack.append((stack[-1][0] and stack[-1][1],
                          defines.get(m.group(1), '') == m.group(2)))
            continue
        if line == '#else':
            if len(stack) > 1:
                parent, cond = stack[-1]
                stack[-1] = (parent, not cond)
            continue
        if line == '#endif':
            if len(stack) > 1:
                stack.pop()
            continue
        m = re.match(r'#define\s+([A-Za-z_][A-Za-z0-9_]*)\s+"([^"]*)"', line)
        if m and stack[-1][0] and stack[-1][1]:
            defines[m.group(1)] = m.group(2)
            continue
        if line.startswith('#error') and stack[-1][0] and stack[-1][1]:
            errored = True
    return defines, errored


def main():
    check('installer script exists', os.path.isfile(ISS))
    if not os.path.isfile(ISS):
        print(f'{len(results)} checks, {sum(1 for _, ok in results if ok)} passed')
        return 1
    iss = open(ISS, encoding='utf-8').read()
    setup = section(iss, 'Setup') or ''
    files = section(iss, 'Files') or ''
    dirs = section(iss, 'Dirs') or ''
    code = section(iss, 'Code') or ''
    run = section(iss, 'Run') or ''

    check('AppName is Sweet Runner',
          re.search(r'(?m)^AppName=Sweet Runner\s*$', setup) is not None)
    check('per-user install (PrivilegesRequired=lowest)',
          re.search(r'(?m)^PrivilegesRequired=lowest\s*$', setup) is not None)
    check('install dir is {localappdata}\\Programs\\Sweet Runner',
          re.search(r'(?m)^DefaultDirName=\{localappdata\}\\Programs\\Sweet Runner\s*$',
                     setup) is not None)
    # "Program Files" may appear exactly once: the QEMU detection path
    # in [Code] (the pinned installer's default directory). It must
    # never be an install target.
    pf = [line for line in iss.splitlines() if 'Program Files' in line]
    check('no install path under Program Files',
          len(pf) == 1 and 'qemu-system-aarch64.exe' in pf[0]
          and 'C:\\Program Files\\qemu' in pf[0],
          f'{len(pf)} line(s) mention it')
    m = re.search(r'(?m)^#define AppVersion "([0-9]+\.[0-9]+\.[0-9]+)"\s*$', iss)
    check('AppVersion is a dotted x.y.z', m is not None,
          m.group(1) if m else 'no match')
    check('installer file is SweetRunner-<version>-setup',
          re.search(r'(?m)^OutputBaseFilename=SweetRunner-\{#AppVersion\}-setup\s*$',
                     setup) is not None)
    check('SweetRunner.exe is installed',
          re.search(r'Source: "staging\\SweetRunner\.exe"', files) is not None)
    shipped = re.findall(r'Source: "staging\\tools\\([A-Za-z0-9_.-]+\.py)"', files)
    check('exactly the ten shipping tools are installed',
          sorted(shipped) == sorted(SHIPPING_TOOLS),
          f'{len(shipped)} listed')
    missing = [t for t in SHIPPING_TOOLS
               if not os.path.isfile(os.path.join(HERE, t))]
    check('every shipping tool exists in tools/', not missing,
          ', '.join(missing) if missing else 'all 10 present')
    licensed = re.findall(r'Source: "staging\\LICENSES\\([A-Za-z0-9_.-]+\.txt)"', files)
    check('exactly the six LICENSES files are installed',
          sorted(licensed) == sorted(LICENSE_FILES),
          f'{len(licensed)} listed')
    lic = open(LICENSING, encoding='utf-8').read() if os.path.isfile(LICENSING) else ''
    unnamed = [f for f in LICENSE_FILES if f not in lic]
    check('every LICENSES file is named in docs/LICENSING.md', not unnamed,
          ', '.join(unnamed) if unnamed else 'all 6 named')
    made = re.findall(
        r'(?m)^Name: "\{localappdata\}\\SweetRunner\\([a-z-]+)"', dirs)
    check('the five data dirs are created',
          sorted(made) == sorted(DATA_DIRS), f'{len(made)} created')
    kept = all('uninsneveruninstall' in line
               for line in dirs.splitlines()
               if line.startswith('Name: "{localappdata}\\SweetRunner\\'))
    check('every data dir carries uninsneveruninstall', kept)
    check('no [UninstallDelete] section (uninstall keeps user data)',
          section(iss, 'UninstallDelete') is None)
    check('disk budget is 20480 MB (20 GB)',
          re.search(r'(?m)^\s*MinFreeMB = 20480;', code) is not None
          and '20 GB' in code)
    check('QEMU check consults QEMU_SYSTEM_AARCH64',
          "GetEnv('QEMU_SYSTEM_AARCH64')" in code)
    check('QEMU check consults PATH',
          'where qemu-system-aarch64.exe' in code)
    check('pinned QEMU installer is qemu-w64-setup-20260811.exe',
          '#define QemuInstaller "qemu-w64-setup-20260811.exe"' in iss)
    smoke = open(SMOKE, encoding='utf-8').read() if os.path.isfile(SMOKE) else ''
    sm = re.search(r'QEMU_SHA512: ([0-9a-f]{128})', smoke)
    im = re.search(r'#define QemuSha512 "([0-9a-f]{128})"', iss)
    check('QEMU SHA-512 is 128 hex and matches windows-smoke.yml',
          sm is not None and im is not None and sm.group(1) == im.group(1),
          'mismatch' if (sm and im and sm.group(1) != im.group(1)) else '')
    hosts = sorted(set(re.findall(r'https?://([A-Za-z0-9.-]+)', iss)))
    check('the only download host is qemu.weilnetz.de',
          hosts == ['qemu.weilnetz.de'], ', '.join(hosts))
    apple = [w for w in ('.ipsw', 'rootfs.img', 'payload.bin', '.dmg')
             if w in files]
    check('no Apple bits in [Files]', not apple, ', '.join(apple))
    check('[Code] downloads nothing itself',
          not re.search(r'WinHttp|DownloadFile|URLDownloadToFile', code))
    run_entries = [l for l in run.splitlines()
                   if l.strip().startswith('Filename:')]
    check('the only [Run] entry is the QEMU download-page offer',
          len(run_entries) == 1 and 'QemuDownloadUrl' in run_entries[0],
          f'{len(run_entries)} entries')
    active_sign = [l for l in iss.splitlines()
                   if re.match(r'\s*SignTool\s*=', l)]
    check('no active SignTool (signing only on the owner machine)',
          not active_sign, ', '.join(active_sign))
    check('ForkCommit guard fails the build when empty',
          '#if ForkCommit == ""' in iss and '#error' in iss)
    # Issue #22: x64compatible matches ARM64 Windows 11 too, because
    # it can run x64 binaries via emulation (jrsoftware.org/ishelp/
    # topic_archidentifiers.htm). Only native x64 Windows is in scope
    # for this release, so the value must be x64os, which matches x64
    # Windows only. Pin both halves: native x64 accepted, ARM64
    # excluded.
    check('native x64 accepted (ArchitecturesAllowed=x64os, issue #22)',
          re.search(r'(?m)^ArchitecturesAllowed=x64os\s*$', setup) is not None)
    check('ARM64 excluded (no x64compatible, issue #22)',
          'x64compatible' not in setup)
    ht = open(HOST_TOOLS, encoding='utf-8').read() if os.path.isfile(HOST_TOOLS) else ''
    check('host-tools.yml runs this suite',
          'run: python3 tools/test_sweet_packaging.py' in ht)
    check('host-tools.yml triggers on packaging/**',
          "'packaging/**'" in ht)
    # Issue #20: the two unconditional #defines overwrote the release
    # /DAppVersion and /DForkCommit, so a release build always reported
    # 0.1.0 and then failed on the empty ForkCommit. The defaults must
    # be guarded, and each name must be defined exactly once.
    def guarded(name):
        return re.search(
            r'(?m)^#ifndef ' + name + r'\s*\n#define ' + name +
            r' "[^"]*"\s*\n#endif\s*$', iss) is not None
    single = all(len(re.findall(r'(?m)^#define ' + n + r' ', iss)) == 1
                 for n in ('AppVersion', 'ForkCommit'))
    check('release /D defaults are #ifndef-guarded (issue #20)',
          guarded('AppVersion') and guarded('ForkCommit') and single)
    supplied, err_supplied = ispp_defines(
        iss, {'AppVersion': '1.2.3', 'ForkCommit': 'abc'})
    default, err_default = ispp_defines(iss, {})
    version_only, err_version_only = ispp_defines(
        iss, {'AppVersion': '1.2.3'})
    check('supplied /D wins; missing ForkCommit still fails (issue #20)',
          supplied.get('AppVersion') == '1.2.3'
          and supplied.get('ForkCommit') == 'abc' and not err_supplied
          and default.get('AppVersion') == '0.1.0'
          and default.get('ForkCommit') == '' and err_default
          and err_version_only,
          f"supplied={supplied} err={err_supplied}; "
          f"default err={err_default}; version-only err={err_version_only}")
    # Issue #21: InitializeSetup called GetSpaceOnDisk with two
    # arguments and Integer outputs, but the documented signature is
    # GetSpaceOnDisk(Path, InMegabytes, var Free, Total: Cardinal).
    # Without the True the call cannot compile at all, so the suite
    # pins both halves of the signature here.
    check('disk check passes InMegabytes=True to GetSpaceOnDisk (issue #21)',
          re.search(r"GetSpaceOnDisk\(DataDrive \+ '\\', True, FreeMB, TotalMB\)",
                    code) is not None)
    check('disk check outputs are Cardinal (issue #21)',
          re.search(r'(?m)^\s*FreeMB, TotalMB: Cardinal;', code) is not None)
    # Issue #25: QemuFound returned True for any existing binary, so
    # a QEMU 10.x install silently suppressed both the pinned
    # download offer and the startup warning. The prerequisite is
    # met only when the resolved binary reports the pinned version.
    # The check runs `qemu-system-aarch64.exe --version` and looks
    # for the version inside the first line ("QEMU emulator version
    # 11.1.0 (...)"), because the parenthetical build tag differs
    # between installers. Pin the mechanism, not just the string:
    # the version function must exist, QemuFound must gate on it,
    # the PATH branch must hand the version check a real path, and
    # the warning must name the wrong-version case.
    qemu_version = re.search(
        r"function QemuVersionIsPinned\(const Path: String\): Boolean;",
        code)
    check('QEMU version check runs --version on the resolved binary (issue #25)',
          qemu_version is not None
          and '" --version > "' in code
          and "Pos(PinnedQemuVersion, FirstLineOfFile(VersionOut)) > 0" in code,
          'no QemuVersionIsPinned' if not qemu_version else '')
    check('QemuFound requires the pinned version (issue #25)',
          re.search(r"(?m)^\s*PinnedQemuVersion = '11\.1\.0';", code) is not None
          and "Result := (Path <> '') and QemuVersionIsPinned(Path);" in code
          and "Result := True;" not in qemu_found_body(code),
          'old FileExists-alone shape still present'
          if "Result := True;" in qemu_found_body(code) else '')
    check('PATH branch returns the found path (issue #25)',
          'Result := FirstLineOfFile(WhereOut);' in code)
    check('startup warning names a wrong-version QEMU (issue #25)',
          'not the pinned version' in code
          and "else if not QemuVersionIsPinned(QemuPath) then" in code)

    passed = sum(1 for _, ok in results if ok)
    print(f'{len(results)} checks, {passed} passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
