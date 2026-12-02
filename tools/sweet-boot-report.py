#!/usr/bin/env python3
"""Boot report — W7, PLAN-V2 section 6 (observability).

    python tools/sweet-boot-report.py ring.txt [qemu.log]
    python tools/sweet-boot-report.py ring.txt --metrics metrics.json --json
    cat ring.txt | python tools/sweet-boot-report.py -
    python tools/sweet-boot-report.py ring.txt --fail-on-panic

Turns the logs a boot or smoke run captured (the kernel ring dump from
tools/sweetlog-extract.py and/or the QEMU log) into a short boot
timeline: the milestones a real boot prints, in order, with the time
each one took from the start of the boot when the log carries
timestamps, the gaps between them, and the counts that say whether the
boot was healthy (touches, framebuffer swaps, app execs, panics).

Milestones (first occurrence of each):

    kernel start   "Darwin Kernel Version"
    panel          "SWEET VIRTIO: panel WxH"
    launchd        first launchd line
    SpringBoard    first SpringBoard line
    first frame    "SWEET FB: swap" (resolution captured)
    first input    "SWEET INPUT: touch down"
    app exec       "exec <App>" (default Preferences, --app to change)

Timestamps: ring dumps carry none, so a milestone without one is shown
with "--" and only its order is known. When lines do carry one, three
forms are recognised: "[ 123.456]" guest uptime, a bare leading float
(seconds), and an ISO wall-clock time. Offsets are measured from the
first timestamped line in the same file, so a ring dump and a QEMU log
never share a clock — durations are only computed between milestones
found in the same file. A gap of --stall-secs (default 300) or more
between two consecutive timestamped milestones is flagged as a
possible stall, the same 19-minute symptom W3 is chasing.

With --metrics, metrics.json is also read and boot_to_home,
tap_latency_ms and app_launch_s are reported when present (a bare
number, or the sweet-metrics.py {"value": ..., "unit": ...} shape).

Default mode prints the human report and exits 0. --json prints it
as JSON. --fail-on-panic exits 1 when a panic line was found. Exit 2
is an input error (missing/unreadable file, bad metrics JSON).

Large logs (issue #7): a log is never loaded whole. Each file is read
in one streaming pass that keeps the first 20,000 lines and the last
20,000 and counts the rest, so a 1.47 GB qemu.log costs 40k lines of
memory instead of a MemoryError. The report says so on the file's
line, and the counts cover that window only — a panic in the dropped
middle is not counted, and the window note says that.
"""
import argparse
import json
import os
import re
import sys
from collections import deque
from datetime import datetime

# --- milestone patterns ---------------------------------------------------
# (key, label, regex, detail-group) — detail is the captured group or None.
MILESTONES = [
    ("kernel_start", "kernel start",
     re.compile(r"Darwin Kernel Version", re.IGNORECASE), None),
    ("panel", "panel",
     re.compile(r"SWEET VIRTIO:\s*panel\s+(\d+x\d+)", re.IGNORECASE), 1),
    ("launchd", "launchd",
     re.compile(r"\blaunchd\b", re.IGNORECASE), None),
    ("springboard", "SpringBoard",
     re.compile(r"\bSpringBoard\b", re.IGNORECASE), None),
    ("first_frame", "first frame",
     re.compile(r"SWEET FB:\s*swap.*?(\d+x\d+)", re.IGNORECASE), 1),
    ("first_input", "first input",
     re.compile(r"SWEET INPUT:\s*touch down", re.IGNORECASE), None),
]


def app_exec_re(app):
    return re.compile(r"\bexec\s+" + re.escape(app) + r"\b", re.IGNORECASE)


# --- count patterns ---------------------------------------------------------
TOUCH_RE = re.compile(r"SWEET INPUT:\s*touch down", re.IGNORECASE)
SWAP_RE = re.compile(r"SWEET FB:\s*swap", re.IGNORECASE)
EXEC_RE = re.compile(r"\bexec\s+\S+", re.IGNORECASE)
PANIC_RE = re.compile(r"panic\(|Kernel panic|Debugger called:\s*<panic>",
                      re.IGNORECASE)

# --- timestamp patterns -----------------------------------------------------
# "[  123.456]" guest uptime, "123.456 ..." bare seconds, ISO wall clock,
# "05:12:33.123" time of day. All are reduced to seconds; the file's own
# first timestamp is t=0, so mixed clocks never get compared.
TS_BRACKET = re.compile(r"^\[\s*(\d+(?:\.\d+)?)\]")
TS_ISO = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?)")
TS_CLOCK = re.compile(r"^(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?")
TS_FLOAT = re.compile(r"^(\d+\.\d+)\b")


def parse_timestamp(line):
    """Return seconds for a leading timestamp, or None."""
    m = TS_BRACKET.match(line)
    if m:
        return float(m.group(1))
    m = TS_ISO.match(line)
    if m:
        try:
            return datetime.fromisoformat(
                m.group(1).replace(" ", "T")).timestamp()
        except ValueError:
            return None
    m = TS_CLOCK.match(line)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
        frac = float("0." + m.group(4)) if m.group(4) else 0.0
        return h * 3600 + mi * 60 + s + frac
    m = TS_FLOAT.match(line)
    if m:
        return float(m.group(1))
    return None


