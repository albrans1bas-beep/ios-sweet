#!/usr/bin/env python3
"""Tests for tools/sweet-package-licenses.py (the LICENSES staging tool).

The installer (packaging/sweet-runner.iss) does not ship without the six
LICENSES/ files, and it cannot fetch them at install time, so the
release build stages them first. This suite pins the staging tool
against fixture sources in a temp dir, so it needs no guest, no QEMU
and no network, and it runs on Windows too:

Checks:
 1. tools/sweet-package-licenses.py exists;
 2. it compiles;
 3. --help exits 0 and names --fork-commit;
 4. no --fork-commit exits 1 and names the rule (a binary whose source
    commit cannot be named is not shippable);
 5. an empty --fork-commit exits 1 too;
 6. a missing source directory exits 2 naming it;
 7. a missing GPLv2 source exits 2 naming GPLv2.txt;
 8. a missing BSD-0 source exits 2 naming BSD-0.txt;
 9. a missing BSD-3 source exits 2 naming BSD-3.txt;
10. the happy path (fixture sources, --fork-commit given) exits 0;
11. it writes exactly the six files the installer lists;
12. GPLv2.txt is byte-identical to the fixture GPLv2 source;
13. GPLv2-apfs-fuse.txt is byte-identical to GPLv2.txt (same text,
    separate file, on purpose — docs/LICENSING.md §3);
14. BSD-0-dynarmic.txt is byte-identical to the fixture BSD-0 source;
15. BSD-3-lzfse.txt is byte-identical to the fixture BSD-3 source;
16. NOTICE.txt names the version passed in;
17. NOTICE.txt names the fork commit passed in;
18. NOTICE.txt names the fork repo;
19. NOTICE.txt names every shipped component (dynarmic, lzfse,
    apfs-fuse, qemu-vphone);
20. GPLv2-OFFER.txt names the fork commit passed in;
21. GPLv2-OFFER.txt names the fork repo;
22. GPLv2-OFFER.txt states the three-year offer;
23. stdout lists all six files, each with the sha256 of the file it
    wrote;
24. a non-empty output directory without --force exits 1 and leaves
    the existing file untouched;
25. --force overwrites the existing file;
26. the six staged names are exactly the six LICENSES/ files the
    installer lists in its [Files] section;
27. the real committed sources are the canonical texts (GPLv2 carries
    "Version 2, June 1991" and "END OF TERMS AND CONDITIONS", BSD-0
    carries the 0-clause grant, BSD-3 carries the no-endorsement
    clause);
28. host-tools.yml runs this suite.
29. a whitespace-only --fork-commit exits 1 and stages nothing
    (issue #32: "   " used to pass and stage an offer naming no
    commit);
30. a --fork-commit with surrounding whitespace stages with the
    stripped value, so the offer names the commit exactly.
31. a Unicode destination under a cp1252 stdout exits 0 and stages
    all six (issue #33: the final summary used to raise
    UnicodeEncodeError after writing everything);
32. that cp1252 summary still names the destination, escaped, so
    the path is visible instead of dropped.
33. a cp1252-representable non-ASCII character in the destination
    (café) renders as the real character in the summary, the complete
    path intact (issue #48: decoding the child's cp1252 output as
    UTF-8 turned é into U+FFFD, and printing that to a cp1252 stdout
    raised UnicodeEncodeError after staging all six).
34. the suite itself under a redirected ASCII stdout finishes all
    33 of its own checks (issue #57: the result printer used to raise
    UnicodeEncodeError on the café label and die at 29/33).

Run: python tools/test_sweet_package_licenses.py
Exit status is 0 when every check passes. Fixture sources and temp
dirs only, so it runs on Windows too.
"""
import hashlib
import os
import py_compile
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOOL = os.path.join(ROOT, "tools", "sweet-package-licenses.py")
ISS = os.path.join(ROOT, "packaging", "sweet-runner.iss")
SRC = os.path.join(ROOT, "packaging", "licenses-src")
HOST_TOOLS = os.path.join(ROOT, ".github", "workflows", "host-tools.yml")

LICENSE_FILES = [
    "GPLv2.txt", "BSD-0-dynarmic.txt", "BSD-3-lzfse.txt",
    "GPLv2-apfs-fuse.txt", "NOTICE.txt", "GPLv2-OFFER.txt",
]

# Tiny fixture sources, distinct per file so a copy mix-up shows.
FIXTURES = {
    "GPLv2.txt": b"GPLv2 fixture text\n",
    "BSD-0.txt": b"BSD-0 fixture text\n",
    "BSD-3.txt": b"BSD-3 fixture text\n",
}

