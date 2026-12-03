#!/usr/bin/env python3
"""Suite-hygiene checks for tools/ (issues #15, #17, #23, #24, #26, #29,
#66, #67, #78, #81).

The rule: every subprocess call in tools/ that produces text passes
encoding='utf-8', errors='replace'. Without it, text=True decodes the
child's output with the machine ANSI code page (cp1252 on the product
OS), which mojibakes non-ASCII output and raises UnicodeDecodeError
on bytes cp1252 does not define. The same code is correct on Linux
and in ubuntu CI, which is why it only bites Windows.

This suite pins the rule statically, the same shape as the metric
gate: the failure mode is "unknown decodes as fine", so the rule has
to be checkable without running anything. Both halves are checked:
encoding= and errors=. A call with the right encoding but no
errors='replace' still aborts on an invalid byte (issue #41), so
the guard must flag it, not just the missing-encoding case.

One file is exempt by design: tools/test-guest-m0.py is the user's
file under the work split on issue #1, and it still has one bare
text=True call (line 50). The exemption is pinned by a check below,
so a second exempt file cannot hide behind it.

Run: python tools/test_sweet_suite_hygiene.py
Exit status is 0 when every check passes.
"""
import ast
import io
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import tokenize

HERE = os.path.dirname(os.path.abspath(__file__))
CALLS = ("run", "check_output", "check_call", "Popen", "call")
EXEMPT = {"test-guest-m0.py"}  # the user's file; see the docstring

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'} - {name}" + (f"  [{detail}]" if detail else ""))


