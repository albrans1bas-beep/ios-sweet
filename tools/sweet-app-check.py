#!/usr/bin/env python3
"""App-exec check — W9, PLAN-V2 section 6 / requirement R2.

    python tools/sweet-app-check.py run/live/serial.txt
    python tools/sweet-app-check.py ring.txt qemu.log --app Safari
    python tools/sweet-app-check.py ring.txt --json
    cat ring.txt | python tools/sweet-app-check.py - --app Preferences

Takes the logs a CI smoke run captured (the kernel ring dump from
tools/sweetlog-extract.py and/or the QEMU serial log) and asserts the
unlock -> tap -> app-exec chain actually happened, so the W9 "CI gate:
unlock -> tap -> assert exec <App>" step can be done from captured
logs instead of by eyeballing them. The lines it looks for are the
ones a real run prints (live7, 2026-12-01):

    SWEET INPUT: touch down at 749,1333   input reached the guest
    exec Preferences                       SpringBoard exec'd the app
    SWEET FB: swap ... 1125x2436           the framebuffer is live

Checks, in order:

1. Input reached — at least one "SWEET INPUT: touch down" line. A
   smoke that booted without --input both (the 2026-12-01 failure,
   fixed in 2f50171) shows zero of these, and every tap after that
   is meaningless, so this fails the run.
2. App exec — a line matching "exec <App>" for the requested app
   (default Preferences). The exec line is what SpringBoard prints
   when the tapped icon actually launches; a tap that lands on the
   lock screen or on empty home-screen space never produces one.
3. Framebuffer live — at least one "SWEET FB: swap" line, so the
   exec is not claimed on a dead display. This is a warning, not a
   failure: the FB line comes from the kernel framebuffer driver,
   and a run whose ring dump starts after boot may simply not
   contain one.

With --metrics, the metrics.json the smoke test writes is also read:
it must parse as JSON, and when it carries app_launch_s that value
is reported (no threshold here — the >20 % regression gate lives in
tools/sweet-metric-gate.py).

Default mode prints the human verdict and exits 0 on PASS, 1 on
FAIL. --json prints the verdict as JSON instead of text. Exit 2 is
an input error (missing/unreadable file, bad metrics JSON).
"""
import argparse
import json
import re
import sys

# --- check 1: input reached the guest --------------------------------------
# "SWEET INPUT: touch down at 749,1333" — printed by the kernel input
# path when a tap from the tablet actually arrives in the guest.
INPUT_RE = re.compile(r"SWEET INPUT:\s*touch down", re.IGNORECASE)

# --- check 2: the app exec'd -----------------------------------------------
# SpringBoard prints "exec <AppName>" when the tapped icon launches.
# The app name is matched case-insensitively and must be a whole word,
# so --app Preferences does not match "PreferencesFoo".
def exec_re(app):
    return re.compile(r"\bexec\s+" + re.escape(app) + r"\b", re.IGNORECASE)

# --- check 3: framebuffer live ---------------------------------------------
# "SWEET FB: swap ... 1125x2436" — the kernel framebuffer driver
# presenting a frame.
FB_RE = re.compile(r"SWEET FB:\s*swap", re.IGNORECASE)


def check_lines(lines, app):
    """Scan lines; return a dict of counts and first-hit line numbers."""
    result = {
        "touches": 0,
        "first_touch_line": None,
        "app_exec": 0,
        "first_exec_line": None,
        "fb_swaps": 0,
        "first_fb_line": None,
    }
    app_re = exec_re(app)
    for n, line in enumerate(lines, 1):
        if INPUT_RE.search(line):
            result["touches"] += 1
            if result["first_touch_line"] is None:
                result["first_touch_line"] = n
        if app_re.search(line):
            result["app_exec"] += 1
            if result["first_exec_line"] is None:
                result["first_exec_line"] = n
        if FB_RE.search(line):
            result["fb_swaps"] += 1
            if result["first_fb_line"] is None:
                result["first_fb_line"] = n
    return result


def read_lines(paths):
    """Yield every line from each path ('-' is stdin)."""
    for path in paths:
        if path == "-":
            yield from sys.stdin
            continue
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            yield from fh


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Assert unlock -> tap -> exec <App> from CI smoke logs."
    )
    parser.add_argument("logs", nargs="+",
                        help="ring dump / serial log files ('-' for stdin)")
    parser.add_argument("--app", default="Preferences",
                        help="app whose exec line to look for (default: Preferences)")
    parser.add_argument("--metrics",
                        help="metrics.json from the smoke run (reported, not gated)")
    parser.add_argument("--json", action="store_true",
                        help="print the verdict as JSON instead of text")
    args = parser.parse_args(argv)

    try:
        lines = list(read_lines(args.logs))
    except OSError as exc:
        print(f"sweet-app-check: cannot read logs: {exc}", file=sys.stderr)
        return 2

    result = check_lines(lines, args.app)
    result["app"] = args.app
    result["lines_scanned"] = len(lines)

    metrics = None
    if args.metrics:
        try:
            with open(args.metrics, "r", encoding="utf-8") as fh:
                metrics = json.load(fh)
        except (OSError, ValueError) as exc:
            print(f"sweet-app-check: bad metrics file: {exc}", file=sys.stderr)
            return 2
        if isinstance(metrics, dict) and "app_launch_s" in metrics:
            result["app_launch_s"] = metrics["app_launch_s"]

    failures = []
    warnings = []
    if result["touches"] == 0:
        failures.append("no input reached the guest "
                        "(no 'SWEET INPUT: touch down' line — "
                        "was the smoke booted with --input both?)")
    if result["app_exec"] == 0:
        failures.append(f"no 'exec {args.app}' line — the tap never "
                        "launched the app")
    if result["fb_swaps"] == 0:
        warnings.append("no 'SWEET FB: swap' line — framebuffer may be "
                        "dead, or the ring dump starts after boot")
    result["failures"] = failures
    result["warnings"] = warnings
    result["verdict"] = "PASS" if not failures else "FAIL"

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        touch_word = "touch" if result["touches"] == 1 else "touches"
        print(f"app-exec check: {result['verdict']} "
              f"({result['touches']} {touch_word}, "
              f"{result['app_exec']} exec {args.app}, "
              f"{result['fb_swaps']} fb swaps)")
        for failure in failures:
            print(f"  FAIL: {failure}")
        for warning in warnings:
            print(f"  warn: {warning}")
        if "app_launch_s" in result:
            print(f"  app_launch_s: {result['app_launch_s']}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
