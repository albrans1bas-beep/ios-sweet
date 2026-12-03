#!/usr/bin/env python3
"""Tests for tools/sweet-idl.py — the S2 mixed-mode stub generator.

Runs the generator as a subprocess against the committed sample IDL
(tools/sweet-idl-sample.idl, the S2 first-three libraries) and against
small throwaway IDLs, and proves the output is not just well-formed:
regenerating the sample must reproduce the committed
tools/sweet-stubs.c byte-for-byte, and the generated stubs must
compile and run — a driver calls sweet_stub_sin / sweet_stub_crc32 /
sweet_stub_compress through a fake flat guest memory and gets
bit-identical answers to the host libm / zlib.

The compile/link checks need a C compiler and the system libm/zlib
headers (host-tools.yml installs zlib1g-dev; gcc is preinstalled on
ubuntu-latest). If no compiler is found the compile checks are
skipped with a note, so the suite still runs on hosts without one.

Run: python3 tools/test_sweet_idl.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "sweet-idl.py")
SAMPLE = os.path.join(HERE, "sweet-idl-sample.idl")
COMMITTED = os.path.join(HERE, "sweet-stubs.c")
CC = shutil.which("cc") or shutil.which("gcc")

CHECKS = 0

# Minimal stand-in for the fork's sweet-stub.h (the real header lives
# in ios-sweet-qemu). Flat fake guest memory: a guest pointer is an
# offset into a byte buffer, so the driver can check the marshalling
# moves bytes exactly where they belong.
FAKE_STUB_H = """\
#ifndef SWEET_STUB_TEST_H
#define SWEET_STUB_TEST_H
#include <stddef.h>
#include <stdint.h>
#include <string.h>
typedef uintptr_t guest_ptr_t;
typedef struct SweetMem { uint8_t *base; size_t size; } SweetMem;
typedef int sweet_fenv_t;
static inline void *sweet_guest_to_host(SweetMem *mem, guest_ptr_t p)
{ return mem->base + p; }
static inline int sweet_guest_check_range(SweetMem *mem, guest_ptr_t p,
                                          size_t len)
{ return p + len <= mem->size; }
static inline void sweet_guest_read(SweetMem *mem, guest_ptr_t p, void *dst,
                                    size_t len)
{ memcpy(dst, mem->base + p, len); }
static inline void sweet_guest_write(SweetMem *mem, guest_ptr_t p,
                                     const void *src, size_t len)
{ memcpy(mem->base + p, src, len); }
static inline int sweet_errno_save(void) { return 0; }
static inline void sweet_errno_restore(int saved) { (void)saved; }
static inline void sweet_fenv_save(sweet_fenv_t *env) { (void)env; }
static inline void sweet_fenv_restore(sweet_fenv_t *env) { (void)env; }
typedef void (*SweetStubFn)(void);
typedef struct SweetStubEntry {
    const char *name;
    const char *lib;
    SweetStubFn fn;
} SweetStubEntry;
#endif
"""

# The CommonCrypto include is guarded in the generated code; a fake
# header is enough for the -c check (no definitions needed).
FAKE_COMMONDIGEST_H = """\
unsigned char *CC_SHA256(const unsigned char *d, unsigned int n,
                         unsigned char *md);
unsigned char *CC_MD5(const unsigned char *d, unsigned int n,
                       unsigned char *md);
"""

DRIVER_C = """\
#include <stdio.h>
#include <string.h>
#include "sweet-stub.h"
double sweet_stub_sin(SweetMem *mem, double x);
double sweet_stub_cos(SweetMem *mem, double x);
unsigned long sweet_stub_crc32(SweetMem *mem, unsigned long crc,
                               guest_ptr_t buf, unsigned int len);
int sweet_stub_compress(SweetMem *mem, guest_ptr_t dest,
                        guest_ptr_t dest_len, guest_ptr_t src,
                        unsigned long src_len);
int sweet_stub_uncompress(SweetMem *mem, guest_ptr_t dest,
                          guest_ptr_t dest_len, guest_ptr_t src,
                          unsigned long src_len);
