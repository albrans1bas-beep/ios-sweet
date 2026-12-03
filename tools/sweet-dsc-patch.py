#!/usr/bin/env python3
"""Patch the two stubbed functions in the iOS dyld shared cache.

The CI rootfs.yml step "Patch UIKitCore complex bounding path in DSC"
used to be inline Python; this is that step as a standalone tool, so
the IPSW wizard (docs/IPSW-WIZARD.md, path A step 5) can run it on
the user's machine and the wizard no longer reports "no tool yet"
for the DSC step.

Both patches overwrite the target with `mov w0,#0; ret`, so the
function returns 0 immediately:

* 0x189089614 -[UIScreen _boundingPathUtilities] (pre-notch path) --
  the complex bounding path that hangs the 750x1334 panel.
* 0x19c57c430 libMobileGestalt's helper-answer waiter -- the frame
  that sits directly on _dispatch_sema4_wait while SpringBoard, lsd
  and friends block ~19 minutes for a reply the MobileGestaltHelper
  never sends. Stubbing it makes the wait return "no answer"
  immediately, so MG falls back to the local answers it already
  returns today (NULL).

The tool scans every dyld_shared_cache_arm64* file in the cache
directory (iOS 16 splits the cache: dyld_shared_cache_arm64 is a
393 KB stub and the real images live in the subcaches .01, .02, ...),
finds the mapping covering each vaddr from the dyld_v1 header, and
only writes when the first word looks like a standard arm64
prologue -- a stp (0xa9800000 mask) or pacibsp (0xd503237f) -- or the
spot is already patched. Anything else is refused, never guessed.

Usage:
    sweet-dsc-patch.py --image rootfs.img
    sweet-dsc-patch.py --root /mnt/iosroot
    sweet-dsc-patch.py --cache-dir DIR [--dry-run] [--list]
                       [--vaddr 0x...]

--image mounts the HFS+ image itself (fsck, then sudo mount -t
hfsplus -o loop,force, patch, unmount), exactly like CI. --root
patches an already-mounted root, --cache-dir patches a cache
directory directly (no mount, the form the tests use).

Exit codes: 0 patched (or already patched / dry-run clean), 1 a
patch was refused (unknown prologue, or no cache mapping covers a
vaddr), 2 input error (no such image/root/cache dir, not a dyld
cache, mount failed).
"""
import argparse
import glob
import os
import shutil
import struct
import subprocess
import sys
import tempfile

# CI-verbatim: the two vaddrs rootfs.yml patches.
DEFAULT_VADDRS = (0x189089614, 0x19c57c430)
PATCH = struct.pack("<II", 0x52800000, 0xD65F03C0)  # mov w0,#0 ; ret
CACHE_GLOB = "dyld_shared_cache_arm64*"
CACHE_SUBDIR = os.path.join("System", "Library", "Caches",
                            "com.apple.dyld")


def is_prologue(word):
    """CI-verbatim prologue check: stp, or pacibsp."""
    return (word & 0xFFC00000) == 0xA9800000 or word == 0xD503237F


def is_patched(word):
    """First word already the patch (either half is enough, per CI)."""
    return word in (0x52800000, 0xD65F03C0)


def open_caches(cache_dir):
    """Open every dyld_v1 cache file in the directory.

    Returns [(path, file, header)] for files whose first 7 bytes are
    b'dyld_v1'; anything else is skipped with a note, like CI.
    Raises ValueError if the directory does not exist.
    """
    if not os.path.isdir(cache_dir):
        raise ValueError("no such cache directory: %s" % cache_dir)
    files = []
    for path in sorted(glob.glob(os.path.join(cache_dir, CACHE_GLOB))):
        try:
            f = open(path, "r+b")
        except IsADirectoryError:
            continue
        hdr = f.read(0x4000)
        if len(hdr) < 0x1A0 or hdr[:7] != b"dyld_v1":
            print("skip %s %r" % (path, hdr[:16]))
            f.close()
            continue
        files.append((path, f, hdr))
    return files


def find_offset(files, vaddr):
    """Return (path, file, file_offset) for the mapping covering vaddr.

    Raises LookupError when no cache mapping covers the vaddr.
    """
    for path, f, hdr in files:
        mapping_offset, mapping_count = struct.unpack_from("<II", hdr, 16)
        f.seek(0, 2)
        fsize = f.tell()
        for i in range(mapping_count):
            vm, sz = struct.unpack_from("<QQ", hdr,
                                        mapping_offset + i * 32)
            fo = struct.unpack_from("<I", hdr,
                                    mapping_offset + i * 32 + 16)[0]
            if sz > 0 and fo + sz <= fsize and vm <= vaddr < vm + sz:
                return (path, f, fsize, fo + (vaddr - vm))
    raise LookupError("no cache mapping covers %#x" % vaddr)