FORK_COMMIT = "deadbeef0123456789abcdef0123456789abcdef"
VERSION = "0.2.1"

results = []


def _renderable(line):
    """Escape what the parent stream cannot represent (issue #57).

    The checks themselves compare exact Unicode — issue #48's café
    path assertion stays byte-for-byte — but printing a result line
    with a literal é to a redirected ASCII stdout raised
    UnicodeEncodeError and killed the suite before it finished.
    backslashreplace keeps the path visible (as \\xe9) instead of
    dropping it, and leaves representable characters untouched.
    """
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    return line.encode(enc, "backslashreplace").decode(enc)


def check(name, ok, detail=""):
    results.append((name, ok))
    print(_renderable(f"{'PASS' if ok else 'FAIL'} - {name}" + (f"  [{detail}]" if detail else "")))


def run_tool(*argv):
    return subprocess.run(
        [sys.executable, TOOL, *argv],
        encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=60)


def run_tool_cp1252(*argv):
    # A Windows console / redirected cp1252 stdout: the child encodes
    # its stdout as cp1252, so the parent decodes the pipe as cp1252
    # too. Decoding it as UTF-8 (what this did before issue #48)
    # turned a cp1252-representable byte like 0xE9 (é) into U+FFFD,
    # and printing that summary to a cp1252 stdout raised
    # UnicodeEncodeError after the child had staged all six files.
    # The escaped path is ASCII, so it survives either way; the
    # cp1252-representable characters only survive with this decode.
    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    return subprocess.run(
        [sys.executable, TOOL, *argv],
        encoding='cp1252', errors='replace', capture_output=True, text=True,  # cp1252-probe: this suite pins the Windows console decode, so cp1252 is the thing under test
        timeout=60, env=env)


def fixture_src(tmp):
    src = os.path.join(tmp, "src")
    os.makedirs(src)
    for name, data in FIXTURES.items():
        with open(os.path.join(src, name), "wb") as f:
            f.write(data)
    return src


