#!/usr/bin/env python3
"""Tests for tools/patch-ios-dsc.py. Builds fake dyld shared caches
(dyld_v1 header + mappings + a prologue word at the UIScreen
_boundingPathUtilities vaddr) and runs the tool as a subprocess.
Run: python3 test_sweet_patch_ios_dsc.py"""
import os
import struct
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "patch-ios-dsc.py")

CHECKS = 0
PATCH = struct.pack("<II", 0x52800000, 0xD65F03C0)
VADDR = 0x189089614
VM = 0x189000000
STP = 0xA9800000 | 0x1234  # stp prologue (the tool's 0xa9800000 mask)
PACIBSP = 0xD503237F


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def run(args, cwd):
    return subprocess.run([sys.executable, TOOL] + args, cwd=cwd,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)


def make_cache(path, mappings, prologues):
    """mappings: [(vm, size, file_offset)]; prologues: {vaddr: word}.

    Builds a dyld_v1 file: 0x4000-byte header, mapping table at
    0x100, mapping data at the given file offsets, prologue words
    written at each vaddr's file offset.
    """
    size = 0x4000
    for _, sz, fo in mappings:
        size = max(size, fo + sz)
    buf = bytearray(size)
    buf[0:7] = b"dyld_v1"
    struct.pack_into("<II", buf, 16, 0x100, len(mappings))
    for i, (vm, sz, fo) in enumerate(mappings):
        struct.pack_into("<QQI", buf, 0x100 + i * 32, vm, sz, fo)
    for vaddr, word in prologues.items():
        for vm, sz, fo in mappings:
            if vm <= vaddr < vm + sz:
                off = fo + (vaddr - vm)
                struct.pack_into("<I", buf, off, word)
                struct.pack_into("<I", buf, off + 4, 0xDEADBEEF)
                break
        else:
            raise ValueError("vaddr %#x not in any mapping" % vaddr)
    with open(path, "wb") as f:
        f.write(buf)


def cache_dir(tmp, name="cache"):
    d = os.path.join(tmp, name)
    os.makedirs(d)
    return d


def target_offset(mappings):
    for vm, sz, fo in mappings:
        if vm <= VADDR < vm + sz:
            return fo + (VADDR - vm)
    raise ValueError("vaddr not in any mapping")


def test_happy_and_rerun(tmp):
    d = cache_dir(tmp)
    p = os.path.join(d, "dyld_shared_cache_arm64")
    mappings = [(VM, 0x100000, 0x4000)]
    make_cache(p, mappings, {VADDR: STP})
    r = run([d], tmp)
    check("happy exit 0", r.returncode == 0, r.stderr)
    check("happy PATCHED once",
          r.stdout.count("PATCHED") == 1, r.stdout)
    check("happy names file and offset",
          "patching %s at %#x" % (p, target_offset(mappings)) in r.stdout,
          r.stdout)
    data = open(p, "rb").read()
    off = target_offset(mappings)
    check("happy bytes", data[off:off + 8] == PATCH)
    r = run([d], tmp)
    check("rerun exit 0", r.returncode == 0, r.stderr)
    check("rerun already patched",
          "already patched" in r.stdout, r.stdout)
    check("rerun writes nothing",
          open(p, "rb").read()[off:off + 8] == PATCH)


def test_pacibsp_and_second_word(tmp):
    d = cache_dir(tmp)
    p = os.path.join(d, "dyld_shared_cache_arm64")
    mappings = [(VM, 0x100000, 0x4000)]
    make_cache(p, mappings, {VADDR: PACIBSP})
    r = run([d], tmp)
    check("pacibsp exit 0", r.returncode == 0, r.stderr)
    check("pacibsp PATCHED", "PATCHED" in r.stdout, r.stdout)
    d2 = cache_dir(tmp, "cache2")
    p2 = os.path.join(d2, "dyld_shared_cache_arm64")
    make_cache(p2, mappings, {VADDR: 0xD65F03C0})
    before = open(p2, "rb").read()
    r = run([d2], tmp)
    check("ret first word exit 0", r.returncode == 0, r.stderr)
    check("ret first word already patched",
          "already patched" in r.stdout, r.stdout)
    check("ret first word writes nothing",
          open(p2, "rb").read() == before)


