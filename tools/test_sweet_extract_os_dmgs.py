#!/usr/bin/env python3
"""Tests for tools/extract-os-dmgs.py. Builds fake IPSWs (a zip with a
BuildManifest.plist + fake .dmg members) and runs the tool as a
subprocess. Run: python3 test_sweet_extract_os_dmgs.py"""
import os
import plistlib
import subprocess
import sys
import tempfile
import zipfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "extract-os-dmgs.py")

CHECKS = 0


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def run(args, cwd):
    return subprocess.run([sys.executable, TOOL] + args, cwd=cwd,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)


def make_ipsw(path, manifest, members, identity_manifests=None):
    """manifest: {key: dmg path}; members: {zip path: bytes}."""
    if identity_manifests is None:
        identity_manifests = [{"Manifest": {
            k: {"Info": {"Path": p}} for k, p in manifest.items()}}]
    bm = {"BuildIdentities": identity_manifests}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("BuildManifest.plist", plistlib.dumps(bm))
        for name, data in members.items():
            z.writestr(name, data)


def test_happy(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    outdir = os.path.join(tmp, "dmgs")
    members = {
        "058-11111-222.dmg": b"OS" * 100,
        "058-33333-444.dmg": b"SYS" * 50,
        "Firmware/AppOS.dmg": b"APP" * 200,
    }
    make_ipsw(ipsw, {
        "OS": "058-11111-222.dmg",
        "SystemOS": "058-33333-444.dmg",
        "AppOS": "Firmware/AppOS.dmg",
    }, members)
    r = run([ipsw, outdir], tmp)
    check("happy exit 0", r.returncode == 0, r.stderr)
    for slot, want in (("OS", b"OS" * 100), ("SystemOS", b"SYS" * 50),
                       ("AppOS", b"APP" * 200)):
        p = os.path.join(outdir, slot + ".dmg")
        check("happy %s extracted" % slot,
              os.path.isfile(p) and open(p, "rb").read() == want)
    check("happy prints sizes",
          "OS ok 200" in r.stdout and "SystemOS ok 150" in r.stdout
          and "AppOS ok 600" in r.stdout, r.stdout)
    left = []
    for root, _dirs, files in os.walk(os.path.join(outdir, "_x")):
        left.extend(files)
    check("happy no dmg left under _x", left == [], str(left))


def test_classify(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    outdir = os.path.join(tmp, "dmgs")
    # 'OperatingSystem' maps to OS (CI's 'operating' rule); keys are
    # matched case-insensitively; extra .dmg keys and non-.dmg
    # manifest entries are ignored.
    make_ipsw(ipsw, {
        "OperatingSystem": "a.dmg",
        "SYSTEMOS": "b.dmg",
        "appos": "c.dmg",
        "RestoreRamDisk": "r.dmg",
        "KernelCache": "kernelcache",
    }, {"a.dmg": b"1", "b.dmg": b"2", "c.dmg": b"3", "r.dmg": b"R",
        "kernelcache": b"K"})
    r = run([ipsw, outdir], tmp)
    check("classify exit 0", r.returncode == 0, r.stderr)
    check("classify operating key maps to OS",
          open(os.path.join(outdir, "OS.dmg"), "rb").read() == b"1")
    check("classify lowercase keys map",
          open(os.path.join(outdir, "SystemOS.dmg"), "rb").read() == b"2"
          and open(os.path.join(outdir, "AppOS.dmg"), "rb").read() == b"3")
    check("classify extra keys ignored",
          sorted(os.listdir(outdir)) == ["AppOS.dmg", "OS.dmg", "SystemOS.dmg"],
          str(os.listdir(outdir)))
    check("classify flat paths remove _x",
          not os.path.exists(os.path.join(outdir, "_x")))
    # BuildIdentities[0] is the one used; a second identity with
    # different paths is ignored.
    ipsw2 = os.path.join(tmp, "test2.ipsw")
    idents = [
        {"Manifest": {
            "OS": {"Info": {"Path": "a.dmg"}},
            "SystemOS": {"Info": {"Path": "b.dmg"}},
            "AppOS": {"Info": {"Path": "c.dmg"}}}},
        {"Manifest": {
            "OS": {"Info": {"Path": "z.dmg"}},
            "SystemOS": {"Info": {"Path": "y.dmg"}},
            "AppOS": {"Info": {"Path": "x.dmg"}}}},
    ]
    make_ipsw(ipsw2, {}, {"a.dmg": b"1", "b.dmg": b"2", "c.dmg": b"3",
                          "z.dmg": b"Z", "y.dmg": b"Y", "x.dmg": b"X"},
              identity_manifests=idents)
    r = run([ipsw2, os.path.join(tmp, "dmgs2")], tmp)
    check("classify identity 0 used",
          r.returncode == 0 and
          open(os.path.join(tmp, "dmgs2", "OS.dmg"), "rb").read() == b"1",
          r.stderr)


def test_missing_slot(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    outdir = os.path.join(tmp, "dmgs")
    make_ipsw(ipsw, {"OS": "a.dmg", "SystemOS": "b.dmg"},
              {"a.dmg": b"1", "b.dmg": b"2"})
    r = run([ipsw, outdir], tmp)
    check("missing AppOS exit 1", r.returncode == 1, r.stderr)
    check("missing AppOS names it", "AppOS" in r.stderr, r.stderr)
    check("missing AppOS extracts nothing",
          not os.path.exists(os.path.join(outdir, "OS.dmg")))


def test_member_missing(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    make_ipsw(ipsw, {
        "OS": "a.dmg", "SystemOS": "b.dmg", "AppOS": "c.dmg",
    }, {"a.dmg": b"1", "b.dmg": b"2"})  # c.dmg not in the zip
    r = run([ipsw, os.path.join(tmp, "dmgs")], tmp)
    check("missing member exit 2", r.returncode == 2, r.stderr)
    check("missing member no traceback", "Traceback" not in r.stderr, r.stderr)


def test_input_errors(tmp):
    r = run([os.path.join(tmp, "nope.ipsw"), os.path.join(tmp, "dmgs")], tmp)
    check("missing file exit 2", r.returncode == 2, r.stderr)
    check("missing file no traceback", "Traceback" not in r.stderr, r.stderr)
    bad = os.path.join(tmp, "bad.ipsw")
    open(bad, "wb").write(b"not a zip")
    r = run([bad, os.path.join(tmp, "dmgs")], tmp)
    check("not a zip exit 2", r.returncode == 2, r.stderr)
    check("not a zip no traceback", "Traceback" not in r.stderr, r.stderr)
    noman = os.path.join(tmp, "noman.ipsw")
    with zipfile.ZipFile(noman, "w") as z:
        z.writestr("a.dmg", b"x")
    r = run([noman, os.path.join(tmp, "dmgs")], tmp)
    check("no BuildManifest exit 2", r.returncode == 2, r.stderr)
    check("no BuildManifest no traceback",
          "Traceback" not in r.stderr, r.stderr)
    badplist = os.path.join(tmp, "badplist.ipsw")
    with zipfile.ZipFile(badplist, "w") as z:
        z.writestr("BuildManifest.plist", b"not a plist")
    r = run([badplist, os.path.join(tmp, "dmgs")], tmp)
    check("bad plist exit 2", r.returncode == 2, r.stderr)
    check("bad plist no traceback", "Traceback" not in r.stderr, r.stderr)
    r = run([], tmp)
    check("no args exit 2", r.returncode == 2, r.stderr)
    check("no args prints usage", "usage:" in r.stderr, r.stderr)
    check("no args no traceback", "Traceback" not in r.stderr, r.stderr)
    r = run([os.path.join(tmp, "only-one.ipsw")], tmp)
    check("one arg exit 2", r.returncode == 2, r.stderr)


def test_rerun(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    outdir = os.path.join(tmp, "dmgs")
    make_ipsw(ipsw, {
        "OS": "a.dmg", "SystemOS": "b.dmg", "AppOS": "c.dmg",
    }, {"a.dmg": b"1", "b.dmg": b"2", "c.dmg": b"3"})
    r = run([ipsw, outdir], tmp)
    check("rerun first exit 0", r.returncode == 0, r.stderr)
    keep = os.path.join(outdir, "keep.txt")
    open(keep, "w").write("mine")
    ipsw2 = os.path.join(tmp, "test2.ipsw")
    make_ipsw(ipsw2, {
        "OS": "a.dmg", "SystemOS": "b.dmg", "AppOS": "c.dmg",
    }, {"a.dmg": b"NEW", "b.dmg": b"2", "c.dmg": b"3"})
    r = run([ipsw2, outdir], tmp)
    check("rerun exit 0", r.returncode == 0, r.stderr)
    check("rerun overwrites",
          open(os.path.join(outdir, "OS.dmg"), "rb").read() == b"NEW")
    check("rerun keeps other files",
          open(keep).read() == "mine")


def main():
    tests = [test_happy, test_classify, test_missing_slot,
             test_member_missing, test_input_errors, test_rerun]
    for t in tests:
        with tempfile.TemporaryDirectory() as tmp:
            t(tmp)
    print("%d checks passed" % CHECKS)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
