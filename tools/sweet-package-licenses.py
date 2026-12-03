#!/usr/bin/env python3
"""Stage the six LICENSES/ texts the Sweet Runner installer ships.

The installer (packaging/sweet-runner.iss) does not ship without them,
and it cannot fetch them — nothing is downloaded at install time — so
the release build stages them first, from the canonical texts committed
under packaging/licenses-src/ plus two generated files:

  GPLv2.txt            the GPLv2 text, verbatim (QEMU fork)
  GPLv2-apfs-fuse.txt  the same GPLv2 text, a separate file so each
                       component's notice is unambiguous (docs/LICENSING.md
                       §3: the two are the same text on purpose)
  BSD-0-dynarmic.txt   the BSD-0 text, verbatim (dynarmic)
  BSD-3-lzfse.txt      the BSD-3 text, verbatim (lzfse)
  NOTICE.txt           generated one-page summary: every component, its
                       licence, and where its source lives
  GPLv2-OFFER.txt      generated written offer: the fork repo and the
                       exact commit the binary was built from

Usage:
    python3 tools/sweet-package-licenses.py --fork-commit <commit>
        [--version <x.y.z>] [--src DIR] [--out DIR] [--force]

--fork-commit is required and must name the exact ios-sweet-qemu
tag/commit the QEMU binary was built from: a binary whose source commit
cannot be named is not shippable (docs/LICENSING.md), so the tool
refuses to stage an offer that names nothing. The sources are the
committed files, never a network fetch, so staging is reproducible
offline. Exit 0 stages all six; exit 1 refuses (no fork commit, or a
non-empty output directory without --force); exit 2 is a bad input
(a missing source file).
"""
import argparse
import hashlib
import os
import sys

FORK_REPO = "https://github.com/albrans1bas-beep/ios-sweet-qemu"
PROJECT_REPO = "https://github.com/albrans1bas-beep/ios-sweet"

# Source file -> staged file. GPLv2 is staged twice on purpose (see the
# module docstring): one file per component, same text in both.
COPIES = [
    ("GPLv2.txt", "GPLv2.txt"),
    ("GPLv2.txt", "GPLv2-apfs-fuse.txt"),
    ("BSD-0.txt", "BSD-0-dynarmic.txt"),
    ("BSD-3.txt", "BSD-3-lzfse.txt"),
]

GENERATED = ["NOTICE.txt", "GPLv2-OFFER.txt"]

NOTICE_TEMPLATE = """Sweet Runner {version} — licence notices
======================================

This installer ships software under several licences. Our own code is
proprietary, all rights reserved (see LICENSE in albrans1bas-beep/ios-sweet):
nobody may reuse it for now. Everything below it is third-party code
with its own licence, and its full text is in this directory.

- The QEMU fork (ios-sweet-qemu) — GNU General Public License v2.
  The fork is QEMU 10.2.2 plus our patches (see GPLv2.txt). Its complete
  corresponding source is at {fork_repo} at commit {fork_commit}.
- The qemu-vphone base inside the fork — GNU General Public License v2.
  Covered by the fork's GPLv2 compliance; its copyright notices are
  intact in the source above.
- dynarmic, vendored in the fork at subprojects/dynarmic — BSD 0-Clause
  (see BSD-0-dynarmic.txt).
- lzfse, linked into the fork binary — BSD 3-Clause
  (see BSD-3-lzfse.txt).
- apfs-fuse, used by the image builder — GNU General Public License v2
  (see GPLv2-apfs-fuse.txt). The written offer covers it too.
- Apple software is never shipped: the image is built from your own
  IPSW on your machine, and no Apple bits are in any release artifact.

No further restrictions: nothing in this installer forbids you from
replacing the shipped QEMU binary with your own build of the fork.
"""