int main(void) {
    static uint8_t backing[1024];
    SweetMem mem = { backing, sizeof backing };
    const char *plain = "sweet-idl marshalling check 123456789";
    size_t plain_len = strlen(plain) + 1;
    double s = sweet_stub_sin(&mem, 0.5);
    double c = sweet_stub_cos(&mem, 0.5);
    if (s != 0.47942553860420301 || c != 0.87758256189037276) return 1;
    memcpy(backing, "123456789", 9);
    if (sweet_stub_crc32(&mem, 0, 0, 9) != 3421780262UL) return 2;
    /* compress: guest src at 0, guest dest at 128, capacity at 256. */
    memcpy(backing, plain, plain_len);
    unsigned long cap = 200;
    memcpy(backing + 256, &cap, sizeof cap);
    if (sweet_stub_compress(&mem, 128, 256, 0, plain_len) != 0) return 3;
    unsigned long used = 0;
    memcpy(&used, backing + 256, sizeof used);
    if (used == 0 || used >= cap) return 4;
    /* uncompress back into 512 and compare byte-for-byte. */
    unsigned long out_cap = 200;
    memcpy(backing + 768, &out_cap, sizeof out_cap);
    if (sweet_stub_uncompress(&mem, 512, 768, 128, used) != 0) return 5;
    unsigned long out_len = 0;
    memcpy(&out_len, backing + 768, sizeof out_len);
    if (out_len != plain_len) return 6;
    if (memcmp(backing + 512, plain, plain_len) != 0) return 7;
    puts("DRIVER OK");
    return 0;
}
"""


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def run(args, cwd):
    return subprocess.run([sys.executable, TOOL] + args, cwd=cwd,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)


def run_cc(args, cwd):
    return subprocess.run([CC] + args, cwd=cwd,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)


def write_idl(tmp, name, text):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def expect_idl_error(name, idl_text, exit_code=2):
    with tempfile.TemporaryDirectory() as tmp:
        path = write_idl(tmp, "bad.idl", idl_text)
        r = run([path, "--check"], tmp)
        check(name, r.returncode == exit_code,
              "exit %d, stderr %r" % (r.returncode, r.stderr))
        check(name + " names the problem", r.stderr.strip() != "",
              r.stdout)


def test_check_and_list(tmp):
    r = run([SAMPLE, "--check"], tmp)
    check("check exit 0", r.returncode == 0, r.stderr)
    check("check counts 9 functions in 3 libraries",
          "9 function(s) in 3 librar(ies)" in r.stdout, r.stdout)
    r = run([SAMPLE, "--list"], tmp)
    check("list exit 0", r.returncode == 0, r.stderr)
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    check("list has 9 lines", len(lines) == 9, r.stdout)
    check("list first is libm sin", lines[0].startswith("libm: double sin"),
          lines[0] if lines else "")
    check("list last is commoncrypto CC_MD5",
          lines[-1].startswith("commoncrypto: ptr CC_MD5"),
          lines[-1] if lines else "")
    check("list covers all three libs",
          any(ln.startswith("zlib:") for ln in lines)
          and any(ln.startswith("commoncrypto:") for ln in lines),
          r.stdout)


def test_regenerate_matches_committed(tmp):
    # The header names the IDL by its bare filename, whatever path
    # spelling the caller used — so generating from the absolute path
    # or from a subdirectory must reproduce the committed stubs
    # byte-for-byte. This is the sweet-idl.yml failure mode: that
    # workflow runs from the repo root as tools/sweet-idl-sample.idl,
    # and the old generator embedded the full spelling in the header,
    # so the diff step failed on the first line even though the stubs
    # themselves were identical.
    out = os.path.join(tmp, "stubs.c")
    r = run([SAMPLE, "-o", out], tmp)
    check("generate exit 0", r.returncode == 0, r.stderr)
    with open(out, encoding="utf-8") as f:
        generated = f.read()
    with open(COMMITTED, encoding="utf-8") as f:
        committed = f.read()
    check("regenerated sample reproduces committed sweet-stubs.c",
          generated == committed,
          "regenerated %d bytes, committed %d bytes"
          % (len(generated), len(committed)))
    sub = os.path.join(tmp, "sub")
    os.makedirs(sub, exist_ok=True)
    shutil.copy(SAMPLE, os.path.join(sub, "sweet-idl-sample.idl"))
    out2 = os.path.join(tmp, "stubs-sub.c")
    r = run([os.path.join("sub", "sweet-idl-sample.idl"), "-o", out2], tmp)
    check("generate via subdirectory path exit 0", r.returncode == 0,
          r.stderr)
    with open(out2, encoding="utf-8") as f:
        generated2 = f.read()
    check("subdirectory spelling reproduces committed sweet-stubs.c",
          generated2 == committed,
          "regenerated %d bytes, committed %d bytes"
          % (len(generated2), len(committed)))


def test_generated_content(tmp):
    out = os.path.join(tmp, "stubs.c")
    r = run([SAMPLE, "-o", out], tmp)
    check("generate for content exit 0", r.returncode == 0, r.stderr)
    with open(out, encoding="utf-8") as f:
        text = f.read()
    check("generated includes math.h", '#include <math.h>' in text)
    check("generated includes zlib.h", '#include <zlib.h>' in text)
    check("generated guards CommonCrypto",
          '#ifdef SWEET_HAVE_COMMONCRYPTO' in text
          and '#include <CommonCrypto/CommonDigest.h>' in text)
    for fn in ("sin", "cos", "sqrt", "pow", "compress", "uncompress",
               "crc32", "CC_SHA256", "CC_MD5"):
        check("generated has stub " + fn,
              ("sweet_stub_%s(" % fn) in text)
    for fn, lib in (("sin", "libm"), ("compress", "zlib"),
                    ("CC_SHA256", "commoncrypto")):
        check("registry maps %s to %s" % (fn, lib),
              ('{ "%s", "%s", (SweetStubFn)sweet_stub_%s }' % (fn, lib, fn))
              in text)
    check("generated saves errno and fenv around the host call",
          "sweet_errno_save()" in text and "sweet_fenv_save(" in text
          and "sweet_fenv_restore(" in text
          and "sweet_errno_restore(" in text)
    check("generated range-checks guest buffers",
          "sweet_guest_check_range(mem, dest, (size_t)" in text)
    check("generated writes back out_scalar dest_len",
          "sweet_guest_write(mem, dest_len, &h_dest_len, sizeof h_dest_len)"
          in text)
    check("generated ptr return hands the guest md address back",
          "return md;" in text)


def test_generated_compiles(tmp):
    if not CC:
        print("skip - no C compiler found, compile checks skipped")
        return
    with open(os.path.join(tmp, "sweet-stub.h"), "w") as f:
        f.write(FAKE_STUB_H)
    os.makedirs(os.path.join(tmp, "CommonCrypto"))
    with open(os.path.join(tmp, "CommonCrypto", "CommonDigest.h"), "w") as f:
        f.write(FAKE_COMMONDIGEST_H)
    gen = os.path.join(tmp, "stubs.c")
    r = run([SAMPLE, "-o", gen], tmp)
    check("generate for compile exit 0", r.returncode == 0, r.stderr)
    obj = os.path.join(tmp, "stubs.o")
    r = run_cc(["-c", "-I" + tmp, gen, "-o", obj], tmp)
    check("generated stubs compile", r.returncode == 0, r.stderr)
    obj_g = os.path.join(tmp, "stubs-guarded.o")
    r = run_cc(["-c", "-I" + tmp, "-DSWEET_HAVE_COMMONCRYPTO",
                gen, "-o", obj_g], tmp)
    check("generated stubs compile with CommonCrypto guard on",
          r.returncode == 0, r.stderr)
    # Link a driver against the unguarded build and run it: the
    # stubs must return bit-identical answers to host libm/zlib.
    drv_c = os.path.join(tmp, "driver.c")
    with open(drv_c, "w") as f:
        f.write(DRIVER_C)
    drv = os.path.join(tmp, "driver")
    r = run_cc(["-I" + tmp, drv_c, obj, "-lm", "-lz", "-o", drv], tmp)
    check("driver links against generated stubs",
          r.returncode == 0, r.stderr)
    r = subprocess.run([drv], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    check("driver runs: sin/cos/crc32/compress round-trip identical",
          r.returncode == 0 and "DRIVER OK" in r.stdout,
          "exit %d stdout %r stderr %r"
          % (r.returncode, r.stdout, r.stderr))


def test_edge_cases(tmp):
    idl = """\
