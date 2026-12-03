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
import os
import pathlib
import re
import tempfile
import tokenize
import io

HERE = os.path.dirname(os.path.abspath(__file__))
CALLS = ("run", "check_output", "check_call", "Popen", "call")
EXEMPT = {"test-guest-m0.py"}  # the user's file; see the docstring

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'} - {name}" + (f"  [{detail}]" if detail else ""))


def source_of(path):
    """Source text for scanning, never a traceback.

    A file that is not valid UTF-8 must be a named failure, not the end of the
    suite (issue #78): errors='replace' keeps every line number the AST and the
    tokenizer need, and the file is still parsed as Python afterwards.
    """
    return path.read_text(encoding="utf-8", errors="replace")


def text_calls_without_encoding(path):
    """Line numbers of text-producing subprocess calls with no encoding=."""
    tree = ast.parse(source_of(path))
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


PROBE_SPEC = re.compile(r"#\s*([A-Za-z0-9_.-]+)-probe:\s*(\S.*)$")


def declared_probe_codepoints(path):
    """{lineno: codec} for real comment tokens that declare a probe.

    Three things the substring search got wrong (issue #67):

      * it matched text inside a string literal, so a subprocess argument
        containing the marker text suppressed a real violation;
      * it accepted an empty reason, because `in` does not care what follows;
      * it allowed any codec, because the marker named cp1252 but the code could
        decode cp932 - a declaration has to name the codec it permits.

    COMMENT tokens are the only place a declaration can live, and the codec in
    the marker must equal the encoding= in the call.
    """
    found = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source_of(path)).readline):
            if tok.type != tokenize.COMMENT:
                continue
            m = PROBE_SPEC.search(tok.string)
            if m:
                found[tok.start[0]] = m.group(1)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return found


def non_utf8_encodings(path):
    """Text-producing calls whose encoding= is not utf-8 and not a declared probe.

    A test that proves the tool's Windows behaviour has to *decode cp1252 on
    purpose* - test_sweet_package_licenses.py says so in its own comment
    ("cp1252-representable characters only survive with this decode"). Banning
    the string outright would fail the one test that pins the bug, so a
    non-utf-8 encoding is allowed only when a real comment on the call's own
    lines reads `# <codec>-probe: <why>` and names the same codec.
    """
    tree = ast.parse(source_of(path))
    declared = declared_probe_codepoints(path)
    lines = source_of(path).splitlines()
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
        codec = value.value if isinstance(value, ast.Constant) else None
        start = node.lineno
        end = getattr(node, "end_lineno", node.lineno)
        if any(declared.get(ln) == codec for ln in range(start, end + 1)):
            continue
        bad.append(node.lineno)
    del lines
    return bad


def text_calls_without_errors(path):
    """Line numbers of text-producing calls whose errors= is not 'replace'.

    A call with encoding='utf-8' but no errors= still raises
    UnicodeDecodeError on an invalid byte, so the handler is part of
    the rule, not optional polish (issue #41).
    """
    tree = ast.parse(source_of(path))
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

    # issue #66: the probe lives in a directory this suite owns. The old shape
    # wrote `suite-hygiene-probe.py` into the checkout root and unlinked it in a
    # finally, so any local work under that name was overwritten and then
    # deleted - a tool that tests for data loss must not cause it.
    probe_dir = tempfile.mkdtemp(prefix="sweet-hygiene-")
    tmp = pathlib.Path(probe_dir) / "probe.py"

    def probe(*source_lines):
        tmp.write_text(chr(10).join(source_lines), encoding="utf-8")

    try:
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
        check("an undeclared non-utf-8 encoding still fails",
              bare == [2] and empty == [2],
              f"bare={bare} empty-reason={empty}")
        check("a cp1252 probe with a stated reason passes",
              declared == [], f"declared={declared}")
    finally:
        if tmp.exists():
            tmp.unlink()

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

    # 3b-3e: the declaration is a real comment that names its own codec, and
    # the probe file belongs to this suite (issues #66, #67, #78). A substring
    # search over the call's source lines accepted the marker inside a string
    # literal, accepted an empty reason, and accepted any codec; and the probe
    # path was the checkout root, which this suite overwrote and then deleted.
    own_dir = pathlib.Path(tmp).parent
    check("the probe file lives under a directory this suite owns",
          str(tmp).startswith(str(own_dir)) and "sweet-hygiene-" in str(own_dir)
          and pathlib.Path(HERE).parent not in pathlib.Path(tmp).parents,
          str(tmp))

    probe("import subprocess",
          "subprocess.run(['x', '# cp1252-probe: in a string'], text=True, "
          "encoding='cp932')")
    in_literal = non_utf8_encodings(tmp)
    probe("import subprocess",
          "subprocess.run(['x'], text=True, encoding='cp932')  "
          "# cp1252-probe: names the wrong codec")
    wrong_codec = non_utf8_encodings(tmp)
    probe("import subprocess",
          "subprocess.run(['x'], text=True, encoding='cp932')  "
          "# cp932-probe: the child writes cp932")
    right_codec = non_utf8_encodings(tmp)
    check("a marker inside a string literal is not a declaration",
          in_literal == [2], f"flagged={in_literal}")
    check("a marker naming a different codec is not a declaration",
          wrong_codec == [2], f"flagged={wrong_codec}")
    check("a marker naming the call's own codec is a declaration",
          right_codec == [], f"flagged={right_codec}")

    # 3f (#78): a file that is not UTF-8 is a named failure, not a traceback.
    # The suite aborted at the old probe path because read_text(encoding='utf-8')
    # raised before any check could run, which reads as the suite being broken.
    latin = pathlib.Path(own_dir) / "latin.py"
    latin_src = chr(10).join([
        "import subprocess",
        "subprocess.run(['\u00e9'], text=True, encoding='cp932')",
        "",
    ])
    latin.write_bytes(latin_src.encode("cp1252"))
    try:
        flagged = non_utf8_encodings(latin)
        check("a non-UTF-8 file is a named failure, not a traceback",
              flagged == [2], f"flagged={flagged}")
    except Exception as e:  # noqa: BLE001 - the point of the check
        check("a non-UTF-8 file is a named failure, not a traceback",
              False, f"{type(e).__name__}: {e}")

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
    import sys
    sys.exit(main())