def test_skip_split_and_directory(tmp):
    d = cache_dir(tmp)
    p = os.path.join(d, "dyld_shared_cache_arm64")
    mappings = [(VM, 0x100000, 0x4000)]
    make_cache(p, mappings, {VADDR: STP})
    with open(os.path.join(d, "dyld_shared_cache_arm64.02"), "wb") as f:
        f.write(b"not a cache" * 100)
    os.makedirs(os.path.join(d, "dyld_shared_cache_arm64.99"))
    r = run([d], tmp)
    check("junk skipped exit 0", r.returncode == 0, r.stderr)
    check("junk skipped named", "skip" in r.stdout, r.stdout)
    check("junk skipped still patches",
          r.stdout.count("PATCHED") == 1, r.stdout)
    d2 = cache_dir(tmp, "cache2")
    p2a = os.path.join(d2, "dyld_shared_cache_arm64")
    p2b = os.path.join(d2, "dyld_shared_cache_arm64.01")
    make_cache(p2a, [(0x19C500000, 0x100000, 0x4000)], {})
    make_cache(p2b, mappings, {VADDR: STP})
    r = run([d2], tmp)
    check("split exit 0", r.returncode == 0, r.stderr)
    check("split patches second file",
          "patching %s" % p2b in r.stdout, r.stdout)
    check("split first file untouched",
          open(p2a, "rb").read()[0x4000:0x4000 + 8] != PATCH)


def test_refusal_and_bad_mapping(tmp):
    d = cache_dir(tmp)
    p = os.path.join(d, "dyld_shared_cache_arm64")
    mappings = [(VM, 0x100000, 0x4000)]
    make_cache(p, mappings, {VADDR: 0x12345678})
    before = open(p, "rb").read()
    r = run([d], tmp)
    check("bad prologue exit 1", r.returncode == 1, r.stderr)
    check("bad prologue names it",
          "not a known prologue" in r.stdout, r.stdout)
    check("bad prologue writes nothing",
          open(p, "rb").read() == before)
    d2 = cache_dir(tmp, "cache2")
    p2 = os.path.join(d2, "dyld_shared_cache_arm64")
    # Mapping claims to cover the vaddr but runs past the file.
    make_cache(p2, [(VM, 0x100000, 0x4000)], {})
    with open(p2, "r+b") as f:
        f.truncate(0x5000)
    r = run([d2], tmp)
    check("invalid mapping exit 1", r.returncode == 1, r.stderr)
    check("invalid mapping marked INVALID",
          "INVALID" in r.stdout, r.stdout)
    check("invalid mapping names it",
          "no cache mapping covers" in r.stderr, r.stderr)
    check("invalid mapping no traceback",
          "Traceback" not in r.stderr, r.stderr)


def test_patch_outside_file(tmp):
    d = cache_dir(tmp)
    p = os.path.join(d, "dyld_shared_cache_arm64")
    # Vaddr sits 4 bytes before the end of the mapping, so the
    # 8-byte patch would run past the file.
    mappings = [(VM, 0x89618, 0x4000)]
    make_cache(p, mappings, {})
    with open(p, "r+b") as f:
        f.seek(target_offset(mappings))
        f.write(struct.pack("<I", STP))
    r = run([d], tmp)
    check("patch outside exit 1", r.returncode == 1, r.stderr)
    check("patch outside names it",
          "patch outside cache file" in r.stderr, r.stderr)
    check("patch outside no traceback",
          "Traceback" not in r.stderr, r.stderr)


def test_missing_and_usage(tmp):
    empty = cache_dir(tmp, "empty")
    r = run([empty], tmp)
    check("empty dir exit 1", r.returncode == 1, r.stderr)
    check("empty dir names it",
          "no cache mapping covers" in r.stderr, r.stderr)
    check("empty dir no traceback",
          "Traceback" not in r.stderr, r.stderr)
    r = run([os.path.join(tmp, "nope")], tmp)
    check("missing dir exit 1", r.returncode == 1, r.stderr)
    check("missing dir no traceback",
          "Traceback" not in r.stderr, r.stderr)
    r = run([], tmp)
    check("no args exit 2", r.returncode == 2, r.stderr)
    check("no args usage on stderr",
          "usage: patch-ios-dsc.py" in r.stderr, r.stderr)
    check("no args one line",
          len(r.stderr.strip().splitlines()) == 1, r.stderr)
    check("no args no traceback",
          "Traceback" not in r.stderr, r.stderr)
    r = run(["--help"], tmp)
    check("help exit 0", r.returncode == 0, r.stderr)
    check("help usage on stdout",
          "usage: patch-ios-dsc.py" in r.stdout, r.stdout)


def main():
    tests = [test_happy_and_rerun, test_pacibsp_and_second_word,
             test_skip_split_and_directory, test_refusal_and_bad_mapping,
             test_patch_outside_file, test_missing_and_usage]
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