def main():
    check("tool exists", os.path.isfile(TOOL))
    try:
        py_compile.compile(TOOL, doraise=True)
        compiles = True
    except py_compile.PyCompileError as e:
        compiles = False
        print(_renderable(f"    {e}"))
    check("tool compiles", compiles)

    r = run_tool("--help")
    check("--help exits 0 and names --fork-commit",
          r.returncode == 0 and "--fork-commit" in r.stdout,
          f"rc={r.returncode}")

    with tempfile.TemporaryDirectory() as tmp:
        src = fixture_src(tmp)
        out = os.path.join(tmp, "out")

        r = run_tool("--src", src, "--out", out)
        check("no --fork-commit exits 1 naming the rule",
              r.returncode == 1 and "cannot be named" in r.stderr
              and "not shippable" in r.stderr, f"rc={r.returncode}")

        r = run_tool("--fork-commit", "", "--src", src, "--out", out)
        check("empty --fork-commit exits 1", r.returncode == 1,
              f"rc={r.returncode}")

        blank_out = os.path.join(tmp, "out-blank")
        r = run_tool("--fork-commit", "   ", "--src", src,
                     "--out", blank_out)
        staged_blank = (sorted(os.listdir(blank_out))
                        if os.path.isdir(blank_out) else [])
        check("whitespace-only --fork-commit exits 1, stages nothing",
              r.returncode == 1 and staged_blank == [],
              f"rc={r.returncode} staged={staged_blank}")

        padded_out = os.path.join(tmp, "out-padded")
        r = run_tool("--fork-commit", f"  {FORK_COMMIT}  ",
                     "--version", VERSION, "--src", src, "--out", padded_out)
        padded_offer = ""
        if os.path.isfile(os.path.join(padded_out, "GPLv2-OFFER.txt")):
            with open(os.path.join(padded_out, "GPLv2-OFFER.txt"),
                      encoding="utf-8") as f:
                padded_offer = f.read()
        check("padded --fork-commit stages the stripped value",
              r.returncode == 0
              and f"commit {FORK_COMMIT}\n" in padded_offer
              and "  " + FORK_COMMIT not in padded_offer,
              f"rc={r.returncode}")

        r = run_tool("--fork-commit", FORK_COMMIT, "--src",
                     os.path.join(tmp, "no-such-src"), "--out", out)
        check("missing source directory exits 2 naming it",
              r.returncode == 2 and "missing licence source" in r.stderr,
              f"rc={r.returncode}")

        for missing, label in (("GPLv2.txt", "GPLv2"),
                               ("BSD-0.txt", "BSD-0"),
                               ("BSD-3.txt", "BSD-3")):
            broken = os.path.join(tmp, f"src-no-{label}")
            os.makedirs(broken)
            for name, data in FIXTURES.items():
                if name != missing:
                    with open(os.path.join(broken, name), "wb") as f:
                        f.write(data)
            r = run_tool("--fork-commit", FORK_COMMIT, "--src", broken,
                         "--out", os.path.join(tmp, f"out-no-{label}"))
            check(f"missing {label} source exits 2 naming {missing}",
                  r.returncode == 2 and missing in r.stderr,
                  f"rc={r.returncode}")

        r = run_tool("--fork-commit", FORK_COMMIT, "--version", VERSION,
                     "--src", src, "--out", out)
        check("happy path exits 0", r.returncode == 0, f"rc={r.returncode} "
              f"stderr={r.stderr.strip()[:120]}")
        staged = sorted(os.listdir(out)) if os.path.isdir(out) else []
        check("happy path writes exactly the six files",
              staged == sorted(LICENSE_FILES), f"got {staged}")

        def read(name):
            with open(os.path.join(out, name), "rb") as f:
                return f.read()

        check("GPLv2.txt byte-identical to the fixture source",
              read("GPLv2.txt") == FIXTURES["GPLv2.txt"])
        check("GPLv2-apfs-fuse.txt byte-identical to GPLv2.txt",
              read("GPLv2-apfs-fuse.txt") == read("GPLv2.txt"))
        check("BSD-0-dynarmic.txt byte-identical to the fixture source",
              read("BSD-0-dynarmic.txt") == FIXTURES["BSD-0.txt"])
        check("BSD-3-lzfse.txt byte-identical to the fixture source",
              read("BSD-3-lzfse.txt") == FIXTURES["BSD-3.txt"])

        notice = read("NOTICE.txt").decode()
        check("NOTICE.txt names the version", VERSION in notice)
        check("NOTICE.txt names the fork commit", FORK_COMMIT in notice)
        check("NOTICE.txt names the fork repo",
              "github.com/albrans1bas-beep/ios-sweet-qemu" in notice)
        check("NOTICE.txt names every shipped component",
              all(word in notice for word in
                  ("dynarmic", "lzfse", "apfs-fuse", "qemu-vphone")),
              "dynarmic/lzfse/apfs-fuse/qemu-vphone")

        offer = read("GPLv2-OFFER.txt").decode()
        check("GPLv2-OFFER.txt names the fork commit",
              FORK_COMMIT in offer)
        check("GPLv2-OFFER.txt names the fork repo",
              "github.com/albrans1bas-beep/ios-sweet-qemu" in offer)
        check("GPLv2-OFFER.txt states the three-year offer",
              "three years" in offer)

        lines = {}
        for line in r.stdout.splitlines():
            m = re.match(r"staged (\S+) sha256:([0-9a-f]{64})$", line)
            if m:
                lines[m.group(1)] = m.group(2)
        hashes_ok = (sorted(lines) == sorted(LICENSE_FILES)
                     and all(hashlib.sha256(read(n)).hexdigest() == h
                             for n, h in lines.items()))
        check("stdout lists all six files with their sha256",
              hashes_ok, f"listed {sorted(lines)}")

        # A non-empty out dir refuses without --force and keeps the file.
        keep = os.path.join(out, "GPLv2.txt")
        with open(keep, "wb") as f:
            f.write(b"keep me\n")
        r = run_tool("--fork-commit", FORK_COMMIT, "--src", src,
                     "--out", out)
        with open(keep, "rb") as f:
            kept = f.read()
        check("non-empty out dir without --force exits 1, file untouched",
              r.returncode == 1 and kept == b"keep me\n",
              f"rc={r.returncode}")
        r = run_tool("--fork-commit", FORK_COMMIT, "--version", VERSION,
                     "--src", src, "--out", out, "--force")
        with open(keep, "rb") as f:
            overwritten = f.read()
        check("--force overwrites the existing file",
              r.returncode == 0
              and overwritten == FIXTURES["GPLv2.txt"],
              f"rc={r.returncode}")

        # Issue #33: the exact repro — redirected cp1252 stdout and a
        # Unicode destination. Before the fix this raised
        # UnicodeEncodeError on the summary line after staging all six.
        uni_out = os.path.join(tmp, "out-\u6f22\u5b57")
        r = run_tool_cp1252("--fork-commit", FORK_COMMIT, "--version",
                            VERSION, "--src", src, "--out", uni_out)
        uni_staged = (sorted(os.listdir(uni_out))
                      if os.path.isdir(uni_out) else [])
        check("cp1252 stdout + Unicode destination exits 0, stages six",
              r.returncode == 0 and uni_staged == sorted(LICENSE_FILES),
              f"rc={r.returncode} stderr={r.stderr.strip()[:120]}")
        summary = [line for line in r.stdout.splitlines()
                   if line.startswith("6 files in ")]
        check("cp1252 summary still names the destination, escaped",
              len(summary) == 1 and "\\u6f22\\u5b57" in summary[0],
              summary[0] if summary else "no summary line")

        # Issue #48: the exact repro — a cp1252-representable
        # non-ASCII character in the destination. The child prints é
        # as the raw cp1252 byte 0xE9 (printable_path only escapes
        # what cp1252 cannot represent), so the parent must decode
        # the pipe as cp1252; decoding as UTF-8 turned é into U+FFFD
        # and printing that summary to a cp1252 stdout raised
        # UnicodeEncodeError after staging all six.
        cafe_out = os.path.join(tmp, "caf\u00e9", "out")
        r = run_tool_cp1252("--fork-commit", FORK_COMMIT, "--version",
                            VERSION, "--src", src, "--out", cafe_out)
        cafe_staged = (sorted(os.listdir(cafe_out))
                       if os.path.isdir(cafe_out) else [])
        cafe_summary = [line for line in r.stdout.splitlines()
                        if line.startswith("6 files in ")]
        check("cp1252 stdout + café destination renders the full path",
              r.returncode == 0
              and cafe_staged == sorted(LICENSE_FILES)
              and len(cafe_summary) == 1
              and cafe_summary[0] == f"6 files in {cafe_out}",
              cafe_summary[0] if cafe_summary else "no summary line")

    with open(ISS, encoding="utf-8") as f:
        iss = f.read()
    m = re.search(r"(?m)^\[Files\]\s*$", iss)
    files_section = iss[m.end():] if m else ""
    nxt = re.search(r"(?m)^\[", files_section)
    files_section = files_section[:nxt.start()] if nxt else files_section
    in_iss = sorted(re.findall(r"LICENSES\\(\S+\.txt)", files_section))
    check("staged names are exactly the six the installer lists",
          in_iss == sorted(LICENSE_FILES), f"installer lists {in_iss}")

    def src_text(name):
        with open(os.path.join(SRC, name), encoding="utf-8") as f:
            return f.read()

    canonical = ("Version 2, June 1991" in src_text("GPLv2.txt")
                 and "END OF TERMS AND CONDITIONS" in src_text("GPLv2.txt")
                 and "Permission to use, copy, modify, and/or distribute"
                 in src_text("BSD-0.txt")
                 and "Neither the name of the copyright holder"
                 in src_text("BSD-3.txt"))
    check("committed sources are the canonical texts", canonical)

    with open(HOST_TOOLS, encoding="utf-8") as f:
        host_tools = f.read()
    check("host-tools.yml runs this suite",
          "tools/test_sweet_package_licenses.py" in host_tools)

    # Issue #57: the exact repro — the suite itself under a redirected
    # ASCII stdout. Before the fix the result printer raised
    # UnicodeEncodeError on the café label and the suite died at 29/33
    # instead of finishing. The child runs with the guard set so it
    # does not spawn a grandchild; the parent only asserts the child
    # finished all 33 of its own checks.
    if os.environ.get("SWEET_LICENSE_SUITE_ASCII_SELFTEST") != "1":
        env = dict(os.environ, PYTHONIOENCODING="ascii",
                   SWEET_LICENSE_SUITE_ASCII_SELFTEST="1",
                   TMPDIR=tempfile.gettempdir())
        r = subprocess.run(
            [sys.executable,
             os.path.join(HERE, "test_sweet_package_licenses.py")],
            encoding="utf-8", errors="replace",
            capture_output=True, text=True, timeout=120, env=env)
        tail = (r.stdout.strip().splitlines()[-1]
                if r.stdout.strip() else r.stderr.strip()[:120])
        check("ASCII stdout renders every result, suite finishes 33/33",
              r.returncode == 0 and "33/33 checks passed" in r.stdout,
              f"rc={r.returncode} tail={tail}")

    failed = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print(_renderable("FAILED: " + ", ".join(failed)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
