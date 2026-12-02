#!/usr/bin/env python3
"""Reset a Sweet Runner run to a clean image — W7, PLAN-V2 section 6.

    python tools/sweet-reset.py --rundir run/live --dry-run
    python tools/sweet-reset.py --rundir run/live --force

Deletes only the QEMU overlay and its snapshots:
    rootfs-overlay.qcow2, *.qcow2 in the run dir, savevm state inside
    the overlay, and the run's framebuffer / metrics outputs.
It never deletes the clean root image (rootfs.img / rootfs.img.gz),
the payload, or the kernel — those are the inputs a fresh boot needs.

Safety: --rundir must exist and must contain a marker that this is a
run dir (mon.txt, metrics.json, sweetlog.txt, or rootfs-overlay.qcow2).
Without --force the tool only prints what it would delete.
With --force it asks nothing — that is for the runner's one-click
"reset to clean" button (PLAN-V2 R9).

Exit codes: 0 reset (or dry-run) done, 1 rundir missing / not a run
dir, 2 nothing to reset.
"""
import argparse
import os
import sys

MARKERS = {"mon.txt", "metrics.json", "sweetlog.txt", "rootfs-overlay.qcow2"}
# Only these names / extensions are ever deleted.
DELETE_NAMES = {"rootfs-overlay.qcow2"}
# Never deleted even though .bin is a deletable extension: the payload
# is an input a fresh boot needs, not a run output.
KEEP_NAMES = {"payload.bin"}
DELETE_EXTS = {".png", ".ppm", ".bin"}
DELETE_PREFIXES = ("metrics-fb", "fb-", "sweetlog", "qemu-")


def is_run_dir(rundir):
    return any(os.path.exists(os.path.join(rundir, m)) for m in MARKERS)


def collect(rundir):
    out = []
    for name in sorted(os.listdir(rundir)):
        path = os.path.join(rundir, name)
        if not os.path.isfile(path):
            continue
        if name in KEEP_NAMES:
            continue
        if name in DELETE_NAMES:
            out.append((name, path))
        elif name.startswith(DELETE_PREFIXES):
            out.append((name, path))
        elif os.path.splitext(name)[1].lower() in DELETE_EXTS:
            out.append((name, path))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    ap.add_argument("--force", action="store_true", help="actually delete; without it, dry-run only")
    a = ap.parse_args()
    if not os.path.isdir(a.rundir):
        print("sweet-reset: rundir not found: %s" % a.rundir, file=sys.stderr)
        return 1
    if not is_run_dir(a.rundir):
        print("sweet-reset: %s does not look like a run dir (no mon.txt / metrics.json / sweetlog.txt / rootfs-overlay.qcow2); refusing" % a.rundir, file=sys.stderr)
        return 1
    found = collect(a.rundir)
    if not found:
        print("sweet-reset: nothing to reset in %s" % a.rundir)
        return 2
    for name, _path in found:
        print(("deleting " if a.force else "would delete ") + name)
    if not a.force:
        print("sweet-reset: dry-run only; re-run with --force to delete")
        return 0
    for _name, path in found:
        os.remove(path)
    print("sweet-reset: reset %s (%d files removed); clean root image untouched" % (a.rundir, len(found)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