METRIC_KEYS = ("boot_to_home", "tap_latency_ms", "app_launch_s")

# --- bounded reads (issue #7) ----------------------------------------------
# A real qemu.log reached 1.47 GB / 41.6 M lines because -d int logged
# every IRQ exception; f.readlines() on that died with MemoryError.
# Keep the head (boot milestones) and the tail (last state) and count
# the rest — one streaming pass, O(head + tail) memory.
HEAD_LINES = 20000
TAIL_LINES = 20000


def fmt_size(n):
    """Bytes as a short human size: 1.42 GB, 200.00 MB, 512 B."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0:
            return "%d %s" % (n, unit) if unit == "B" \
                else "%.2f %s" % (n, unit)
        n /= 1024.0
    return "%.2f TB" % n


def read_windowed(stream, label, size_bytes=None,
                  head=HEAD_LINES, tail=TAIL_LINES):
    """Read a log stream as (entries, info).

    entries is [(lineno, line)] with true 1-based line numbers: the
    first `head` lines, then the last `tail`. info carries the file
    size, the total line count and whether anything was dropped.
    One pass, bounded memory — the middle is counted, never stored.
    """
    entries = []
    tail_q = deque(maxlen=tail)
    total = 0
    for raw in stream:
        total += 1
        if total <= head:
            entries.append((total, raw))
        else:
            tail_q.append((total, raw))
    entries.extend(tail_q)
    return entries, {"path": label, "size_bytes": size_bytes,
                     "total_lines": total,
                     "truncated": total > head + tail,
                     "head": head, "tail": tail}


def read_windowed_file(path):
    """read_windowed for a named file (size from the filesystem)."""
    with open(path, encoding="utf-8", errors="replace") as f:
        return read_windowed(f, path, os.path.getsize(path))


def metric_value(raw):
    """Accept a bare number or the sweet-metrics.py {value, unit} shape."""
    if isinstance(raw, (int, float)):
        return raw
    if isinstance(raw, dict) and isinstance(raw.get("value"), (int, float)):
        return raw["value"]
    return None


def scan(files, app, stall_secs):
    """Scan the log files. Return (milestones, counts, warnings, files).

    files is [(path, entries)] where entries is [(lineno, line)] with
    true 1-based line numbers — see read_windowed. Counts cover the
    window only; a quiet gap is never computed across the seam between
    the head and the tail, because the dropped middle is not quiet,
    it is unread.
    """
    milestones = {}          # key -> dict(name, label, detail, file, offset)
    order = []               # keys in encounter order
    counts = {"touches": 0, "fb_swaps": 0, "app_execs": 0, "panics": 0}
    warnings = []
    exec_rx = app_exec_re(app)
    seen_files = []

    for path, entries in files:
        seen_files.append(path)
        t0 = None            # first timestamp in this file
        prev_ts = None       # previous timestamped line (for quiet gaps)
        prev_label = None
        prev_lineno = None
        milestone_lines = set()
        longest_gap = (0.0, None, None, None, None)
        for lineno, raw in entries:
            # The seam: the line after the head is not the next line in
            # the file. Forget the previous timestamp so no gap is
            # measured across lines that were never read.
            if prev_lineno is not None and lineno != prev_lineno + 1:
                prev_ts = None
                prev_label = None
            line = raw.rstrip("\n")
            ts = parse_timestamp(line)
            if ts is not None:
                if t0 is None:
                    t0 = ts
                if prev_ts is not None and ts > prev_ts:
                    gap = ts - prev_ts
                    if gap > longest_gap[0]:
                        longest_gap = (gap, prev_label, line.strip()[:80],
                                       prev_lineno, lineno)
                prev_ts = ts
                prev_label = line.strip()[:80]
                prev_lineno = lineno
            offset = (ts - t0) if (ts is not None and t0 is not None) else None

            for key, label, rx, grp in MILESTONES:
                if key not in milestones:
                    m = rx.search(line)
                    if m:
                        milestones[key] = {
                            "name": key, "label": label,
                            "detail": m.group(grp) if grp else None,
                            "file": path, "offset_s": offset,
                            "line": lineno,
                        }
                        order.append(key)
                        milestone_lines.add(lineno)
            if "app_exec" not in milestones and exec_rx.search(line):
                milestones["app_exec"] = {
                    "name": "app_exec", "label": "app exec (%s)" % app,
                    "detail": app, "file": path, "offset_s": offset,
                    "line": lineno,
                }
                order.append("app_exec")
                milestone_lines.add(lineno)
            if TOUCH_RE.search(line):
                counts["touches"] += 1
            if SWAP_RE.search(line):
                counts["fb_swaps"] += 1
            if EXEC_RE.search(line):
                counts["app_execs"] += 1
            if PANIC_RE.search(line):
                counts["panics"] += 1
        if longest_gap[0] >= stall_secs:
            # A gap whose endpoints are both milestones is already
            # reported as a milestone gap below; don't report it twice.
            _, _, after, before_line, after_line = longest_gap
            if not (before_line in milestone_lines
                    and after_line in milestone_lines):
                warnings.append(
                    "quiet gap of %.1fs in %s before: %s"
                    % (longest_gap[0], path, after or "?"))

    ordered = [milestones[k] for k in order]
    # Durations, only between milestones timestamped in the same file.
    durations = {}
    for a, b in zip(ordered, ordered[1:]):
        if (a["offset_s"] is not None and b["offset_s"] is not None
                and a["file"] == b["file"]):
            gap = b["offset_s"] - a["offset_s"]
            durations["%s -> %s" % (a["name"], b["name"])] = round(gap, 1)
            if gap >= stall_secs:
                warnings.append(
                    "gap of %.1fs between %s and %s (possible stall)"
                    % (gap, a["label"], b["label"]))
    return ordered, counts, warnings, durations, seen_files


def fmt_offset(offset):
    return "--" if offset is None else "t=%.1fs" % offset


def report_text(files, milestones, counts, warnings, durations, metrics,
                windows=()):
    out = ["Boot report: %s" % ", ".join(files)]
    for w in windows:
        if w["truncated"]:
            size = fmt_size(w["size_bytes"]) \
                if w["size_bytes"] is not None else "unknown size"
            out.append("  %s: %s, %s lines — reading the first %s and "
                       "last %s lines; counts cover that window only"
                       % (w["path"], size, f"{w['total_lines']:,}",
                          f"{w['head']:,}", f"{w['tail']:,}"))
    if not milestones:
        out.append("  no boot milestones found — is this a boot log?")
    for m in milestones:
        detail = " (%s)" % m["detail"] if m["detail"] else ""
        clock = "no timestamp in %s" % m["file"] \
            if m["offset_s"] is None else m["file"]
        out.append("  %-18s %-10s %s%s"
                   % (m["label"], fmt_offset(m["offset_s"]), clock, detail))
    if durations:
        out.append("Durations (same log only):")
        for k, v in durations.items():
            out.append("  %s: %.1fs" % (k, v))
    out.append("Counts: %d touches, %d fb swaps, %d app execs, %d panics"
               % (counts["touches"], counts["fb_swaps"],
                  counts["app_execs"], counts["panics"]))
    if metrics:
        parts = ["%s=%s" % (k, v) for k, v in metrics.items()]
        out.append("Metrics: %s" % ", ".join(parts))
    if warnings:
        out.append("Warnings:")
        for w in warnings:
            out.append("  - %s" % w)
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Boot timeline report from captured sweet logs.")
    ap.add_argument("log", nargs="+",
                    help="ring dump / QEMU log file(s); '-' reads stdin")
    ap.add_argument("--app", default="Preferences",
                    help="app whose exec line marks the app-exec milestone")
    ap.add_argument("--metrics", default=None,
                    help="metrics.json to report boot_to_home / tap / app_launch")
    ap.add_argument("--stall-secs", type=float, default=300,
                    help="gap flagged as a possible stall (default 300)")
    ap.add_argument("--json", action="store_true",
                    help="print the report as JSON instead of text")
    ap.add_argument("--fail-on-panic", action="store_true",
                    help="exit 1 when a panic line was found")
    args = ap.parse_args(argv)

    files = []
    windows = []
    for path in args.log:
        try:
            if path == "-":
                entries, info = read_windowed(sys.stdin, "<stdin>")
            else:
                entries, info = read_windowed_file(path)
            files.append((path, entries))
            windows.append(info)
        except OSError as e:
            print("sweet-boot-report: cannot read %s: %s" % (path, e),
                  file=sys.stderr)
            return 2

    metrics = {}
    if args.metrics:
        try:
            with open(args.metrics, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            print("sweet-boot-report: cannot read metrics %s: %s"
                  % (args.metrics, e), file=sys.stderr)
            return 2
        if not isinstance(data, dict):
            print("sweet-boot-report: metrics is not a JSON object",
                  file=sys.stderr)
            return 2
        for key in METRIC_KEYS:
            if key in data:
                value = metric_value(data[key])
                if value is not None:
                    metrics[key] = value

    milestones, counts, warnings, durations, seen = scan(
        files, args.app, args.stall_secs)
    if counts["panics"]:
        warnings.append("panic line(s) present in the log")

    if args.json:
        print(json.dumps({
            "files": seen,
            "windows": windows,
            "milestones": [
                {"name": m["name"], "label": m["label"],
                 "detail": m["detail"], "file": m["file"],
                 "offset_s": m["offset_s"], "line": m["line"]}
                for m in milestones],
            "durations_s": durations,
            "counts": counts,
            "metrics": metrics,
            "warnings": warnings,
        }, indent=2))
    else:
        sys.stdout.write(report_text(
            seen, milestones, counts, warnings, durations, metrics,
            windows))

    if args.fail_on_panic and counts["panics"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
