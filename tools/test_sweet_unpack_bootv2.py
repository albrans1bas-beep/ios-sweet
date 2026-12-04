#!/usr/bin/env python3
"""Tests for tools/unpack_bootv2.py. Builds fake Android boot images
(header v0/v1/v2, page-aligned parts) and runs the tool as a
subprocess. Run: python3 test_sweet_unpack_bootv2.py"""
import os
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "unpack_bootv2.py")

CHECKS = 0


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def run(args, cwd):
    return subprocess.run([sys.executable, TOOL] + args, encoding='utf-8', errors='replace', cwd=cwd,
                          capture_output=True, text=True, timeout=60)


def make_boot(path, ver=0, page_size=2048, kernel=b"K" * 100,
              ramdisk=b"R" * 50, second=b"", name=b"sweet",
              cmdline=b"console=tty0", extra_cmdline=b"",
              recovery_dtbo=b"", dtb=b"", kernel_addr=0x80008000,
              ramdisk_addr=0x81000000, second_addr=0x82000000,
              tags_addr=0x80000100, os_version=0x00010000,
              header_size=None):
    """A well-formed boot image: one header page, then each part padded
    to page_size in kernel / ramdisk / second / recovery_dtbo / dtb order."""
    if header_size is None:
        header_size = 1660 if ver >= 2 else 1648
    hdr = bytearray()
    hdr += b"ANDROID!"
    hdr += struct.pack("<10I", len(kernel), kernel_addr, len(ramdisk),
                       ramdisk_addr, len(second), second_addr, tags_addr,
                       page_size, ver, os_version)
    hdr += name.ljust(16, b"\0")[:16]
    hdr += cmdline.ljust(512, b"\0")[:512]
    hdr += b"\0" * 32  # id
    hdr += extra_cmdline.ljust(1024, b"\0")[:1024]
    assert len(hdr) == 1632, len(hdr)
    if ver >= 1:
        hdr += struct.pack("<IQI", len(recovery_dtbo), 0, header_size)
    if ver >= 2:
        hdr += struct.pack("<IQ", len(dtb), 0x83000000)
    hdr += b"\0" * (page_size - len(hdr))
    body = bytes(hdr)
    parts = [kernel, ramdisk, second]
    if ver >= 1:
        parts.append(recovery_dtbo)
    if ver >= 2:
        parts.append(dtb)
    for part in parts:
        body += part
        body += b"\0" * ((-len(part)) % page_size)
    open(path, "wb").write(body)
    return body


def read_header(outdir):
    info = {}
    for line in open(os.path.join(outdir, "header.txt"),
                     encoding='utf-8', errors='replace'):
        k, _, v = line.rstrip("\n").partition(": ")
        info[k] = v
    return info


def test_v0(tmp):
    img = os.path.join(tmp, "boot.img")
    out = os.path.join(tmp, "out")
    make_boot(img)
    r = run([img, out], tmp)
    check("v0 exit 0", r.returncode == 0, r.stderr)
    check("v0 kernel byte-identical",
          open(os.path.join(out, "kernel"), "rb").read() == b"K" * 100)
    check("v0 ramdisk byte-identical",
          open(os.path.join(out, "ramdisk"), "rb").read() == b"R" * 50)
    check("v0 empty second has no file",
          not os.path.exists(os.path.join(out, "second")))
    info = read_header(out)
    check("v0 header kernel_size", info["kernel_size"] == "100", str(info))
    check("v0 header kernel_addr", info["kernel_addr"] == "0x80008000",
          str(info))
    check("v0 header version", info["header_version"] == "0", str(info))
    check("v0 header name", info["name"] == "sweet", str(info))
    check("v0 header cmdline", info["cmdline"] == "console=tty0", str(info))
    check("v0 kernel_offset is one page", info["kernel_offset"] == "2048",
          str(info))
    check("v0 ramdisk_offset", info["ramdisk_offset"] == "4096", str(info))
    check("v0 second_offset recorded", info["second_offset"] == "6144",
          str(info))
    check("v0 no dtb keys", "dtb_addr" not in info and "dtb_offset" not in info,
          str(info))


def test_v1(tmp):
    img = os.path.join(tmp, "boot.img")
    out = os.path.join(tmp, "out")
    make_boot(img, ver=1, recovery_dtbo=b"D" * 30)
    r = run([img, out], tmp)
    check("v1 exit 0", r.returncode == 0, r.stderr)
    check("v1 recovery_dtbo byte-identical",
          open(os.path.join(out, "recovery_dtbo"), "rb").read() == b"D" * 30)
    info = read_header(out)
    check("v1 header version", info["header_version"] == "1", str(info))
    check("v1 header_size", info["header_size"] == "1648", str(info))
    check("v1 recovery_dtbo_offset", info["recovery_dtbo_offset"] == "6144",
          str(info))


def test_v2(tmp):
    img = os.path.join(tmp, "boot.img")
    out = os.path.join(tmp, "out")
    make_boot(img, ver=2, recovery_dtbo=b"D" * 30, dtb=b"T" * 40)
    r = run([img, out], tmp)
    check("v2 exit 0", r.returncode == 0, r.stderr)
    check("v2 dtb byte-identical",
          open(os.path.join(out, "dtb"), "rb").read() == b"T" * 40)
    info = read_header(out)
    check("v2 header version", info["header_version"] == "2", str(info))
    check("v2 header_size", info["header_size"] == "1660", str(info))
    check("v2 dtb_addr", info["dtb_addr"] == "0x83000000", str(info))
    check("v2 dtb_offset", info["dtb_offset"] == "8192", str(info))


