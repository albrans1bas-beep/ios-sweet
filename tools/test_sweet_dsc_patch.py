#!/usr/bin/env python3
"""Tests for tools/sweet-dsc-patch.py. Builds fake dyld shared
caches (dyld_v1 header + mappings + prologue bytes at the target
vaddrs) and runs the tool as a subprocess.
Run: python3 test_sweet_dsc_patch.py"""
import os
import struct
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "sweet-dsc-patch.py")

CHECKS = 0
PATCH = struct.pack("<II", 0x52800000, 0xD65F03C0)
V1 = 0x189089614
V2 = 0x19C57C430
STP = 0xA9800000 | 0x1234  # stp prologue (CI's 0xa9800000 mask)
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


def test_happy_and_rerun(tmp):
    d = cache_dir(tmp)
    make_cache(os.path.join(d, "dyld_shared_cache_arm64"),
               [(0x189000000, 0x100000, 0x4000),
                (0x19C500000, 0x100000, 0x104000)],
               {V1: STP, V2: PACIBSP})
    r = run(["--cache-dir", d], tmp)
    check("happy exit 0", r.returncode == 0, r.stderr)
    check("happy patches both",
          "PATCHED" in r.stdout and r.stdout.count("PATCHED") == 2,
          r.stdout)
    data = open(os.path.join(d, "dyld_shared_cache_arm64"), "rb").read()
    check("happy V1 bytes",
          data[0x4000 + (V1 - 0x189000000):
               0x4000 + (V1 - 0x189000000) + 8] == PATCH)
    check("happy V2 bytes",
          data[0x104000 + (V2 - 0x19C500000):
               0x104000 + (V2 - 0x19C500000) + 8] == PATCH)
    r = run(["--cache-dir", d], tmp)
    check("rerun exit 0", r.returncode == 0, r.stderr)
    check("rerun already patched",
          r.stdout.count("already patched") == 2, r.stdout)


def test_subcache_split_and_skip(tmp):
    d = cache_dir(tmp)
    make_cache(os.path.join(d, "dyld_shared_cache_arm64"),
               [(0x189000000, 0x100000, 0x4000)], {V1: STP})
    make_cache(os.path.join(d, "dyld_shared_cache_arm64.01"),
               [(0x19C500000, 0x100000, 0x4000)], {V2: STP})
    # Not a dyld cache: skipped, must not break the run.
    with open(os.path.join(d, "dyld_shared_cache_arm64.02"), "wb") as f:
        f.write(b"not a cache" * 100)
    r = run(["--cache-dir", d], tmp)
    check("split exit 0", r.returncode == 0, r.stderr)
    check("split skips bad file", "skip" in r.stdout, r.stdout)
    check("split patches both files",
          r.stdout.count("PATCHED") == 2, r.stdout)


def test_dry_run_and_list(tmp):
    d = cache_dir(tmp)
    p = os.path.join(d, "dyld_shared_cache_arm64")
    make_cache(p, [(0x189000000, 0x100000, 0x4000),
                   (0x19C500000, 0x100000, 0x104000)],
               {V1: STP, V2: STP})
    before = open(p, "rb").read()
    r = run(["--cache-dir", d, "--dry-run"], tmp)
    check("dry-run exit 0", r.returncode == 0, r.stderr)
    check("dry-run writes nothing",
          open(p, "rb").read() == before)
    check("dry-run names the patch", "would patch" in r.stdout,
          r.stdout)
    r = run(["--cache-dir", d, "--list"], tmp)
    check("list exit 0", r.returncode == 0, r.stderr)
    check("list writes nothing",
          open(p, "rb").read() == before)
    check("list names both vaddrs",
          "0x189089614" in r.stdout and "0x19c57c430" in r.stdout,
          r.stdout)
    check("list says patchable", "patchable" in r.stdout, r.stdout)


def test_refusal_and_missing_vaddr(tmp):
    d = cache_dir(tmp)
    make_cache(os.path.join(d, "dyld_shared_cache_arm64"),
               [(0x189000000, 0x100000, 0x4000),
                (0x19C500000, 0x100000, 0x104000)],
               {V1: 0x12345678, V2: STP})
    p = os.path.join(d, "dyld_shared_cache_arm64")
    before = open(p, "rb").read()
    r = run(["--cache-dir", d], tmp)
    check("bad prologue exit 1", r.returncode == 1, r.stderr)
    check("bad prologue names it", "not a known prologue" in r.stderr,
          r.stderr)
    check("bad prologue writes nothing",
          open(p, "rb").read() == before)
    d2 = cache_dir(tmp, "cache2")
    make_cache(os.path.join(d2, "dyld_shared_cache_arm64"),
               [(0x189000000, 0x100000, 0x4000)], {V1: STP})
    r = run(["--cache-dir", d2], tmp)
    check("vaddr not covered exit 1", r.returncode == 1, r.stderr)
    check("vaddr not covered names it",
          "no cache mapping covers" in r.stderr, r.stderr)


def test_root_and_input_errors(tmp):
    root = os.path.join(tmp, "root")
    d = os.path.join(root, "System", "Library", "Caches",
                     "com.apple.dyld")
    os.makedirs(d)
    make_cache(os.path.join(d, "dyld_shared_cache_arm64"),
               [(0x189000000, 0x100000, 0x4000),
                (0x19C500000, 0x100000, 0x104000)],
               {V1: STP, V2: STP})
    r = run(["--root", root], tmp)
    check("root mode exit 0", r.returncode == 0, r.stderr)
    check("root mode patches",
          r.stdout.count("PATCHED") == 2, r.stdout)
    r = run(["--cache-dir", os.path.join(tmp, "nope")], tmp)
    check("missing cache dir exit 2", r.returncode == 2, r.stderr)
    empty = cache_dir(tmp, "empty")
    r = run(["--cache-dir", empty], tmp)
    check("no cache files exit 2", r.returncode == 2, r.stderr)
    r = run(["--image", os.path.join(tmp, "nope.img")], tmp)
    check("missing image exit 2", r.returncode == 2, r.stderr)
    r = run(["--cache-dir", d, "--vaddr", "bogus"], tmp)
    check("bad vaddr exit 2", r.returncode == 2, r.stderr)


def test_extra_vaddr(tmp):
    d = cache_dir(tmp)
    v3 = 0x189090000
    make_cache(os.path.join(d, "dyld_shared_cache_arm64"),
               [(0x189000000, 0x100000, 0x4000),
                (0x19C500000, 0x100000, 0x104000)],
               {V1: STP, V2: STP, v3: PACIBSP})
    r = run(["--cache-dir", d, "--vaddr", hex(v3)], tmp)
    check("extra vaddr exit 0", r.returncode == 0, r.stderr)
    check("extra vaddr patched",
          r.stdout.count("PATCHED") == 3, r.stdout)


def main():
    tests = [test_happy_and_rerun, test_subcache_split_and_skip,
             test_dry_run_and_list, test_refusal_and_missing_vaddr,
             test_root_and_input_errors, test_extra_vaddr]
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
