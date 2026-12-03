#!/usr/bin/env python3
"""Tests for tools/sweet-dmgs.py. Builds fake IPSWs (a zip with a
BuildManifest.plist + fake .dmg members) and runs the tool as a
subprocess. Run: python3 test_sweet_dmgs.py"""
import os
import plistlib
import subprocess
import sys
import tempfile
import zipfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "sweet-dmgs.py")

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
    members = {
        "058-11111-222.dmg": b"OS" * 100,
        "058-33333-444.dmg": b"SYS" * 50,
        "Firmware/AppOS.dmg": b"APP" * 200,
        "058-55555-666.dmg": b"RAMDISK" * 10,  # not an OS dmg
    }
    make_ipsw(ipsw, {
        "OS": "058-11111-222.dmg",
        "SystemOS": "058-33333-444.dmg",
        "AppOS": "Firmware/AppOS.dmg",
        "RestoreRamDisk": "058-55555-666.dmg",
    }, members)
    r = run([ipsw], tmp)
    check("happy exit 0", r.returncode == 0, r.stderr)
    for slot, want in (("OS", b"OS" * 100), ("SystemOS", b"SYS" * 50),
                       ("AppOS", b"APP" * 200)):
        p = os.path.join(tmp, "dmgs", slot + ".dmg")
        check("happy %s extracted" % slot,
              os.path.isfile(p) and open(p, "rb").read() == want)
    check("happy no leftover subdir",
          not os.path.exists(os.path.join(tmp, "dmgs", "Firmware")))
    check("happy prints slots",
          "OS -> 058-11111-222.dmg" in r.stdout and
          "extracted 3 dmgs" in r.stdout, r.stdout)


