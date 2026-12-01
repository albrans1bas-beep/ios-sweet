#!/usr/bin/env python3
"""Export one log bundle for a Sweet Runner run — W7, PLAN-V2 section 6.

    python tools/sweet-log-bundle.py --rundir run/live --out log-bundle.zip
    python tools/sweet-log-bundle.py --rundir stage-logs --out log-bundle.zip

Collects, when present in --rundir:
    * kernel ring dump: sweetlog.txt, sweet_log_ring.bin, sweet_log_total.bin
      (see tools/sweetlog-extract.py, tools/sweet-log.py)
    * QEMU log: *.log, qemu.log, mon.txt, sweetlog.txt
    * screenshots / framebuffer dumps: *.png, fb.png, *.ppm
    * metrics: metrics.json (tools/sweet-metrics.py)
    * config: *.json, *.txt, *.yml / *.yaml, *.adt, payload cmdline if
      saved as a text file in the run dir

Deliberately excluded: disk images and overlays (*.img, *.qcow2,
*.img.gz), the kernel / payload binaries, and anything over 64 MiB —
a bundle must stay small enough to attach to a bug report. The zip
also gets a MANIFEST.txt listing every included file with its size
and sha256, plus which expected files were missing.

Warning: kernel / QEMU logs can contain device identifiers. Review
the bundle before sharing it outside the project.

Exit codes: 0 bundle written, 1 rundir missing, 2 no log files found.
"""
import argparse
import hashlib
import os
import sys
import zipfile

EXPECTED = [
    "sweetlog.txt", "sweet_log_ring.bin", "sweet_log_total.bin",
    "qemu.log", "mon.txt", "metrics.json", "fb.png",
]
INCLUDE_EXTS = {".log", ".txt", ".png", ".ppm", ".json", ".yml", ".yaml", ".adt"}
EXCLUDE_EXTS = {".img", ".qcow2", ".gz", ".bin"}
# .bin is excluded by default, except the two small ring files above.
RING_BINS = {"sweet_log_ring.bin", "sweet_log_total.bin"}
MAX_BYTES = 64 * 1024 * 1024


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect(rundir):
    found = []
    for name in sorted(os.listdir(rundir)):
        path = os.path.join(rundir, name)
        if not os.path.isfile(path):
            continue
        ext = os.path.splitext(name)[1].lower()
        if name in RING_BINS:
            pass
        elif ext in EXCLUDE_EXTS:
            continue
        elif ext not in INCLUDE_EXTS:
            continue
        size = os.path.getsize(path)
        if size > MAX_BYTES:
            print("log-bundle: skipping %s (%.1f MiB > 64 MiB)" % (name, size / 1048576),
                  file=sys.stderr)
            continue
        found.append((name, path, size))
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True, help="run dir, e.g. run/live or stage-logs")
    ap.add_argument("--out", required=True, help="zip file to write")
    a = ap.parse_args()
    if not os.path.isdir(a.rundir):
        sys.exit("log-bundle: rundir not found: %s" % a.rundir)
    found = collect(a.rundir)
    if not found:
        print("log-bundle: no log files found in %s" % a.rundir, file=sys.stderr)
        return 2

    lines = ["Sweet Runner log bundle", "rundir: %s" % a.rundir, "", "included:"]
    for name, path, size in found:
        lines.append("  %s  %d bytes  sha256:%s" % (name, size, sha256(path)))
    missing = [n for n in EXPECTED if n not in {f[0] for f in found}]
    if missing:
        lines += ["", "missing (expected, not present):"] + ["  %s" % n for n in missing]
    lines.append("")
    manifest = "\n".join(lines) + "\n"

    with zipfile.ZipFile(a.out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("MANIFEST.txt", manifest)
        for name, path, _size in found:
            z.write(path, arcname=name)
    print("log-bundle: %s (%d files)" % (a.out, len(found)))
    if missing:
        print("log-bundle: missing: %s" % ", ".join(missing), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
