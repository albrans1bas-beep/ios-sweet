#!/usr/bin/env python3
"""Extract the three OS dmgs from an iOS IPSW.

The CI rootfs.yml step "Extract the three OS dmgs" used to be inline
Python; this is that step as a standalone tool, so the IPSW wizard
(docs/IPSW-WIZARD.md, path A step 2) can run it on the user's machine
and the wizard no longer reports "no tool yet" for the dmgs step.

Reads BuildManifest.plist from the IPSW (a zip), takes the first
BuildIdentity's Manifest, picks the .dmg entries and classifies them
exactly the way CI did -- key 'os' (or containing 'operating') is OS,
'SystemOS' contains 'system', 'AppOS' contains 'app' -- and extracts
them as dmgs/OS.dmg, dmgs/SystemOS.dmg, dmgs/AppOS.dmg.

Usage:
    sweet-dmgs.py IPSW [--out DIR] [--list] [--dry-run]
                      [--delete-ipsw] [--identity N]

Exit codes: 0 extracted (or listed), 1 a required dmg is missing
from the manifest, 2 input error (no such file, not a zip, no
BuildManifest.plist, bad plist, unsafe member path).
"""
import argparse
import os
import plistlib
import shutil
import sys
import zipfile

WANT = ("OS", "SystemOS", "AppOS")


def classify(key):
    """CI-verbatim classification of a manifest key to a dmg slot."""
    lk = key.lower()
    if lk == "os" or "operating" in lk:
        return "OS"
    if "system" in lk:
        return "SystemOS"
    if "app" in lk:
        return "AppOS"
    return None


def safe_member(path):
    """Reject absolute paths and '..' escapes (zip-slip guard)."""
    if os.path.isabs(path):
        return False
    parts = path.replace("\\", "/").split("/")
    return ".." not in parts


def find_dmgs(ipsw_path, identity=0):
    """Return {slot: manifest path} for the three OS dmgs.

    Raises ValueError with a plain message on any input problem, so
    main() can turn it into exit 2.
    """
    try:
        z = zipfile.ZipFile(ipsw_path)
    except (OSError, zipfile.BadZipFile) as e:
        raise ValueError("cannot open %s as a zip: %s" % (ipsw_path, e))
    with z:
        try:
            raw = z.read("BuildManifest.plist")
        except KeyError:
            raise ValueError("%s has no BuildManifest.plist" % ipsw_path)
        try:
            bm = plistlib.loads(raw)
        except Exception as e:  # plistlib raises several types
            raise ValueError("BuildManifest.plist is not a plist: %s" % e)
        identities = bm.get("BuildIdentities")
        if not identities:
            raise ValueError("BuildManifest.plist has no BuildIdentities")
        if identity < 0 or identity >= len(identities):
            raise ValueError(
                "identity %d out of range (%d identities)"
                % (identity, len(identities)))
        manifest = identities[identity].get("Manifest", {})
        dmg = {}
        for k, v in manifest.items():
            path = v.get("Info", {}).get("Path", "")
            if path.endswith(".dmg"):
                dmg[k] = path
        print("dmg keys:", {k: os.path.basename(v)
                            for k, v in dmg.items()})
        want = {}
        for k, path in dmg.items():
            slot = classify(k)
            if slot is None:
                continue
            if slot in want:
                print("warning: %s also maps to %s, using %s"
                      % (k, slot, path))
            want[slot] = path
        missing = [s for s in WANT if s not in want]
        if missing:
            raise LookupError(
                "missing OS dmg(s) in BuildManifest.plist: %s "
                "(found %s)" % (", ".join(missing),
                                ", ".join(sorted(want)) or "none"))
        for path in want.values():
            if not safe_member(path):
                raise ValueError("unsafe dmg path in manifest: %r" % path)
        return want


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Extract the three OS dmgs (OS, SystemOS, AppOS) "
                    "from an iOS IPSW.")
    ap.add_argument("ipsw", help="path to the .ipsw file")
    ap.add_argument("--out", default="dmgs",
                    help="directory for the extracted dmgs "
                         "(default: dmgs)")
    ap.add_argument("--list", action="store_true",
                    help="print the dmg keys and manifest paths, "
                         "do not extract")
    ap.add_argument("--dry-run", action="store_true",
                    help="print what would be extracted, extract nothing")
    ap.add_argument("--delete-ipsw", action="store_true",
                    help="remove the IPSW after a successful extract "
                         "(what CI does)")
    ap.add_argument("--identity", type=int, default=0,
                    help="BuildIdentities entry to use (default: 0)")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.ipsw):
        print("no such file: %s" % args.ipsw, file=sys.stderr)
        return 2
    try:
        want = find_dmgs(args.ipsw, args.identity)
    except LookupError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    except ValueError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2

    if args.list:
        for slot in WANT:
            print("%s -> %s" % (slot, want[slot]))
        return 0
    if args.dry_run:
        for slot in WANT:
            print("would extract %s -> %s/%s.dmg"
                  % (want[slot], args.out, slot))
        return 0

    total = 0
    with zipfile.ZipFile(args.ipsw) as z:
        for slot in WANT:
            path = want[slot]
            print("%s -> %s" % (slot, path))
            z.extract(path, args.out)
            staged = os.path.join(args.out, path)
            dest = os.path.join(args.out, "%s.dmg" % slot)
            os.replace(staged, dest)
            # Tidy the empty subdirectories the extract created.
            parent = os.path.dirname(staged)
            while parent and parent != args.out and os.path.isdir(parent):
                try:
                    os.rmdir(parent)
                except OSError:
                    break
                parent = os.path.dirname(parent)
            size = os.path.getsize(dest)
            total += size
            print("  %s (%d bytes)" % (dest, size))
    print("extracted %d dmgs -> %s/ (%d bytes total)"
          % (len(WANT), args.out, total))
    if args.delete_ipsw:
        os.remove(args.ipsw)
        print("removed %s" % args.ipsw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
