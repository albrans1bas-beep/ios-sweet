#!/usr/bin/env python3
"""Tests for packaging/sweet-runner.iss (the Sweet Runner installer).

A full release build needs the WinUI 3 window (docs/LAUNCHER-UI.md) and
the real embeddable runtime, neither of which exists on a test host, so
most of this suite pins the installer contract by reading the script,
the way test_sweet_mgprobe.py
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
 5. no install path under Program Files (every "Program Files"
    in the file is a QEMU detection path in [Code]);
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
 19. the installer and windows-smoke.yml use the same archived
     qemu-w64-setup-20260811.exe download;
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
 38. ResolveQemuPath probes the launcher's fallback directories, in
     the launcher's order (issue #28);
 39. PATH is consulted before the fallback directories, the way
     find_qemu does (issue #28);
 40. a Windows fixture with the pinned binary only under D:\\QEMU
     resolves there, and PATH / the env var still win when set
     (issue #28);
 42. the native x64 QEMU wins over an x86 copy in Program Files
     (x86): the installer probes commonpf64, not pf, which in
     32-bit install mode is the x86 path (issue #37);
 43. FirstLineOfFile reads into an AnsiString — the type
     LoadStringFromFile declares — and decodes it into a String,
     so the script compiles (issue #34);
 44. the env var is probed before PATH in ResolveQemuPath, so an
     explicit QEMU_SYSTEM_AARCH64 wins over a PATH binary
     (issue #38);
 45. a fixture with the env var and PATH naming different valid
     binaries resolves to the env var's binary (issue #38);
 46. moving the env probe below the PATH probe (the issue's own
     mutation) flips the order and the fixture, so a future
     reorder cannot stay green (issue #38);
 47. no { ... } comment in [Code] nests a brace: the Inno Setup
     lexer ends a brace comment at the first }, so a {pf} or
     {#QemuSha512} in a comment's prose would expose the rest as
     code and block compilation — and a control mutation proves
     the detector catches one (issue #39);
 48. no f-string in this file carries a backslash inside a {...}
     replacement field: Python 3.11 rejects that at parse time,
     so one bad diagnostic killed the whole suite on the Windows
     sweep before a check ran — and a control mutation proves the
     detector flags the exact old shape (issue #47);
 49. when Inno Setup (>= 6.3) is on the host, the real script
     compiles against a staged copy and writes the versioned
     artefact, so the Pascal type fixes and the comment-lexer fix
     are proven by the compiler instead of pinned as text
     (issues #20/#21/#22/#34/#39);
 50. the same compile with no /DForkCommit fails at the #error, so
     an unnamed fork binary cannot be built (issue #20);
 51. the issue #37 probe hook is present and gated: SWEET_QEMU_PROBE_DIRS
     replaces the built-in fallback list only when set, and
     SWEET_QEMU_PROBE_LOG records the path ResolveQemuPath selected;
 52. requesting a probe log stops InitializeSetup before Setup copies a
     file, creates a Start-menu entry or registers an uninstaller, so
     the runtime fixture leaves nothing behind (issue #37);
 53. with ISCC on the host, the compiled installer runs silently against
     synthetic native and x86 directory trees: the native binary wins,
     reversing the list flips the answer, and nothing is installed
     (issue #37).
     Checks 49-50 and 53 are skipped, loudly, when ISCC is absent —
     they never pretend to have run.

Run: python tools/test_sweet_packaging.py
Exit status is 0 when every check passes. Everything except the
optional compile / probe run (checks 49-50 and 53) is static, so it
runs on Windows too.
"""
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize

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


def resolve_qemu_path_body(code):
    """Text of ResolveQemuPath, from its header to its closing end.

    The nested blocks are indented, so the closing `end;` is the
    first one at column 0 after the header.
    """
    m = re.search(r'(?ms)^function ResolveQemuPath\(\).*?^end;', code)
    return m.group(0) if m else ''


def initialize_setup_body(code):
    """Text of InitializeSetup, from its header to its closing end."""
    m = re.search(r'(?ms)^function InitializeSetup\(\): Boolean;.*?^end;', code)
    return m.group(0) if m else ''