lib edge header <math.h>
func void tick(void)
func ptr ident(ptr p)
func double twice(double x)
func int sum(in_scalar<int> n, int m)
func int copy(buf[inout,8] data)
func int fixed(buf[in,4] data)
"""
    path = write_idl(tmp, "edge.idl", idl)
    r = run([path, "--check"], tmp)
    check("edge IDL checks", r.returncode == 0, r.stderr)
    out = os.path.join(tmp, "edge.c")
    r = run([path, "-o", out], tmp)
    check("edge IDL generates", r.returncode == 0, r.stderr)
    with open(out, encoding="utf-8") as f:
        text = f.read()
    check("void stub has no return value",
          "void sweet_stub_tick(SweetMem *mem)" in text)
    check("ptr arg translated through the mapping",
          "sweet_guest_to_host(mem, p)" in text)
    check("in_scalar read before the call",
          "sweet_guest_read(mem, n, &h_n, sizeof h_n)" in text)
    check("inout buffer gets a host pointer",
          "uint8_t *h_data = sweet_guest_to_host(mem, data);" in text)
    check("literal buf length range-checked",
          "sweet_guest_check_range(mem, data, (size_t)4)" in text)
    # A lib line with no header at all is legal.
    path2 = write_idl(tmp, "bare.idl",
                      "lib bare\nfunc int one(void)\n")
    r = run([path2, "--check"], tmp)
    check("lib without header checks", r.returncode == 0, r.stderr)


def test_errors():
    expect_idl_error(
        "func before any lib rejected",
        "func double sin(double x)\n")
    expect_idl_error(
        "duplicate function rejected",
        "lib a\nfunc double sin(double x)\nfunc double sin(double x)\n")
    expect_idl_error(
        "function-pointer argument rejected",
        "lib a\nfunc int cb(int (*f)(int))\n")
    expect_idl_error(
        "raw pointer argument rejected",
        "lib a\nfunc int f(char *s)\n")
    expect_idl_error(
        "struct-by-value argument rejected",
        "lib a\nfunc int f(struct Foo s)\n")
    expect_idl_error(
        "struct-by-value return rejected",
        "lib a\nfunc struct Foo f(void)\n")
    expect_idl_error(
        "unknown type rejected",
        "lib a\nfunc double f(weird_t x)\n")
    expect_idl_error(
        "unknown return type rejected",
        "lib a\nfunc weird_t f(void)\n")
    expect_idl_error(
        "buf length naming a missing arg rejected",
        "lib a\nfunc int f(buf[in,missing] data, int n)\n")
    expect_idl_error(
        "buf length as a double scalar rejected",
        "lib a\nfunc int f(buf[in,len] data, double len)\n")
    expect_idl_error(
        "buf length as a pointer arg rejected",
        "lib a\nfunc int f(buf[in,len] data, ptr len)\n")
    expect_idl_error(
        "IDL with no functions rejected",
        "lib a header <math.h>\n# only a comment after this\n")
    expect_idl_error(
        "bad buf direction rejected",
        "lib a\nfunc int f(buf[sideways,4] data)\n")
    expect_idl_error(
        "unparseable line rejected",
        "lib a\nthis is not IDL\n")
    with tempfile.TemporaryDirectory() as tmp:
        r = run([os.path.join(tmp, "does-not-exist.idl"), "--check"], tmp)
        check("missing IDL file exits 1", r.returncode == 1,
              "exit %d" % r.returncode)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        test_check_and_list(tmp)
        test_regenerate_matches_committed(tmp)
        test_generated_content(tmp)
        test_generated_compiles(tmp)
        test_edge_cases(tmp)
    test_errors()
    print("%d checks passed" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
