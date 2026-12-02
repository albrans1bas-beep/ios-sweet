#!/usr/bin/env python3
"""Soak report — W9, PLAN-V2 section 6 / requirement R8.

    python tools/sweet-soak-report.py ring.txt qemu.log
    python tools/sweet-soak-report.py ring.txt qemu.log --metrics metrics.json --json
    python tools/sweet-soak-report.py ring.txt --fail-on-warn

Takes the logs a 60-minute nightly soak run captured (the kernel ring
dump from tools/sweetlog-extract.py and the QEMU log, plus the
metrics.json the smoke test writes when it has one) and judges the
soak against PLAN-V2 requirement R8:

    60-minute soak: no panic, no HFS+ damage, no daemon spiral

Checks, in order:

1. Panic — any kernel panic line in either log fails the soak. The
   strings are the ones XNU prints when it panics ("panic(", "Kernel
   panic", "panic(cpu ...") and the debugger trap that precedes one.
2. HFS+ damage — HFS error lines (hfs: ... error/corrupt/invalid,
   fsck_hfs failures, journal replay failures, B-tree errors). A
   dirty volume that fsck repairs is a warning, not a failure; a
   repair that itself fails, or a corruption the kernel reports while
   running, fails the soak.
3. Daemon spiral — launchd restart lines ("Service exited with
   abnormal code", "Service only ran for ... seconds", "throttling
   respawn", "crashed"). One daemon restarting occasionally is normal
   after a boot; the same service restarting 5+ times, or 20+
   restarts in total across the soak, means a daemon is wedged in a
   crash loop and fails the soak.
4. Coverage — when --metrics is given it must parse as JSON; when it
   carries a soak duration (key "soak_s") it must be at least
   --expected-secs (default 3600). A soak that ended early is a
   failure of the run, not a pass: a 10-minute run cannot prove
   60 minutes of stability. The duration may be a bare number or the
   sweet-metrics.py {"value": ..., "unit": ...} shape the Metric gate
   step in rootfs.yml writes; both are accepted.

Default mode prints the human verdict and exits 0 on PASS, 1 on
FAIL. --fail-on-warn also exits 1 when a warning was recorded, for a
CI gate that wants a clean soak. --json prints the verdict as JSON
instead of text. Exit 2 is an input error (missing/unreadable file,
bad metrics JSON).
"""
import argparse
import collections
import json
import re
import sys

# --- check 1: panic -------------------------------------------------------
# XNU panics print "panic(" with the message, and the panic path is
# usually preceded by "Kernel panic" / "Debugger called: <panic>".
PANIC_RES = [
    re.compile(r"\bpanic\(", re.IGNORECASE),
    re.compile(r"Kernel panic", re.IGNORECASE),
    re.compile(r"Debugger called:\s*<panic>", re.IGNORECASE),
    re.compile(r"panic\(cpu \d+ caller", re.IGNORECASE),
]

# --- check 2: HFS+ damage -------------------------------------------------
# Fail: the kernel reports corruption while running, or fsck gives up.
HFS_FAIL_RES = [
    re.compile(r"\bhfs:.*\b(corrupt|invalid|error|failed|damaged)\b",
               re.IGNORECASE),
    re.compile(r"hfs_btree.*\b(error|corrupt|invalid)\b", re.IGNORECASE),
    re.compile(r"fsck_hfs:.*\b(failed|error|could not|unable)\b",
               re.IGNORECASE),
    re.compile(r"journal (replay )?(failed|error|aborted)", re.IGNORECASE),
    re.compile(r"\bHFS\+? (corrupt|damaged|invalid)\b", re.IGNORECASE),
    re.compile(r"disk\d+s\d+: I/O error", re.IGNORECASE),
]
# Warn only: fsck ran and repaired something, or the volume was dirty.
HFS_WARN_RES = [
    re.compile(r"fsck_hfs:.*\b(repaired|fixed|modified)\b", re.IGNORECASE),
    re.compile(r"volume (was )?dirty", re.IGNORECASE),
    re.compile(r"hfs:.*journal replay", re.IGNORECASE),
]

# --- check 3: daemon spiral ----------------------------------------------
# launchd prints these when a service dies and it restarts it. The
# service name is the token before the verb phrase.
RESTART_RES = [
    re.compile(r"(?P<svc>[A-Za-z0-9_.\-]+): Service exited with abnormal code",
               re.IGNORECASE),
    re.compile(r"(?P<svc>[A-Za-z0-9_.\-]+): Service exited with exit code",
               re.IGNORECASE),
    re.compile(r"(?P<svc>[A-Za-z0-9_.\-]+): Service only ran for \d+ seconds",
               re.IGNORECASE),
    re.compile(r"(?P<svc>[A-Za-z0-9_.\-]+): Service throttl\w* respawn",
               re.IGNORECASE),
    re.compile(r"(?P<svc>[A-Za-z0-9_.\-]+) \(.*\) crashed", re.IGNORECASE),
    re.compile(r"launchd.*respawning (?P<svc>[A-Za-z0-9_.\-]+)",
               re.IGNORECASE),
]

DEFAULT_MAX_PER_SERVICE = 5
DEFAULT_MAX_TOTAL = 20