def strip_pascal_comments(src):
    """Remove Pascal comments the way the Inno Setup lexer sees them.

    A { ... } comment ends at the FIRST }, it does not nest — a
    {pf} or {#QemuSha512} inside a comment's prose ends the comment
    early and exposes the rest of the prose as code (issue #39).
    // comments run to end of line. Braces inside single-quoted
    Pascal strings ('{tmp}') and double-quoted Inno values
    ("{app}") are not comments at all. A // inside a double-quoted
    value (the https:// in a #define) is not a comment either, so
    only lines outside a quoted value are truncated in the stripped
    view; checks that need those lines read the raw script.
    """
    out = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c == "'":
            j = i + 1
            while j < n:
                if src[j] == "'":
                    if j + 1 < n and src[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            out.append(src[i:j + 1])
            i = j + 1
        elif c == '"':
            j = src.find('"', i + 1)
            if j == -1:
                out.append(src[i:])
                break
            out.append(src[i:j + 1])
            i = j + 1
        elif c == '/' and i + 1 < n and src[i + 1] == '/':
            j = src.find('\n', i)
            i = n if j == -1 else j
        elif c == '{':
            j = src.find('}', i)
            i = n if j == -1 else j + 1
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def nested_brace_comments(src):
    """Lines where a { ... } comment's prose contains another {.

    Uses the same first-} rule as strip_pascal_comments, so a hit
    is exactly what the Inno Setup lexer would end early on. Each
    hit is (line number, first 60 characters of the comment body).
    """
    bad = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c == "'":
            j = i + 1
            while j < n:
                if src[j] == "'":
                    if j + 1 < n and src[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
        elif c == '"':
            j = src.find('"', i + 1)
            i = n if j == -1 else j + 1
        elif c == '/' and i + 1 < n and src[i + 1] == '/':
            j = src.find('\n', i)
            i = n if j == -1 else j
        elif c == '{':
            j = src.find('}', i)
            if j == -1:
                bad.append((src[:i].count('\n') + 1, 'unterminated comment'))
                break
            if '{' in src[i + 1:j]:
                bad.append((src[:i].count('\n') + 1,
                            src[i + 1:j][:60].replace('\n', ' ')))
            i = j + 1
        else:
            i += 1
    return bad


def iss_fallback_dirs(body):
    """Fallback directories ResolveQemuPath probes, in order.

    Each fallback branch names '<dir>\\qemu-system-aarch64.exe' as
    a single-quoted literal; the `where` probe names the binary
    without a preceding backslash, so it is not picked up.
    {commonpf64} expands to the native x64 Program Files path,
    which on a standard machine is C:\\Program Files; {pf} expands
    to the x86 path (Setup runs in 32-bit install mode by default),
    which on a standard machine is C:\\Program Files (x86) — issue
    #37. Expanding {pf} to the native path here is what masked the
    bug: the suite compared equal lists while Setup and the
    launcher resolved to different binaries.
    """
    dirs = []
    for lit in re.findall(
            r"FileExists\((?:ExpandConstant\()?'([^']*\\qemu-system-aarch64\.exe)'",
            body):
        d = lit[:len(lit) - len('\\qemu-system-aarch64.exe')]
        d = d.replace('{commonpf64}', 'C:\\Program Files')
        d = d.replace('{pf}', 'C:\\Program Files (x86)')
        dirs.append(d.lower())
    return dirs


def launcher_fallback_dirs(src):
    """Fallback directories find_qemu probes, in order.

    Parsed from tools/qemu-sweet.py: os.path.join(pf, '<dir>')
    entries use the ProgramFiles env var, r'...' entries are
    literal paths. Normalised the same way as iss_fallback_dirs so
    the two lists compare directly.
    """
    m = re.search(r'(?ms)def find_qemu\(.*?\n    for d in \((.*?)\)\s*:', src)
    if m is None:
        return []
    dirs = []
    for joined, literal in re.findall(
            r"os\.path\.join\(pf, '([^']+)'\)|r'([^']+)'", m.group(1)):
        if joined:
            dirs.append(('C:\\Program Files\\' + joined).lower())
        else:
            dirs.append(literal.lower())
    return dirs


def resolve_qemu_sim(dirs, files, env_path='', path_entries=(), order=None):
    """Mirror of ResolveQemuPath over a fake filesystem.

    dirs is the fallback-directory list extracted from the .iss, in
    order; files is the set of paths that exist. Only what the
    installer consults: the env var, PATH entries in order, then
    each fallback directory in order — but in the order the .iss
    actually probes them, which the caller passes in from
    resolve_qemu_probe_order. The order has no default here on
    purpose (issue #38): the old shape hard-coded env-first, so
    moving the env block below the `where` block in the .iss left
    the suite green while Setup picked the PATH binary. '' when
    nothing resolves. The real check is still a compiled installer
    run on Windows; this pins the order so a future .iss edit that
    drops a fallback directory, or reorders the probes, fails here
    first — the same reason check 31 simulates the preprocessor
    instead of eyeballing the #ifndef text.
    """
    if order is None:
        raise ValueError(
            'probe order must come from resolve_qemu_probe_order, '
            'never from this suite (issue #38)')
    for probe in order:
        if probe == 'env':
            if env_path and env_path in files:
                return env_path
        elif probe == 'path':
            for entry in path_entries:
                if entry in files:
                    return entry
        elif probe == 'fallback':
            for d in dirs:
                cand = d + '\\qemu-system-aarch64.exe'
                if cand in files:
                    return cand
    return ''


def resolve_qemu_probe_order(body):
    """Order of the env / PATH / fallback probes in ResolveQemuPath.

    Read off the installer text, from the first occurrence of each
    probe's marker: GetEnv('QEMU_SYSTEM_AARCH64'), the `where`
    probe, and the first fallback-directory FileExists. Returns
    e.g. ['env', 'path', 'fallback']; a probe that is missing is
    absent from the list. The order comes from the script, never
    from this suite's assumptions — that is the point of issue #38.
    """
    probes = []
    env_at = body.find("GetEnv('QEMU_SYSTEM_AARCH64')")
    if env_at >= 0:
        probes.append((env_at, 'env'))
    path_at = body.find('where qemu-system-aarch64.exe')
    if path_at >= 0:
        probes.append((path_at, 'path'))
    fallback_at = min(
        (body.find(d) for d in
         ("{commonpf64}\\QEMU", "{commonpf64}\\qemu",
          "C:\\Program Files\\QEMU", "D:\\QEMU", "D:\\qemu")
         if body.find(d) >= 0),
        default=-1)
    if fallback_at >= 0:
        probes.append((fallback_at, 'fallback'))
    probes.sort()
    return [name for _, name in probes]


def move_env_probe_after_path(body):
    """ResolveQemuPath with the env probe moved below the PATH probe.

    The mutation from issue #38: the EnvPath assignment and its
    if/Exit block move below the where/ResultCode block, above the
    fallback directories. Used only as a control — the order
    extraction and the fixture must both catch it, so a future
    .iss edit that reorders the probes cannot stay green.
    """
    start = body.find("  EnvPath := GetEnv('QEMU_SYSTEM_AARCH64');")
    if start < 0:
        return body
    end = body.find('  end;', start) + len('  end;')
    block = body[start:end]
    rest = body[:start] + body[end:]
    anchor = rest.find('  { Launcher fallback directories')
    if anchor < 0:
        return body
    return rest[:anchor] + block + '\n' + rest[anchor:]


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


def fstring_backslash_violations(src):
    """(line, snippet) for every f-string with a backslash in a {...}.

    Python 3.11 rejects a backslash inside an f-string's replacement
    field at parse time (PEP 701 lifted this only in 3.12), so one
    such diagnostic kills the whole module on the Windows sweep
    before a single check runs (issue #47). On 3.12+ the tokenizer
    splits f-strings, so walk the token stream and flag a STRING
    token carrying a backslash while inside an f-string {...}.
    Returns None before 3.12, where the tokenizer does not split
    f-strings — but there a violation would already have failed
    parsing, so the check passing there proves nothing either way
    and the suite just does not run this detector.
    A replacement field can hold nested braces — a dict or set
    literal, a nested replacement field in a format spec — so
    track the brace depth inside the field (issue #56): the first
    } only closes the field when the depth is back to one, or a
    backslash after a nested literal is missed and the guard
    passes source 3.11 rejects.
    """
    if not hasattr(tokenize, 'FSTRING_START'):
        return None
    bad = []
    stack = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        t = tok.type
        if t == tokenize.FSTRING_START:
            stack.append('f')
        elif t == tokenize.FSTRING_END:
            if stack and stack[-1] == 'f':
                stack.pop()
        elif t == tokenize.OP and tok.string == '{':
            if stack and stack[-1] == 'f':
                stack.append(('expr', 1))
            elif stack and isinstance(stack[-1], tuple):
                stack[-1] = ('expr', stack[-1][1] + 1)
        elif t == tokenize.OP and tok.string == '}':
            if stack and isinstance(stack[-1], tuple):
                if stack[-1][1] == 1:
                    stack.pop()
                else:
                    stack[-1] = ('expr', stack[-1][1] - 1)
        elif t == tokenize.STRING and stack and isinstance(stack[-1], tuple) \
                and '\\' in tok.string:
            bad.append((tok.start[0], tok.string[:60]))
    return bad


def find_iscc():
    """Path to Inno Setup's compiler, or None.

    The releaser's machine has it; CI does not. An explicit ISCC env
    var wins, then PATH, then the two default install layouts
    (per-user and machine-wide). Inno Setup 6.3 is the floor: older
    compilers reject ArchitecturesAllowed=x64os and misread the
    BOM-less UTF-8 script.
    """
    for cand in (os.environ.get('ISCC'), shutil.which('iscc'),
                 shutil.which('ISCC')):
        if cand and os.path.isfile(cand):
            return cand
    roots = [os.environ.get('LOCALAPPDATA') or '',
             os.environ.get('ProgramFiles(x86)') or '',
             os.environ.get('ProgramFiles') or '']
    for root in roots:
        if not root:
            continue
        for sub in ('Programs', ''):
            cand = os.path.join(root, sub, 'Inno Setup 6', 'ISCC.exe')
            if os.path.isfile(cand):
                return cand
    return None


def stage_installer(tmp):
    """Copy the script + its inputs into tmp, returning (script, error).

    The real build stages the window, the ten tools, the embeddable
    runtime and the six licence texts. A test host has neither the
    WinUI 3 window nor the runtime, so the two binaries get a real
    file as a stand-in — the compile only checks that each Source:
    path resolves. The licences are generated by the real tool, not
    a fixture, because that tool is what the release build runs.
    """
    pkg = os.path.join(tmp, 'packaging')
    staging = os.path.join(pkg, 'staging')
    os.makedirs(os.path.join(staging, 'tools'))
    os.makedirs(os.path.join(staging, 'python-embed'))
    script = os.path.join(pkg, 'sweet-runner.iss')
    shutil.copy2(ISS, script)
    for name in SHIPPING_TOOLS:
        shutil.copy2(os.path.join(HERE, name),
                     os.path.join(staging, 'tools', name))
    r = subprocess.run(
        [sys.executable, os.path.join(HERE, 'sweet-package-licenses.py'),
         '--fork-commit', '0' * 40, '--out',
         os.path.join(staging, 'LICENSES')],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=120)
    if r.returncode != 0:
        return script, 'licence staging failed: ' + (r.stderr or r.stdout).strip()[-200:]
    for dest in (os.path.join(staging, 'SweetRunner.exe'),
                 os.path.join(staging, 'python-embed', 'python.exe')):
        shutil.copy2(sys.executable, dest)
    return script, ''


def run_iscc(iscc, script, version=None, commit=None):
    """(exit code, combined output) from one ISCC run."""
    args = [iscc]
    if version is not None:
        args.append('/DAppVersion=' + version)
    if commit is not None:
        args.append('/DForkCommit=' + commit)
    args.append(script)
    r = subprocess.run(args, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=300)
    return r.returncode, (r.stdout or '') + (r.stderr or '')


def probe_hook_ok(code):
    """The #37 hook is gated, and only replaces the fallbacks when set.

    The guard is on the built-in block, not on each branch: any mutation
    that drops the `not` (or the override's GetEnv) makes this fail, so a
    future edit cannot silently make the test hook the production path.
    """
    body = resolve_qemu_path_body(code)
    guard = "if (not UseOverride) and (Result = '') then"
    return (guard in body
            and "GetEnv('SWEET_QEMU_PROBE_DIRS')" in body
            and "UseOverride := OverrideDirs <> ''" in body
            and 'SaveStringToFile(ProbeLog, Result, False)' in body)


def run_qemu_probe_fixture(setup, tmp):
    """Silent-run proof that the fallback loop picks the first existing dir.

    SWEET_QEMU_PROBE_DIRS supplies two synthetic trees (native first, then
    x86), each with a stub binary. SWEET_QEMU_PROBE_LOG makes the installer
    write the path ResolveQemuPath selected and stop before Setup copies a
    file, creates a Start-menu entry or registers an uninstaller, so the
    fixture leaves nothing behind. A second run with the list reversed must
    report the x86 stub: the log follows the probe order instead of being a
    hard-coded answer.

    This proves the real compiled loop executes and honours list order. The
    mapping of the *built-in* list to native {commonpf64} before any x86
    path stays a static pin (check 42): Setup's constants cannot name a
    scratch directory, so the override supplies the order at run time.
    """
    native = os.path.join(tmp, 'probe-native', 'QEMU')
    x86 = os.path.join(tmp, 'probe-x86', 'QEMU')
    for d in (native, x86):
        os.makedirs(d)
        with open(os.path.join(d, 'qemu-system-aarch64.exe'), 'w',
                  encoding='ascii') as f:
            f.write('probe stub: never executed\n')
    native_path = os.path.join(native, 'qemu-system-aarch64.exe')
    x86_path = os.path.join(x86, 'qemu-system-aarch64.exe')
    install_dir = os.path.join(tmp, 'probe-install')
    env = dict(os.environ)
    env.pop('QEMU_SYSTEM_AARCH64', None)
    # A QEMU already on PATH would win before the fallbacks; give the probe
    # a controlled PATH that still contains where.exe (System32).
    env['PATH'] = os.path.join(os.environ.get('WINDIR', 'C:\\Windows'),
                               'System32')
    selected = []
    details = []
    for n, order in enumerate(((native, x86), (x86, native))):
        log = os.path.join(tmp, 'probe-log-' + str(n) + '.txt')
        env['SWEET_QEMU_PROBE_DIRS'] = ';'.join(order)
        env['SWEET_QEMU_PROBE_LOG'] = log
        r = subprocess.run([setup, '/VERYSILENT', '/DIR=' + install_dir],
                           capture_output=True, text=True,
                           encoding='utf-8', errors='replace',
                           timeout=180, env=env)
        value = ''
        if os.path.isfile(log):
            with open(log, encoding='utf-8', errors='replace') as f:
                value = f.read().strip()
        selected.append(value)
        details.append(f'rc={r.returncode} selected={value}')
    installed = os.path.exists(install_dir)
    if installed:
        details.append('install directory was created')
    ok = (selected[0] == native_path and selected[1] == x86_path
          and not installed)
    return ok, '; '.join(details)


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
    # "Program Files" may appear only as a QEMU detection path in
    # [Code] — never as an install target. Pascal comments ({ ... })
    # can mention it in prose, so strip them first; what is left
    # must all be detection paths naming the QEMU binary, including
    # the hard-coded C:\Program Files\QEMU fallback (issue #28).
    # The install sections must not mention it at all.
    code_nocomments = strip_pascal_comments(iss)
    pf = [line for line in code_nocomments.splitlines()
          if 'Program Files' in line]
    check('no install path under Program Files',
          len(pf) >= 1
          and all('qemu-system-aarch64.exe' in line for line in pf)
          and 'C:\\Program Files\\QEMU\\qemu-system-aarch64.exe' in code_nocomments
          and 'Program Files' not in setup + files + dirs,
          f'{len(pf)} detection line(s)')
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
    smoke = open(SMOKE, encoding='utf-8').read() if os.path.isfile(SMOKE) else ''
    installer = 'qemu-w64-setup-20260811.exe'
    archive_url = f'https://qemu.weilnetz.de/w64/2026/{installer}'
    check('pinned QEMU installer uses the same archive URL as Windows smoke',
          f'#define QemuInstaller "{installer}"' in iss
          and f'#define QemuDownloadUrl "{archive_url}"' in iss
          and f'QEMU_INSTALLER_URL: {archive_url}' in smoke
          and 'Invoke-WebRequest -Uri $env:QEMU_INSTALLER_URL ' in smoke)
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
          'Candidate := FirstLineOfFile(WhereOut);' in code
          and 'Result := Candidate;' in code)
    check('startup warning names a wrong-version QEMU (issue #25)',
          'not the pinned version' in code
          and "else if not QemuVersionIsPinned(QemuPath) then" in code)
    # Issue #28: ResolveQemuPath checked the default directory
    # before PATH and never looked in the launcher's fallback
    # directories, so a pinned QEMU under D:\QEMU read as missing
    # and Setup offered a redundant download. The installer must
    # probe exactly the directories find_qemu probes, in the
    # launcher's order: env var, PATH, then {commonpf64}\QEMU,
    # {commonpf64}\qemu, C:\Program Files\QEMU, D:\QEMU, D:\qemu.
    # Pin the order by
    # extracting both lists and comparing them, and pin the
    # fallback-only case with a simulated Windows fixture — the
    # repro from the issue, where the binary exists only under
    # D:\QEMU and PATH is empty.
    resolve_body = resolve_qemu_path_body(code)
    iss_dirs = iss_fallback_dirs(resolve_body)
    qemu_sweet = open(os.path.join(HERE, 'qemu-sweet.py'),
                      encoding='utf-8').read() \
        if os.path.isfile(os.path.join(HERE, 'qemu-sweet.py')) else ''
    launch_dirs = launcher_fallback_dirs(qemu_sweet)
    check('installer probes the launcher fallback directories, in order (issue #28)',
          bool(iss_dirs) and iss_dirs == launch_dirs,
          f'iss={iss_dirs} launcher={launch_dirs}')
    where_at = resolve_body.find('where qemu-system-aarch64.exe')
    first_fallback_at = min(
        (resolve_body.find(d) for d in
         ("{commonpf64}\\QEMU", "{commonpf64}\\qemu",
          "C:\\Program Files\\QEMU",
          "D:\\QEMU", "D:\\qemu") if resolve_body.find(d) >= 0),
        default=-1)
    check('PATH is consulted before the fallback directories (issue #28)',
          resolve_body.find("GetEnv('QEMU_SYSTEM_AARCH64')") >= 0
          and 0 <= where_at < first_fallback_at,
          'where probe missing or after a fallback dir'
          if not (0 <= where_at < first_fallback_at) else '')
    # The probe order comes from the script itself (issue #38) —
    # every fixture below resolves through it.
    order = resolve_qemu_probe_order(resolve_body)
    fixture_files = {'d:\\qemu\\qemu-system-aarch64.exe'}
    sim = lambda files, env='', path=(): resolve_qemu_sim(
        iss_dirs, files, env, path, order)
    fixture_ok = (
        bool(iss_dirs)
        and sim(fixture_files) == 'd:\\qemu\\qemu-system-aarch64.exe'
        and sim(fixture_files | {'c:\\tools\\qemu-system-aarch64.exe'},
                path=('c:\\tools\\qemu-system-aarch64.exe',))
        == 'c:\\tools\\qemu-system-aarch64.exe'
        and sim(fixture_files | {'e:\\custom\\qemu-system-aarch64.exe'},
                env='e:\\custom\\qemu-system-aarch64.exe')
        == 'e:\\custom\\qemu-system-aarch64.exe'
        and sim(set()) == '')
    check('fallback-only fixture resolves under D:\\QEMU (issue #28)',
          fixture_ok,
          'env / PATH / fallback precedence wrong' if not fixture_ok else '')
    # Issue #37: Setup runs in 32-bit install mode by default, so
    # {pf} is the x86 Program Files path, not the native one — the
    # installer probed {pf}\QEMU first and selected an old x86
    # QEMU while the launcher (native process, ProgramFiles env
    # var) picked the native 11.1.0. The native probes must use
    # {commonpf64}. Pin it with the issue's fixture: both binaries
    # present, native 11.1.0 and x86 10.2.1, env var and PATH empty
    # — the sim must resolve to the native path, and no {pf} probe
    # may remain in ResolveQemuPath, so a revert fails here even
    # if the fixture is later widened.
    both_files = {'c:\\program files\\qemu\\qemu-system-aarch64.exe',
                  'c:\\program files (x86)\\qemu\\qemu-system-aarch64.exe'}
    native_ok = (bool(iss_dirs)
                 and sim(both_files) ==
                 'c:\\program files\\qemu\\qemu-system-aarch64.exe'
                 and '{pf}' not in resolve_body.replace('{commonpf64}', ''))
    check('native x64 QEMU wins over the x86 copy (issue #37)',
          native_ok,
          f'iss={iss_dirs} sim={sim(both_files)}'
          if not native_ok else '')
    # Issue #37, runtime proof: the static fixture above pins the default
    # list, but cannot execute it without an old x86 QEMU under a system
    # directory. The installer's test hook supplies the directory list at
    # run time, so a compiled installer can exercise the real probe loop
    # against scratch trees. Pin both halves of the gating: dropping the
    # `not` on the built-in block must turn the hook into the default path
    # and fail here, and the probe log must stop InitializeSetup before it
    # copies anything, so the fixture cannot leave files or shortcuts.
    hook_ok = probe_hook_ok(code)
    hook_control = probe_hook_ok(code.replace(
        "if (not UseOverride) and (Result = '') then",
        "if (UseOverride) and (Result = '') then"))
    check('probe override replaces the fallbacks only when set (issue #37)',
          hook_ok and not hook_control,
          'hook missing' if not hook_ok else
          ('control not caught' if hook_control else ''))
    init_body = initialize_setup_body(code)
    probe_at = init_body.find("if GetEnv('SWEET_QEMU_PROBE_LOG') <> '' then")
    disk_at = init_body.find('DataDrive := ExtractFileDrive')
    probe_only = (probe_at >= 0 and disk_at > probe_at
                  and init_body.count("GetEnv('SWEET_QEMU_PROBE_LOG')") == 1
                  and 'QemuPath := ResolveQemuPath();' in init_body
                  and 'Result := False;' in init_body)
    check('probe log stops InitializeSetup before installing (issue #37)',
          probe_only,
          f'probe_at={probe_at} disk_at={disk_at}' if not probe_only else '')
    # Issue #38: the #28 precedence checks passed when the installer
    # gave PATH priority over an explicit QEMU_SYSTEM_AARCH64,
    # because resolve_qemu_sim hard-coded env-first — the simulator
    # defined the order instead of reading it from the script. The
    # order now comes from ResolveQemuPath itself (check 44), the
    # fixture covers env and PATH both naming a different valid
    # binary (check 45), and a control mutation — the env block
    # moved below the where block, exactly the repro in the issue —
    # must flip both the order and the fixture (check 46), so a
    # future reorder cannot stay green.
    check('env var is probed before PATH in ResolveQemuPath (issue #38)',
          order == ['env', 'path', 'fallback'], f'order={order}')
    both_candidates = {'e:\\custom\\qemu-system-aarch64.exe',
                       'c:\\tools\\qemu-system-aarch64.exe',
                       'd:\\qemu\\qemu-system-aarch64.exe'}
    # Issue #47: the diagnostic used to re-run the sim inline inside
    # an f-string, with backslash path literals in the replacement
    # field — Python 3.11 rejects that while parsing the module, so
    # the whole suite died on the Windows sweep before a check ran.
    # The result is computed once here and shared by the assertion
    # and the diagnostic, so no f-string ever carries a backslash.
    sim_result = sim(both_candidates,
                     env='e:\\custom\\qemu-system-aarch64.exe',
                     path=('c:\\tools\\qemu-system-aarch64.exe',))
    env_wins = (bool(iss_dirs)
                and sim_result == 'e:\\custom\\qemu-system-aarch64.exe')
    check('env var wins over PATH when both name a binary (issue #38)',
          env_wins,
          f'sim={sim_result}'
          if not env_wins else '')
    mutated_body = move_env_probe_after_path(resolve_body)
    mutated_order = resolve_qemu_probe_order(mutated_body)
    mutated_dirs = iss_fallback_dirs(mutated_body)
    control_ok = (
        mutated_body != resolve_body
        and mutated_order == ['path', 'env', 'fallback']
        and resolve_qemu_sim(
            mutated_dirs, both_candidates,
            'e:\\custom\\qemu-system-aarch64.exe',
            ('c:\\tools\\qemu-system-aarch64.exe',),
            mutated_order)
        == 'c:\\tools\\qemu-system-aarch64.exe')
    check('moving the env probe below PATH turns the check red (issue #38)',
          control_ok, f'order={mutated_order}')
    # Issue #47: the suite itself died on the Windows sweep's Python
    # 3.11 — the #38 diagnostic re-ran the sim inside an f-string
    # with backslash path literals in the replacement field, which
    # 3.11 rejects at parse time, so no check ran at all. Scan this
    # file's own source for that shape, and prove the detector with
    # a control mutation carrying the exact old shape.
    own_src = open(__file__, encoding='utf-8').read()
    fstring_bad = fstring_backslash_violations(own_src)
    control_bad = fstring_backslash_violations(
        "f'{x(\"a\\\\b\")}'\n")
    check('no f-string carries a backslash in a {...} field (issue #47)',
          (fstring_bad == [] or fstring_bad is None)
          and (control_bad is None or len(control_bad) == 1),
          f'violations at {fstring_bad}' if fstring_bad else
          ('control not flagged' if control_bad is not None
           and len(control_bad) != 1 else ''))
    # Issue #56: the detector above stopped scanning a replacement
    # field at the first }, so a dict literal inside the field ended
    # the scan and a backslash after it was missed — the exact line
    # 3.11 rejects at parse time passed the guard. Pin the issue's
    # line, a backslash inside the dict literal itself, and a clean
    # dict literal that must stay unflagged.
    nested_bad = fstring_backslash_violations(
        "f\"{ {'k': 1}['k'] + len('a\\\\b') }\"\n")
    inside_bad = fstring_backslash_violations(
        "f\"{ {'k': 'a\\\\b'} }\"\n")
    clean_dict = fstring_backslash_violations(
        "f\"{ {'k': 1}['k'] }\"\n")
    check('backslash after a nested dict literal is flagged (issue #56)',
          (nested_bad is None or len(nested_bad) == 1)
          and (inside_bad is None or len(inside_bad) == 1)
          and (clean_dict is None or clean_dict == []),
          f'nested={nested_bad} inside={inside_bad} clean={clean_dict}')
    # Issue #34: FirstLineOfFile passed a String variable to
    # LoadStringFromFile, whose output parameter Inno Setup declares
    # as `var S: AnsiString` — a var parameter must match its
    # declared type, so the script did not compile and the QEMU
    # probes that call FirstLineOfFile could not build. Pin the
    # declared type of the variable the call passes, and that the
    # function still hands its callers a String first line: the
    # AnsiString is decoded into a String and the line splitting
    # still runs on that String.
    first_body = re.search(
        r'(?ms)^function FirstLineOfFile\(const Path: String\): String;\n'
        r'var\n(.*?)\nbegin\n(.*?)\nend;', code)
    first_ok = False
    first_detail = 'FirstLineOfFile not found in the expected shape'
    if first_body:
        var_block, first_code = first_body.group(1), first_body.group(2)
        call = re.search(r'LoadStringFromFile\(Path, (\w+)\)', first_code)
        if call:
            name = call.group(1)
            decl = re.search(r'(?m)^\s*' + re.escape(name) + r': (\w+);',
                             var_block)
            first_ok = (decl is not None and decl.group(1) == 'AnsiString'
                        and re.search(r'(?m)^\s*Content: String;',
                                      var_block) is not None
                        and re.search(r'(?m)^\s*Content := ' + re.escape(name) + r';',
                                      first_code) is not None
                        and 'Pos(#13#10, Content)' in first_code)
            first_detail = (f'{name}: {decl.group(1)}' if decl else
                            f'{name} not declared')
        else:
            first_detail = 'no LoadStringFromFile(Path, ...) call'
    check('FirstLineOfFile reads into AnsiString, decodes to String (issue #34)',
          first_ok, first_detail)
    # Issue #39: the Inno Setup Pascal Script lexer ends a { ... }
    # comment at the FIRST }, so a {pf} or {#QemuSha512} inside a
    # comment's prose ends the comment early and exposes the rest of
    # the prose as code — the installer does not compile. The
    # suite's stripper used to honour nesting, so it stayed green
    # while ISCC would fail. The stripper now follows the lexer,
    # and this check pins both halves: no comment in [Code] nests
    # a brace, and a control mutation that puts one back is caught
    # (the detector flags it, and the stripped view still holds the
    # leaked prose — exactly what the compiler would choke on).
    nested = nested_brace_comments(code)
    control_src = ("  { prose with {#QemuSha512} inside }\n"
                   "  Result := True;\n")
    control_nested = nested_brace_comments(control_src)
    control_leaked = 'inside }' in strip_pascal_comments(control_src)
    check('no { ... } comment nests a brace (issue #39)',
          not nested and len(control_nested) == 1 and control_leaked,
          f'nested at {nested}' if nested else
          ('control not flagged' if not control_nested else
           'control prose not leaked' if not control_leaked else ''))

    # Issues #20/#21/#22/#34/#39 all reduce to "the real script must
    # compile": a Pascal var-parameter type error, an x64os the
    # compiler does not know, or {pf} leaked out of a comment are
    # invisible to a text match. When Inno Setup is on the host,
    # compile the exact script and run the probe fixture against that
    # artefact; when it is not, say so instead of implying the contract
    # was proven. The probe hook stops Setup in InitializeSetup, so the
    # run creates no install directory, uninstaller or Start-menu entry.
    iscc = find_iscc()
    if iscc is None:
        print('SKIP - installer compiles, issues #20/#21/#22/#34/#39: '
              'Inno Setup (ISCC) is not installed on this host')
        print('SKIP - empty ForkCommit fails the compile, issue #20: '
              'Inno Setup (ISCC) is not installed on this host')
        print('SKIP - native x64 QEMU wins in a compiled installer, '
              'issue #37: Inno Setup (ISCC) is not installed on this host')
    else:
        with tempfile.TemporaryDirectory(prefix='sweet-iss-') as tmp:
            script, err = stage_installer(tmp)
            if err:
                check('installer compiles, issues #20/#21/#22/#34/#39',
                      False, err)
                check('empty ForkCommit fails the compile, issue #20',
                      False, err)
                check('native x64 QEMU wins in a compiled installer, '
                      'issue #37', False, err)
            else:
                rc, out = run_iscc(iscc, script, '1.2.3', '0' * 40)
                setup = os.path.join(tmp, 'release',
                                     'SweetRunner-1.2.3-setup.exe')
                ok = rc == 0 and os.path.isfile(setup)
                tail = out.strip().splitlines()[-1] if out.strip() else ''
                check('installer compiles, issues #20/#21/#22/#34/#39', ok,
                      f'rc={rc}, artefact={os.path.isfile(setup)}'
                      + ('' if ok else f' :: {tail}'))
                rc, out = run_iscc(iscc, script, '1.2.3')
                refused = rc != 0 and 'ForkCommit is empty' in out
                check('empty ForkCommit fails the compile, issue #20',
                      refused, f'rc={rc}')
                if not ok:
                    check('native x64 QEMU wins in a compiled installer, '
                          'issue #37', False, 'no compiled installer to run')
                else:
                    probe_ok, detail = run_qemu_probe_fixture(setup, tmp)
                    check('native x64 QEMU wins in a compiled installer, '
                          'issue #37', probe_ok, detail)

    passed = sum(1 for _, ok in results if ok)
    print(f'{len(results)} checks, {passed} passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
