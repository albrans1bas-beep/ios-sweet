#!/usr/bin/env python3
"""Suite-hygiene checks for tools/ (issues #15, #17, #23, #24, #26, #29).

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
                comments[tok.start[0]] = tok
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
        declared = False
        for ln in range(first, last + 1):
            token = comments.get(ln)
            if token is None or not token.string.startswith(PROBE_MARKER):
                continue
            if not token.string[len(PROBE_MARKER):].strip():
                continue
            # AST columns count UTF-8 bytes. A trailing declaration belongs
            # to this call only if no other code follows its closing paren.
            if ln == last:
                prefix = token.line[:token.start[1]].encode("utf-8")
                if prefix[node.end_col_offset:].strip():
                    continue
            declared = True
            break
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
    # file named suite-hygiene-probe.py (issue #66). A sentinel at the
    # old path must survive the run, whether it was already there or
    # this check put it there.
    import tempfile
    sentinel = pathlib.Path(HERE).parent / "suite-hygiene-probe.py"
    sentinel_existed = sentinel.exists()
    sentinel_content = (sentinel.read_text(encoding="utf-8")
                        if sentinel_existed
                        else "sentinel: the suite must not touch this file\n")
    if not sentinel_existed:
        sentinel.write_text(sentinel_content, encoding="utf-8")
    try:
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
    finally:
        survived = (sentinel.exists()
                    and sentinel.read_text(encoding="utf-8") == sentinel_content)
        if not sentinel_existed and sentinel.exists():
            sentinel.unlink()
    check("a pre-existing root sentinel survives the probe",
          survived, "sentinel missing or changed" if not survived else "")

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
    import tempfile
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

    with tempfile.TemporaryDirectory() as td:
        pair = pathlib.Path(td) / "adjacent.py"
        pair.write_text("import subprocess\n"
                        "subprocess.run(['é'], text=True, encoding='cp1252'); "
                        "subprocess.run([], text=True, encoding='cp1252') "
                        "# cp1252-probe: only the second call\n", encoding="utf-8")
        adjacent = non_utf8_encodings(pair)
        check("a trailing declaration only covers its own call",
              adjacent == [2], f"adjacent={adjacent}")

    ok = sum(1 for _, p in results if p)
    print(f"\n{ok}/{len(results)} checks passed")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