def scan(lines):
    """Return (panics, hfs_failures, hfs_warnings, restarts_by_service)."""
    panics = []
    hfs_failures = []
    hfs_warnings = []
    restarts = collections.Counter()
    for line in lines:
        line = line.rstrip("\n")
        for rx in PANIC_RES:
            if rx.search(line):
                panics.append(line.strip())
                break
        for rx in HFS_FAIL_RES:
            if rx.search(line):
                hfs_failures.append(line.strip())
                break
        else:
            for rx in HFS_WARN_RES:
                if rx.search(line):
                    hfs_warnings.append(line.strip())
                    break
        for rx in RESTART_RES:
            m = rx.search(line)
            if m:
                restarts[m.group("svc")] += 1
                break
    return panics, hfs_failures, hfs_warnings, restarts


def judge(panics, hfs_failures, hfs_warnings, restarts,
          soak_s, expected_secs, max_per_service, max_total):
    """Return (verdict, failures, warnings) as plain data."""
    failures = []
    warnings = []
    if panics:
        failures.append("panic: %d panic line(s), first: %s"
                        % (len(panics), panics[0][:120]))
    if hfs_failures:
        failures.append("hfs: %d damage line(s), first: %s"
                        % (len(hfs_failures), hfs_failures[0][:120]))
    spiral = {svc: n for svc, n in restarts.items() if n >= max_per_service}
    if spiral:
        worst = max(spiral.items(), key=lambda kv: kv[1])
        failures.append("daemon spiral: %s restarted %d times "
                        "(limit %d per service)"
                        % (worst[0], worst[1], max_per_service))
    total = sum(restarts.values())
    if total >= max_total:
        failures.append("daemon spiral: %d total restarts "
                        "(limit %d)" % (total, max_total))
    if hfs_warnings:
        warnings.append("hfs: %d warning(s), first: %s"
                        % (len(hfs_warnings), hfs_warnings[0][:120]))
    if soak_s is not None and soak_s < expected_secs:
        failures.append("coverage: soak ran %d s, expected at least %d s"
                        % (soak_s, expected_secs))
    verdict = "FAIL" if failures else "PASS"
    return verdict, failures, warnings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+",
                    help="log files to scan (ring dump, QEMU log, ...)")
    ap.add_argument("--metrics", default=None,
                    help="metrics.json from the smoke test (optional)")
    ap.add_argument("--expected-secs", type=int, default=3600,
                    help="minimum soak duration in seconds (default 3600)")
    ap.add_argument("--max-per-service", type=int,
                    default=DEFAULT_MAX_PER_SERVICE,
                    help="restarts of one service that count as a spiral "
                         "(default %d)" % DEFAULT_MAX_PER_SERVICE)
    ap.add_argument("--max-total", type=int, default=DEFAULT_MAX_TOTAL,
                    help="total restarts that count as a spiral "
                         "(default %d)" % DEFAULT_MAX_TOTAL)
    ap.add_argument("--json", action="store_true",
                    help="print the verdict as JSON instead of text")
    ap.add_argument("--fail-on-warn", action="store_true",
                    help="exit 1 when a warning was recorded too")
    a = ap.parse_args()

    lines = []
    for path in a.logs:
        try:
            with open(path, "r", errors="replace") as f:
                lines.extend(f)
        except OSError as e:
            print("sweet-soak-report: cannot read %s: %s" % (path, e),
                  file=sys.stderr)
            return 2

    soak_s = None
    metrics = None
    if a.metrics:
        try:
            with open(a.metrics, "r") as f:
                metrics = json.load(f)
        except (OSError, ValueError) as e:
            print("sweet-soak-report: cannot read metrics %s: %s"
                  % (a.metrics, e), file=sys.stderr)
            return 2
        if isinstance(metrics, dict):
            for key in ("soak_s", "soak_seconds", "duration_s"):
                if key in metrics:
                    # metrics.json may carry a bare number or the
                    # sweet-metrics.py {"value": ..., "unit": ...}
                    # shape; unwrap the latter before converting.
                    value = metrics[key]
                    if isinstance(value, dict):
                        value = value.get("value")
                    try:
                        soak_s = int(value)
                    except (TypeError, ValueError):
                        pass
                    break

    panics, hfs_failures, hfs_warnings, restarts = scan(lines)
    verdict, failures, warnings = judge(
        panics, hfs_failures, hfs_warnings, restarts,
        soak_s, a.expected_secs, a.max_per_service, a.max_total)

    if a.json:
        print(json.dumps({
            "verdict": verdict,
            "lines_scanned": len(lines),
            "soak_s": soak_s,
            "expected_secs": a.expected_secs,
            "panics": len(panics),
            "hfs_failures": len(hfs_failures),
            "hfs_warnings": len(hfs_warnings),
            "restarts": dict(restarts),
            "total_restarts": sum(restarts.values()),
            "failures": failures,
            "warnings": warnings,
        }, indent=2, sort_keys=True))
    else:
        print("sweet-soak-report: %s — %d line(s) scanned"
              % (verdict, len(lines)))
        if soak_s is not None:
            print("  soak duration: %d s (expected >= %d s)"
                  % (soak_s, a.expected_secs))
        print("  panics: %d, hfs failures: %d, hfs warnings: %d, "
              "daemon restarts: %d"
              % (len(panics), len(hfs_failures), len(hfs_warnings),
                 sum(restarts.values())))
        if restarts:
            worst = restarts.most_common(5)
            print("  most restarted services:")
            for svc, n in worst:
                print("    %6d  %s" % (n, svc))
        for f in failures:
            print("  FAIL: %s" % f)
        for w in warnings:
            print("  WARN: %s" % w)
        if verdict == "PASS" and not warnings:
            print("  R8 holds: no panic, no HFS+ damage, no daemon spiral")

    if verdict == "FAIL":
        return 1
    if a.fail_on_warn and warnings:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