def patch_one(files, vaddr, mode="patch"):
    """Patch one vaddr. mode is 'patch', 'dry-run' or 'list'.
    Returns (status, detail) where status is 'patched', 'already',
    'listed' or 'refused'."""
    path, f, fsize, foff = find_offset(files, vaddr)
    if foff + 8 > fsize:
        return ("refused", "%#x: patch outside cache file %s"
                % (vaddr, path))
    f.seek(foff)
    old = f.read(8)
    word = struct.unpack("<I", old[:4])[0]
    print("%#x -> %s @ %#x old %s" % (vaddr, path, foff, old.hex()))
    if mode == "list":
        if is_patched(word):
            print("  already patched")
        elif is_prologue(word):
            print("  patchable (known prologue)")
        else:
            print("  NOT patchable (unknown prologue %#x)" % word)
        return ("listed", "")
    if is_patched(word):
        print("  already patched")
        return ("already", "")
    if not is_prologue(word):
        return ("refused",
                "%#x: first word %#x is not a known prologue; refusing"
                % (vaddr, word))
    if mode == "dry-run":
        print("  would patch -> mov w0,#0; ret")
        return ("patched", "")
    f.seek(foff)
    f.write(PATCH)
    f.seek(foff)
    if f.read(8) != PATCH:
        return ("refused", "%#x: verify read-back failed" % vaddr)
    print("  PATCHED -> mov w0,#0; ret")
    return ("patched", "")


def patch_cache_dir(cache_dir, vaddrs, mode="patch"):
    """Patch every vaddr in a cache directory. Returns 0, 1 or 2."""
    try:
        files = open_caches(cache_dir)
    except ValueError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    if not files:
        print("error: no dyld cache files in %s" % cache_dir,
              file=sys.stderr)
        return 2
    try:
        for vaddr in vaddrs:
            try:
                status, detail = patch_one(files, vaddr, mode)
            except LookupError as e:
                print("error: %s" % e, file=sys.stderr)
                return 1
            if status == "refused":
                print("error: %s" % detail, file=sys.stderr)
                return 1
    finally:
        for _, f, _ in files:
            f.close()
    return 0


def run_cmd(argv):
    r = subprocess.run(argv, encoding='utf-8', errors='replace', capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def patch_image(image, vaddrs, mode="patch"):
    """CI-verbatim image flow: fsck, mount, patch, unmount.

    Needs sudo + loop mounts + hfsplus (the WSL2 prerequisites the
    wizard checks first). The fsck pass is best-effort, like CI.
    """
    if not os.path.isfile(image):
        print("error: no such image: %s" % image, file=sys.stderr)
        return 2
    if shutil.which("sudo") is None:
        print("error: sudo is required to mount the image",
              file=sys.stderr)
        return 2
    rc, out = run_cmd(["sudo", "fsck.hfsplus", "-fy", image])
    print(out.rstrip())
    mount = tempfile.mkdtemp(prefix="sweet-dsc-")
    rc, out = run_cmd(["sudo", "mount", "-t", "hfsplus", "-o",
                       "loop,force", image, mount])
    print(out.rstrip())
    if rc != 0:
        shutil.rmtree(mount, ignore_errors=True)
        print("error: mount failed for %s (need loop mounts + "
              "hfsplus; see docs/TROUBLESHOOTING.md)" % image,
              file=sys.stderr)
        return 2
    try:
        return patch_cache_dir(os.path.join(mount, CACHE_SUBDIR),
                               vaddrs, mode)
    finally:
        rc, out = run_cmd(["sudo", "umount", mount])
        if out.strip():
            print(out.rstrip())
        shutil.rmtree(mount, ignore_errors=True)


def parse_vaddr(text):
    try:
        return int(text, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "not a vaddr: %r (use 0x...)" % text)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Patch the two stubbed functions (UIScreen "
                    "bounding path, MobileGestalt waiter) in the iOS "
                    "dyld shared cache.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--image", help="HFS+ rootfs image to mount and "
                     "patch (needs sudo + loop + hfsplus)")
    src.add_argument("--root", help="already-mounted iOS root "
                     "(cache dir is System/Library/Caches/"
                     "com.apple.dyld under it)")
    src.add_argument("--cache-dir", help="dyld cache directory to "
                     "patch directly (no mount)")
    ap.add_argument("--vaddr", type=parse_vaddr, action="append",
                    default=[], metavar="0x...",
                    help="extra vaddr to patch (repeatable; the two "
                         "known vaddrs are always patched)")
    ap.add_argument("--dry-run", action="store_true",
                    help="check prologues and report what would be "
                         "patched, write nothing")
    ap.add_argument("--list", action="store_true",
                    help="print each vaddr and where it lives in the "
                         "cache files, patch nothing")
    args = ap.parse_args(argv)

    vaddrs = list(DEFAULT_VADDRS) + args.vaddr
    mode = "list" if args.list else ("dry-run" if args.dry_run
                                    else "patch")

    if args.image:
        if args.list:
            print("error: --list needs --cache-dir or --root "
                  "(--image mounts first)", file=sys.stderr)
            return 2
        return patch_image(args.image, vaddrs, mode)
    cache_dir = (args.cache_dir if args.cache_dir else
                 os.path.join(args.root, CACHE_SUBDIR))
    return patch_cache_dir(cache_dir, vaddrs, mode)


if __name__ == "__main__":
    sys.exit(main())