def test_cmdline_extra(tmp):
    img = os.path.join(tmp, "boot.img")
    out = os.path.join(tmp, "out")
    make_boot(img, cmdline=b"console=tty0",
              extra_cmdline=b" androidboot.foo=1")
    r = run([img, out], tmp)
    check("extra cmdline exit 0", r.returncode == 0, r.stderr)
    info = read_header(out)
    check("extra cmdline joined",
          info["cmdline"] == "console=tty0 androidboot.foo=1", str(info))


def test_empty_ramdisk(tmp):
    img = os.path.join(tmp, "boot.img")
    out = os.path.join(tmp, "out")
    make_boot(img, ramdisk=b"", second=b"S" * 10)
    r = run([img, out], tmp)
    check("empty ramdisk exit 0", r.returncode == 0, r.stderr)
    check("empty ramdisk has no file",
          not os.path.exists(os.path.join(out, "ramdisk")))
    info = read_header(out)
    check("empty ramdisk offset recorded",
          info["ramdisk_offset"] == "4096", str(info))
    check("second follows with no gap", info["second_offset"] == "4096",
          str(info))
    check("second byte-identical",
          open(os.path.join(out, "second"), "rb").read() == b"S" * 10)


def test_rerun(tmp):
    img = os.path.join(tmp, "boot.img")
    out = os.path.join(tmp, "out")
    make_boot(img, kernel=b"K" * 100)
    r = run([img, out], tmp)
    check("rerun first exit 0", r.returncode == 0, r.stderr)
    make_boot(img, kernel=b"N" * 100)
    r = run([img, out], tmp)
    check("rerun exit 0", r.returncode == 0, r.stderr)
    check("rerun overwrites kernel",
          open(os.path.join(out, "kernel"), "rb").read() == b"N" * 100)


def test_usage(tmp):
    r = run([], tmp)
    check("no args exit 2", r.returncode == 2, r.stderr)
    check("no args one line, no traceback",
          r.stderr.count("\n") == 1 and "Traceback" not in r.stderr
          and "usage" in r.stderr, r.stderr)
    r = run(["only-one"], tmp)
    check("one arg exit 2", r.returncode == 2, r.stderr)


def test_input_errors(tmp):
    img = os.path.join(tmp, "boot.img")
    out = os.path.join(tmp, "out")
    r = run([os.path.join(tmp, "missing.img"), out], tmp)
    check("missing file exit 2", r.returncode == 2, r.stderr)
    check("missing file one line, no traceback",
          r.stderr.count("\n") == 1 and "Traceback" not in r.stderr, r.stderr)
    bad = os.path.join(tmp, "bad.img")
    open(bad, "wb").write(b"NOTANDROID" + b"\0" * 2048)
    r = run([bad, out], tmp)
    check("bad magic exit 2", r.returncode == 2, r.stderr)
    check("bad magic one line, no traceback",
          r.stderr.count("\n") == 1 and "Traceback" not in r.stderr, r.stderr)
    short = os.path.join(tmp, "short.img")
    open(short, "wb").write(b"ANDROID!" + b"\0" * 12)
    r = run([short, out], tmp)
    check("short header exit 2", r.returncode == 2, r.stderr)
    check("short header one line, no traceback",
          r.stderr.count("\n") == 1 and "Traceback" not in r.stderr, r.stderr)
    v1short = os.path.join(tmp, "v1short.img")
    body = make_boot(v1short, ver=1)
    open(v1short, "wb").write(body[:1640])
    r = run([v1short, out], tmp)
    check("v1 short header exit 2", r.returncode == 2, r.stderr)
    ps0 = os.path.join(tmp, "ps0.img")
    body = bytearray(make_boot(ps0))
    struct.pack_into("<I", body, 36, 0)  # page_size field
    open(ps0, "wb").write(bytes(body))
    r = run([ps0, out], tmp)
    check("page_size 0 exit 2", r.returncode == 2, r.stderr)
    trunc = os.path.join(tmp, "trunc.img")
    body = make_boot(trunc)
    open(trunc, "wb").write(body[:2050])  # kernel ends at 2148
    r = run([trunc, out], tmp)
    check("truncated kernel exit 2", r.returncode == 2, r.stderr)
    check("truncated kernel writes nothing",
          not os.path.exists(out), str(os.listdir(tmp)))


def test_bad_name_bytes(tmp):
    img = os.path.join(tmp, "boot.img")
    out = os.path.join(tmp, "out")
    make_boot(img, name=b"\xff\xfe")
    r = run([img, out], tmp)
    check("non-utf8 name exit 0", r.returncode == 0, r.stderr)
    check("non-utf8 name header written",
          os.path.isfile(os.path.join(out, "header.txt")))
    # The replacement characters survive the round trip instead of
    # dying on a cp1252 console: the file is UTF-8, not locale text.
    info = read_header(out)
    check("non-utf8 name survives as replacement chars",
          info.get("name") == "\ufffd\ufffd", str(info.get("name")))


def main():
    tests = [test_v0, test_v1, test_v2, test_cmdline_extra,
             test_empty_ramdisk, test_rerun, test_usage,
             test_input_errors, test_bad_name_bytes]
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
