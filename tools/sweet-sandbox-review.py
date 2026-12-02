#!/usr/bin/env python3
"""Sandbox denial log review — W3, PLAN-V2 section 6.

    python tools/sweet-sandbox-review.py run/live/serial.txt
    python tools/sweet-sandbox-review.py run/live/*.log --top 10
    python tools/sweet-sandbox-review.py ring.txt --json > denials.json
    cat ring.txt | python tools/sweet-sandbox-review.py - --fail-on-deny

Scans a kernel ring dump (tools/sweetlog-extract.py output), a QEMU
serial log, or any log file for sandbox denial lines and summarises
them by process, operation and target, so the W3 "sandbox denial log
review" step can be done from captured logs instead of by eyeballing
thousands of lines. The lines it looks for are the ones the kernel
prints when a process hits a sandbox rule:

    Sandbox: SpringBoard(123) deny(1) file-read-data /private/var/...
    Sandbox: backboardd(456) deny(1) mach-lookup com.apple.foo

A denial is not automatically a bug — daemons probe paths that do not
exist and services ask for lookups they are allowed to fail — but a
denial that repeats hundreds of times, or one on a path a boot service
needs, is exactly the kind of thing that stalls a boot (PLAN-V2
section 1: the 19-minute stall was a delivered request with no reply).
The summary therefore ranks by count, so the loudest denier is first.

Default mode prints the human summary and exits 0 whether or not
denials were found. With --fail-on-deny it exits 1 when any denial is
found, so a CI gate can fail a build that introduces new denials.
"""
import argparse
import collections
import json
import re
import sys

# Sandbox: <process>(<pid>) deny(<n>) <operation> [<target>]
DENY_RE = re.compile(
    r"Sandbox:\s+(?P<process>[^\s(]+)\((?P<pid>\d+)\)\s+"
    r"deny\(\d+\)\s+(?P<operation>[^\s]+)"
    r"(?:\s+(?P<target>.*))?$"
)

# Operations that are probes, not faults, when they appear a few times.
# They only matter when one process hammers them.
NOISY_OPS = ("file-read-data", "file-read-metadata", "mach-lookup")


def parse_lines(lines):
    """Yield (process, pid, operation, target) for every denial line."""
    for line in lines:
        m = DENY_RE.search(line)
        if not m:
            continue
        yield (
            m.group("process"),
            int(m.group("pid")),
            m.group("operation"),
            (m.group("target") or "").strip(),
        )


def summarise(denials):
    by_process = collections.Counter()
    by_operation = collections.Counter()
    by_pair = collections.Counter()
    by_target = collections.Counter()
    for process, _pid, operation, target in denials:
        by_process[process] += 1
        by_operation[operation] += 1
        by_pair[(process, operation)] += 1
        if target:
            by_target[(process, operation, target)] += 1
    return {
        "total": len(denials),
        "by_process": by_process,
        "by_operation": by_operation,
        "by_pair": by_pair,
        "by_target": by_target,
    }


def top(counter, n):
    return counter.most_common(n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+",
                    help="log files to scan, or - for stdin")
    ap.add_argument("--top", type=int, default=10,
                    help="rows shown per section (default 10)")
    ap.add_argument("--process", default=None,
                    help="only show denials from this process")
    ap.add_argument("--operation", default=None,
                    help="only show denials of this operation")
    ap.add_argument("--json", action="store_true",
                    help="print the summary as JSON instead of text")
    ap.add_argument("--fail-on-deny", action="store_true",
                    help="exit 1 when any denial is found (CI gate)")
    a = ap.parse_args()

    lines = []
    for path in a.logs:
        if path == "-":
            lines.extend(sys.stdin)
            continue
        try:
            with open(path, "r", errors="replace") as f:
                lines.extend(f)
        except OSError as e:
            print("sweet-sandbox-review: cannot read %s: %s" % (path, e),
                  file=sys.stderr)
            return 2

    denials = list(parse_lines(lines))
    if a.process:
        denials = [d for d in denials if d[0] == a.process]
    if a.operation:
        denials = [d for d in denials if d[2] == a.operation]
    s = summarise(denials)

    if a.json:
        out = {
            "total": s["total"],
            "by_process": dict(s["by_process"]),
            "by_operation": dict(s["by_operation"]),
            "by_process_operation": {
                "%s %s" % k: v for k, v in s["by_pair"].items()},
            "by_target": {
                "%s %s %s" % k: v for k, v in top(s["by_target"], a.top)},
        }
        print(json.dumps(out, indent=2, sort_keys=True))
    else:
        print("sweet-sandbox-review: %d denial(s) in %d line(s)"
              % (s["total"], len(lines)))
        if not s["total"]:
            print("no sandbox denials found")
        else:
            print("\nby process:")
            for process, n in top(s["by_process"], a.top):
                print("  %6d  %s" % (n, process))
            print("\nby operation:")
            for operation, n in top(s["by_operation"], a.top):
                print("  %6d  %s" % (n, operation))
            print("\nby process + operation:")
            for (process, operation), n in top(s["by_pair"], a.top):
                print("  %6d  %s %s" % (n, process, operation))
            print("\ntop targets:")
            for (process, operation, target), n in top(s["by_target"], a.top):
                print("  %6d  %s %s %s" % (n, process, operation, target))
            noisy = sum(n for op, n in s["by_operation"].items()
                        if op in NOISY_OPS)
            if noisy == s["total"]:
                print("\nnote: every denial is a probe operation "
                      "(file-read-data / file-read-metadata / mach-lookup); "
                      "check the counts, not the mere presence")

    if a.fail_on_deny and s["total"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