OFFER_TEMPLATE = """Written offer for the source code of the GPLv2 programs shipped
with Sweet Runner {version}
============================================================

The QEMU binary shipped with this installer, and the apfs-fuse tool
used by the image builder, are licensed under the GNU General Public
License version 2 (see GPLv2.txt).

The complete corresponding source code for the QEMU binary is
available at:

    {fork_repo}
    commit {fork_commit}

That repository holds the qemu-vphone tree, our patches under
patches/sweet/, the vendored dynarmic submodule, and the build
scripts and CI that produce the binary. The apfs-fuse source is
covered by the same offer: ask for it by name and it is supplied
with the QEMU source.

For at least three years after the last distribution of this version,
a copy of the complete corresponding source code on a durable medium
will be supplied for no more than the cost of physically performing
the distribution, on written request to the Sweet Runner project at:

    {project_repo}

State the version ({version}) and the commit above in the request.
"""


def fail(message, code):
    print(f"sweet-package-licenses: {message}", file=sys.stderr)
    return code


def printable_path(path):
    """Render a path so printing it never raises on a narrow stdout.

    A Unicode destination (e.g. .../漢字) under a cp1252 stdout used to
    crash the final summary with UnicodeEncodeError after all six files
    were written (issue #33). Escaping to stdout's own encoding keeps
    the path visible — as \\uXXXX escapes under cp1252, as the real
    characters under UTF-8 — instead of dropping it.
    """
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    return os.fspath(path).encode(encoding, "backslashreplace").decode(encoding)


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    parser = argparse.ArgumentParser(
        description="Stage the six LICENSES/ texts for the installer.")
    parser.add_argument("--fork-commit", default="",
                        help="exact ios-sweet-qemu tag/commit the QEMU "
                             "binary was built from (required)")
    parser.add_argument("--version", default="0.1.0",
                        help="Sweet Runner version (default: 0.1.0)")
    parser.add_argument("--src", default=os.path.join(
        root, "packaging", "licenses-src"),
        help="directory holding the canonical licence texts")
    parser.add_argument("--out", default=os.path.join(
        root, "packaging", "staging", "LICENSES"),
        help="directory to stage the six files into")
    parser.add_argument("--force", action="store_true",
                        help="overwrite an existing staged file")
    args = parser.parse_args(argv)

    # A reference that is only whitespace names nothing: strip it before
    # the check and before embedding it, or the offer would stage with
    # a blank commit line (issue #32).
    fork_commit = args.fork_commit.strip()
    if not fork_commit:
        return fail("refusing: --fork-commit names the exact ios-sweet-qemu "
                    "tag/commit the QEMU binary was built from, and a "
                    "binary whose source commit cannot be named is not "
                    "shippable (docs/LICENSING.md)", 1)

    texts = {}
    for source, _staged in COPIES:
        if source in texts:
            continue
        path = os.path.join(args.src, source)
        if not os.path.isfile(path):
            return fail(f"missing licence source: {path}", 2)
        with open(path, "rb") as f:
            texts[source] = f.read()

    if os.path.isdir(args.out) and os.listdir(args.out) and not args.force:
        return fail(f"refusing: {args.out} is not empty "
                    "(pass --force to overwrite)", 1)
    os.makedirs(args.out, exist_ok=True)

    staged = {}
    for source, name in COPIES:
        staged[name] = texts[source]
    staged["NOTICE.txt"] = NOTICE_TEMPLATE.format(
        version=args.version, fork_commit=fork_commit,
        fork_repo=FORK_REPO).encode()
    staged["GPLv2-OFFER.txt"] = OFFER_TEMPLATE.format(
        version=args.version, fork_commit=fork_commit,
        fork_repo=FORK_REPO, project_repo=PROJECT_REPO).encode()

    for name in sorted(staged):
        path = os.path.join(args.out, name)
        with open(path, "wb") as f:
            f.write(staged[name])
        digest = hashlib.sha256(staged[name]).hexdigest()
        print(f"staged {name} sha256:{digest}")
    print(f"6 files in {printable_path(args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