def test_list_and_dry_run(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    make_ipsw(ipsw, {
        "OS": "a.dmg", "SystemOS": "b.dmg", "AppOS": "c.dmg",
    }, {"a.dmg": b"1", "b.dmg": b"2", "c.dmg": b"3"})
    r = run([ipsw, "--list"], tmp)
    check("list exit 0", r.returncode == 0, r.stderr)
    check("list prints all three",
          "OS -> a.dmg" in r.stdout and
          "SystemOS -> b.dmg" in r.stdout and
          "AppOS -> c.dmg" in r.stdout, r.stdout)
    check("list extracts nothing",
          not os.path.exists(os.path.join(tmp, "dmgs")))
    r = run([ipsw, "--dry-run"], tmp)
    check("dry-run exit 0", r.returncode == 0, r.stderr)
    check("dry-run extracts nothing",
          not os.path.exists(os.path.join(tmp, "dmgs")))
    check("dry-run names outputs",
          "would extract a.dmg -> dmgs/OS.dmg" in r.stdout, r.stdout)


def test_missing_dmg(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    make_ipsw(ipsw, {"OS": "a.dmg", "SystemOS": "b.dmg"},
              {"a.dmg": b"1", "b.dmg": b"2"})
    r = run([ipsw], tmp)
    check("missing AppOS exit 1", r.returncode == 1, r.stderr)
    check("missing AppOS names it", "AppOS" in r.stderr, r.stderr)
    check("missing AppOS extracts nothing",
          not os.path.exists(os.path.join(tmp, "dmgs")))


def test_input_errors(tmp):
    r = run([os.path.join(tmp, "nope.ipsw")], tmp)
    check("missing file exit 2", r.returncode == 2, r.stderr)
    bad = os.path.join(tmp, "bad.ipsw")
    open(bad, "wb").write(b"not a zip")
    r = run([bad], tmp)
    check("not a zip exit 2", r.returncode == 2, r.stderr)
    noman = os.path.join(tmp, "noman.ipsw")
    with zipfile.ZipFile(noman, "w") as z:
        z.writestr("a.dmg", b"x")
    r = run([noman], tmp)
    check("no BuildManifest exit 2", r.returncode == 2, r.stderr)
    badplist = os.path.join(tmp, "badplist.ipsw")
    with zipfile.ZipFile(badplist, "w") as z:
        z.writestr("BuildManifest.plist", b"not a plist")
    r = run([badplist], tmp)
    check("bad plist exit 2", r.returncode == 2, r.stderr)


def test_delete_ipsw_and_rerun(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    make_ipsw(ipsw, {
        "OS": "a.dmg", "SystemOS": "b.dmg", "AppOS": "c.dmg",
    }, {"a.dmg": b"1", "b.dmg": b"2", "c.dmg": b"3"})
    r = run([ipsw, "--delete-ipsw"], tmp)
    check("delete-ipsw exit 0", r.returncode == 0, r.stderr)
    check("delete-ipsw removed the ipsw",
          not os.path.exists(ipsw))
    # Re-run over the same outputs: overwrite, still exit 0.
    ipsw2 = os.path.join(tmp, "test2.ipsw")
    make_ipsw(ipsw2, {
        "OS": "a.dmg", "SystemOS": "b.dmg", "AppOS": "c.dmg",
    }, {"a.dmg": b"NEW", "b.dmg": b"2", "c.dmg": b"3"})
    r = run([ipsw2], tmp)
    check("rerun exit 0", r.returncode == 0, r.stderr)
    check("rerun overwrites",
          open(os.path.join(tmp, "dmgs", "OS.dmg"), "rb").read() == b"NEW")


def test_identity_and_classify(tmp):
    # Second identity has the dmgs; first has none.
    ipsw = os.path.join(tmp, "test.ipsw")
    idents = [
        {"Manifest": {"RestoreRamDisk": {"Info": {"Path": "r.dmg"}}}},
        {"Manifest": {
            "OS": {"Info": {"Path": "a.dmg"}},
            "SystemOS": {"Info": {"Path": "b.dmg"}},
            "AppOS": {"Info": {"Path": "c.dmg"}}}},
    ]
    make_ipsw(ipsw, {}, {"a.dmg": b"1", "b.dmg": b"2", "c.dmg": b"3"},
              identity_manifests=idents)
    r = run([ipsw], tmp)
    check("identity 0 missing exit 1", r.returncode == 1, r.stderr)
    r = run([ipsw, "--identity", "1"], tmp)
    check("identity 1 exit 0", r.returncode == 0, r.stderr)
    check("identity 1 extracted",
          os.path.isfile(os.path.join(tmp, "dmgs", "AppOS.dmg")))
    r = run([ipsw, "--identity", "9"], tmp)
    check("identity out of range exit 2", r.returncode == 2, r.stderr)
    # 'OperatingSystem' also maps to OS (CI's 'operating' rule).
    ipsw2 = os.path.join(tmp, "test2.ipsw")
    make_ipsw(ipsw2, {
        "OperatingSystem": "a.dmg",
        "SystemOS": "b.dmg", "AppOS": "c.dmg",
    }, {"a.dmg": b"1", "b.dmg": b"2", "c.dmg": b"3"})
    r = run([ipsw2, "--list"], tmp)
    check("operating key maps to OS",
          r.returncode == 0 and "OS -> a.dmg" in r.stdout, r.stdout)


def test_unsafe_path(tmp):
    ipsw = os.path.join(tmp, "test.ipsw")
    make_ipsw(ipsw, {
        "OS": "../evil.dmg", "SystemOS": "b.dmg", "AppOS": "c.dmg",
    }, {"b.dmg": b"2", "c.dmg": b"3"})
    r = run([ipsw], tmp)
    check("unsafe path exit 2", r.returncode == 2, r.stderr)
    check("unsafe path extracts nothing",
          not os.path.exists(os.path.join(tmp, "dmgs")))


def main():
    tests = [test_happy, test_list_and_dry_run, test_missing_dmg,
             test_input_errors, test_delete_ipsw_and_rerun,
             test_identity_and_classify, test_unsafe_path]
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