def text_calls_without_encoding(path):
    """Line numbers of text-producing subprocess calls with no encoding=."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        if name not in CALLS:
            continue
        kw = {k.arg for k in node.keywords if k.arg}
        if ("text" in kw or "universal_newlines" in kw) and "encoding" not in kw:
            bad.append(node.lineno)
    return bad


PROBE_MARKER = "# cp1252-probe:"


def lstat_sig(path):
    """Stat signature of a path without opening it (issue #81).

    Opening the legacy probe path is what broke the suite on special
    files: read_bytes() on a FIFO blocks until a writer appears, and
    on a directory it raises IsADirectoryError. lstat never opens the
    entry, so it is safe for a FIFO, a directory, a symlink, a regular
    file, or a missing entry alike. Mode, inode, size and mtime are
    enough to tell whether the suite created, removed, replaced or
    changed whatever was there.
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    return (st.st_mode, st.st_ino, st.st_size, st.st_mtime_ns)


def declaration_comments(src):
    """Real comment text by line number, from tokenize COMMENT tokens.

    A "#" inside a string literal is a STRING token, not a COMMENT, so
    this is what separates a declaration comment from marker text that
    merely sits in an argument (issue #67). Fail-closed: if the source
    does not tokenize, no line counts as declared.
    """
    comments = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                comments.setdefault(tok.start[0], []).append(tok.string)
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return {}
    return comments


def non_utf8_encodings(path):
    """Text-producing calls whose encoding= is not utf-8 and not a declared probe.

    A test that proves the tool's Windows behaviour has to *decode cp1252 on
    purpose* - test_sweet_package_licenses.py says so in its own comment
    ("cp1252-representable characters only survive with this decode"). Banning
    the string outright would fail the one test that pins the bug, so a
    non-utf-8 encoding is allowed only when both hold (issue #67):
    the codec is the literal string "cp1252", and the call's own lines
    carry a real declaration comment `# cp1252-probe: <why>`. A marker
    inside a string argument is not a comment, and a declaration does
    not rescue a different codec such as latin-1. An empty reason is
    not a declaration: "cp1252 for reasons" must not read the same as
    an unexplained one.
    """
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    comments = declaration_comments(src)
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        if name not in CALLS:
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        if not (("text" in kw or "universal_newlines" in kw) and "encoding" in kw):
            continue
        value = kw["encoding"]
        if isinstance(value, ast.Constant) and value.value == "utf-8":
            continue
        # The probe exception is for the literal cp1252 codec only.
        if not (isinstance(value, ast.Constant) and value.value == "cp1252"):
            bad.append(node.lineno)
            continue
        first, last = node.lineno, getattr(node, "end_lineno", node.lineno)
        declared = any(
            PROBE_MARKER in text and text.split(PROBE_MARKER, 1)[1].strip()
            for ln in range(first, last + 1)
            for text in comments.get(ln, [])
        )
        if not declared:
            bad.append(node.lineno)
    return bad


def text_calls_without_errors(path):
    """Line numbers of text-producing calls whose errors= is not 'replace'.

    A call with encoding='utf-8' but no errors= still raises
    UnicodeDecodeError on an invalid byte, so the handler is part of
    the rule, not optional polish (issue #41).
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        if name not in CALLS:
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        if "text" in kw or "universal_newlines" in kw:
            value = kw.get("errors")
            if not (isinstance(value, ast.Constant) and value.value == "replace"):
                bad.append(node.lineno)
    return bad


def main():
    scanned = sorted(pathlib.Path(HERE).glob("*.py"))

    # 1. No text-producing subprocess call without an explicit encoding.
    offenders = {}
    for p in scanned:
        if p.name in EXEMPT:
            continue
        lines = text_calls_without_encoding(p)
        if lines:
            offenders[p.name] = lines
    check("no text=True without encoding= in tools/ (locale decode)",
          not offenders, f"offenders={offenders}" if offenders else "")

    # 2. Every explicit encoding on a text call is utf-8.
    wrong = {}
    for p in scanned:
        lines = non_utf8_encodings(p)
        if lines:
            wrong[p.name] = lines
    check("every text-call encoding= is utf-8",
          not wrong, f"non-utf-8={wrong}" if wrong else "")

    # 2b. The probe lives in a per-invocation temp dir, never in the
    # repo root: the old probe path overwrote and unlinked any local
    # file named suite-hygiene-probe.py (issue #66). The legacy-path
    # sentinel now lives under disposable fixture roots, never the
    # real checkout root (issue #78): the old code read it as UTF-8,
    # so an unrelated non-UTF-8 file at that path aborted the suite
    # with UnicodeDecodeError, and it created the file there, so a
    # read-only checkout died with PermissionError. The sentinel is
    # compared as bytes, so a non-UTF-8 fixture cannot abort the run.
    # Snapshot the real root first, read-only, by lstat only: the
    # snapshot must never open the path (issue #81) - opening a FIFO
    # there blocks with no writer, and opening a directory raises
    # IsADirectoryError, both before the third check. The suite must
    # leave whatever is (or is not) there exactly as it found it.
    real_root = pathlib.Path(HERE).parent / "suite-hygiene-probe.py"
    real_before = lstat_sig(real_root)
    utf8_root = tempfile.TemporaryDirectory(prefix="suite-hygiene-root-")
    nonutf8_root = tempfile.TemporaryDirectory(prefix="suite-hygiene-root-")
    try:
        utf8_sentinel = pathlib.Path(utf8_root.name) / "suite-hygiene-probe.py"
        utf8_bytes = b"sentinel: the suite must not touch this file\n"
        utf8_sentinel.write_bytes(utf8_bytes)
        nonutf8_sentinel = (pathlib.Path(nonutf8_root.name)
                            / "suite-hygiene-probe.py")
        nonutf8_bytes = bytes([255, 254, 0])
        nonutf8_sentinel.write_bytes(nonutf8_bytes)
        with tempfile.TemporaryDirectory(prefix="suite-hygiene-") as td:
            tmp = pathlib.Path(td) / "suite-hygiene-probe.py"

            def probe(*source_lines):
                tmp.write_text(chr(10).join(source_lines), encoding="utf-8")

            probe("import subprocess",
                  "subprocess.run(['x'], text=True, encoding='cp1252')")
            bare = non_utf8_encodings(tmp)
            probe("import subprocess",
                  "subprocess.run(['x'], text=True, encoding='cp1252')  # cp1252-probe:")
            empty = non_utf8_encodings(tmp)
            probe("import subprocess",
                  "subprocess.run(['x'], text=True, encoding='cp1252')  "
                  "# cp1252-probe: the tool writes cp1252")
            declared = non_utf8_encodings(tmp)
            probe("import subprocess",
                  "subprocess.run(['echo', '# cp1252-probe: sample'], "
                  "text=True, encoding='cp1252', errors='replace')")
            literal = non_utf8_encodings(tmp)
            probe("import subprocess",
                  "subprocess.run(['x'], text=True, encoding='latin-1')  "
                  "# cp1252-probe: the tool writes latin-1")
            latin = non_utf8_encodings(tmp)
            check("an undeclared non-utf-8 encoding still fails",
                  bare == [2] and empty == [2],
                  f"bare={bare} empty-reason={empty}")
            check("a cp1252 probe with a stated reason passes",
                  declared == [], f"declared={declared}")
            check("a marker in a string literal is no declaration, and a "
                  "declaration does not rescue latin-1 (issue #67)",
                  literal == [2] and latin == [2],
                  f"literal={literal} latin-1={latin}")
        utf8_survived = utf8_sentinel.read_bytes() == utf8_bytes
        check("a pre-existing UTF-8 root sentinel survives the probe",
              utf8_survived,
              "sentinel missing or changed" if not utf8_survived else "")
        nonutf8_survived = nonutf8_sentinel.read_bytes() == nonutf8_bytes
        check("a non-UTF-8 root sentinel survives byte-for-byte "
              "(issue #78)",
              nonutf8_survived,
              "sentinel missing or changed" if not nonutf8_survived else "")
    finally:
        utf8_root.cleanup()
        nonutf8_root.cleanup()
    real_after = lstat_sig(real_root)
    real_untouched = real_after == real_before
    check("the suite leaves the real checkout root untouched",
          real_untouched,
          "real-root sentinel created, removed, or changed"
          if not real_untouched else "")

    # 2c. The suite must also finish when the legacy path holds a
    # special file, not just a regular one (issue #81): a FIFO there
    # stalled the old snapshot read and a directory crashed it, both
    # before the third check. Exercise the real suite in a disposable
    # checkout with each fixture at the legacy path, and prove the
    # entry survives. The inner run skips this check (env guard) so
    # it cannot recurse. The FIFO fixture runs only where os.mkfifo
    # exists; the product OS has no FIFOs, and the directory fixture
    # covers the same never-open-the-path rule there.
    if os.environ.get("SWEET_HYGIENE_SKIP_SELFHOST") != "1":
        for kind in ("fifo", "directory"):
            if kind == "fifo" and not hasattr(os, "mkfifo"):
                continue
            with tempfile.TemporaryDirectory(
                    prefix="suite-hygiene-selfhost-") as root:
                checkout = pathlib.Path(root)
                tools_dir = checkout / "tools"
                tools_dir.mkdir()
                for p in sorted(pathlib.Path(HERE).glob("*.py")):
                    shutil.copy2(p, tools_dir / p.name)
                legacy = checkout / "suite-hygiene-probe.py"
                if kind == "fifo":
                    os.mkfifo(legacy)
                else:
                    legacy.mkdir()
                before = lstat_sig(legacy)
                env = dict(os.environ)
                env["SWEET_HYGIENE_SKIP_SELFHOST"] = "1"
                proc = None
                timed_out = False
                try:
                    proc = subprocess.run(
                        [sys.executable, "-u",
                         str(tools_dir / "test_sweet_suite_hygiene.py")],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=60, env=env)
                except subprocess.TimeoutExpired:
                    timed_out = True
                after = lstat_sig(legacy)
                survived = (after is not None and before == after
                            and (stat.S_ISFIFO(after[0]) if kind == "fifo"
                                 else stat.S_ISDIR(after[0])))
                ok_run = proc is not None and proc.returncode == 0
                if timed_out:
                    detail = "inner suite timed out after 60 s"
                elif not ok_run:
                    tail = proc.stdout.strip().splitlines()
                    detail = (f"inner suite exited {proc.returncode}: "
                              f"{tail[-1] if tail else ''}")
                elif not survived:
                    detail = "legacy entry missing or changed"
                else:
                    detail = ""
                check(f"a {kind} at the legacy probe path neither stalls "
                      f"nor crashes the suite, and survives it (issue #81)",
                      ok_run and survived, detail)

    # 3. No text-producing subprocess call without errors='replace'.
    # Skips the exempt file like check 1: test-guest-m0.py is the
    # user's file and its bare call is pinned there, not fixed here.
    no_errors = {}
    for p in scanned:
        if p.name in EXEMPT:
            continue
        lines = text_calls_without_errors(p)
        if lines:
            no_errors[p.name] = lines
    check("no text call without errors='replace' in tools/ (decode abort)",
          not no_errors, f"offenders={no_errors}" if no_errors else "")

    # 4. The exemption list is exactly the user's file, nothing else.
    check("the only exempt file is test-guest-m0.py",
          EXEMPT == {"test-guest-m0.py"}, f"exempt={sorted(EXEMPT)}")

    # 5. Positive control: the detector flags a bare text=True call.
    snippet = "import subprocess\nsubprocess.run(['x'], text=True)\n"
    tree = ast.parse(snippet)
    flagged = [n.lineno for n in ast.walk(tree)
               if isinstance(n, ast.Call)
               and "text" in {k.arg for k in n.keywords if k.arg}
               and "encoding" not in {k.arg for k in n.keywords if k.arg}]
    check("detector flags a bare text=True call (not vacuous)",
          flagged == [2], f"flagged={flagged}")

    # 6. Negative control: the detector passes an encoded call.
    snippet = ("import subprocess\n"
               "subprocess.run(['x'], encoding='utf-8', "
               "errors='replace', text=True)\n")
    tree = ast.parse(snippet)
    flagged = [n.lineno for n in ast.walk(tree)
               if isinstance(n, ast.Call)
               and "text" in {k.arg for k in n.keywords if k.arg}
               and "encoding" not in {k.arg for k in n.keywords if k.arg}]
    check("detector passes an encoded text=True call",
          flagged == [], f"flagged={flagged}")

    # 7. Positive control: the real detector flags the right encoding
    # with the handler omitted (issue #41's fixture).
    fixture = ("import subprocess\n"
               "subprocess.run(['x'], capture_output=True, text=True, "
               "encoding='utf-8')\n")
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False,
                                     encoding="utf-8") as f:
        f.write(fixture)
        fixture_path = f.name
    try:
        flagged = text_calls_without_errors(pathlib.Path(fixture_path))
    finally:
        os.unlink(fixture_path)
    check("detector flags encoding='utf-8' without errors='replace'",
          flagged == [2], f"flagged={flagged}")

    # 8. Negative control: the same fixture passes with the handler.
    fixture = ("import subprocess\n"
               "subprocess.run(['x'], capture_output=True, text=True, "
               "encoding='utf-8', errors='replace')\n")
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False,
                                     encoding="utf-8") as f:
        f.write(fixture)
        fixture_path = f.name
    try:
        flagged = text_calls_without_errors(pathlib.Path(fixture_path))
    finally:
        os.unlink(fixture_path)
    check("detector passes encoding='utf-8' with errors='replace'",
          flagged == [], f"flagged={flagged}")

    ok = sum(1 for _, p in results if p)
    print(f"\n{ok}/{len(results)} checks passed")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
