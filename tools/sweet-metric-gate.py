#!/usr/bin/env python3
"""Fail a build when a measured metric regresses vs the baseline.

PLAN-V2.md section 7 / docs/PROGRESS.md W9 — "Metric gates (fail on
>20% regression)". This was an unstarted [ ] task; this script is the
gate. It does not measure anything itself — tools/sweet-metrics.py
(and the CI smoke in .github/workflows/rootfs.yml) emit metrics.json,
this script compares it to docs/metrics-baseline.json.

Usage:
    python tools/sweet-metric-gate.py --current metrics.json
    python tools/sweet-metric-gate.py --current metrics.json \
        --baseline docs/metrics-baseline.json --threshold 20

Exit codes: 0 pass, 1 regression, 2 bad input / missing file.

Gated metrics (PLAN-V2 section 7 and RESEARCH-PERFORMANCE.md section 6):
    boot_to_lock, boot_to_home, resume_s, tap_latency_ms, app_launch_s,
    scroll_fps, host_cpu_seconds_per_boot, panic_count, hfs_errors.
    Only boot_to_home, tap_latency_ms and app_launch_s are required to
    fail the build by PLAN-V2 section 7; the rest are gated the same
    way (>20%) when both a baseline and a current value exist.
    scroll_fps is HIGHER-is-better — fails if it drops > threshold.
    panic_count / hfs_errors have a 0 baseline: any count > 0 fails.

Note on "previous release": PLAN-V2 says compare vs the previous
release. docs/metrics-baseline.json is the stand-in for that until
releases publish metrics.json — it is the first measured baseline
(2026-12-01, docs/PERFORMANCE.md), not a release artifact yet.
The full end-to-end path is wired: .github/workflows/rootfs.yml derives
metrics.json from the smoke artifacts and runs this gate after it, so a
run whose guest never booted reaches this script with only the metrics
the derive step could write (panic_count, soak_s, bridge_ping) — and a
missing sweetlog.txt means hfs_errors is simply not in the file.

Metric-name aliases from tools/sweet-metrics.py are accepted:
    home_s -> boot_to_home, tap_ms -> tap_latency_ms

A gated PERFORMANCE metric missing from the current run is skipped, not
failed — the harness does not emit app_launch_s yet — so a new metric
cannot fail a build before it exists. A missing SAFETY metric
(panic_count, hfs_errors) is a failure instead (issue #8): a run that
panics may write no metrics at all, so "unknown" must not pass. But it
is reported as not measured, never as a regression — run 46870937857
died at startup before any guest log existed, and the old summary
claimed "regressed > 20% vs baseline: hfs_errors" for a count nobody
measured. A metric missing from the baseline is skipped either way.
"""
import argparse
import json
import sys

# name -> lower_is_better
SAFETY_METRICS = {"panic_count", "hfs_errors"}

GATED = {
    "boot_to_lock": True,
    "boot_to_home": True,
    "resume_s": True,
    "tap_latency_ms": True,
    "app_launch_s": True,
    "scroll_fps": False,
    "host_cpu_seconds_per_boot": True,
    "panic_count": True,
    "hfs_errors": True,
}

ALIASES = {
    "home_s": "boot_to_home",
    "tap_ms": "tap_latency_ms",
    "boot_to_home_s": "boot_to_home",
    "app_launch_seconds": "app_launch_s",
}


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        sys.exit("metric-gate: file not found: %s" % path)
    except ValueError as e:
        sys.exit("metric-gate: invalid JSON in %s: %s" % (path, e))


def normalise(data):
    """Accept sweet-metrics.py {name: {value, unit}} and flat {name: number}."""
    out = {}
    for k, v in data.items():
        name = ALIASES.get(k, k)
        if isinstance(v, dict):
            if "value" not in v:
                continue
            v = v["value"]
        try:
            out[name] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--current", required=True, help="metrics.json from this run")
    ap.add_argument("--baseline", default="docs/metrics-baseline.json")
    ap.add_argument("--threshold", type=float, default=20.0,
                    help="percent regression that fails the build (default 20)")
    a = ap.parse_args()
    if a.threshold <= 0:
        sys.exit("metric-gate: --threshold must be > 0")

    current = normalise(load(a.current))
    baseline = normalise(load(a.baseline))

    print("| metric | baseline | current | change | result |")
    print("| --- | --- | --- | --- | --- |")
    regressed = []
    unmeasured = []
    checked = 0
    for name, lower_is_better in GATED.items():
        if name not in baseline:
            print("| %s | - | - | - | skipped: no baseline (see docs/metrics-baseline.json) |"
                  % name)
            continue
        if name not in current:
            if name in SAFETY_METRICS:
                # "not measured" is not "fine": a run that panics may write no
                # metrics.json at all, which is exactly what this gate exists to
                # stop (issue #8). It is still a failure — but it is reported
                # as unmeasured, never as a regression: nobody measured it.
                unmeasured.append(name)
                print("| %s | %.2f | unknown | - | FAIL: not measured, and a run "
                      "that panics may report nothing |" % (name, baseline[name]))
                continue
            print("| %s | %.2f | - | - | skipped: not measured this run |"
                  % (name, baseline[name]))
            continue
        checked += 1
        base, cur = baseline[name], current[name]
        if base == 0:
            # Only the count metrics (panic_count, hfs_errors) have a
            # 0 baseline: any positive count is a regression.
            ok = cur == 0
            if not ok:
                regressed.append(name)
            print("| %s | %.2f | %.2f | +inf%% | %s |"
                  % (name, base, cur, "PASS" if ok else "FAIL"))
            continue
        # For lower-is-better, +change is a regression; for fps, -change is.
        change = 100.0 * (cur - base) / base
        regression = change if lower_is_better else -change
        ok = regression <= a.threshold
        if not ok:
            regressed.append(name)
        print("| %s | %.2f | %.2f | %+.1f%% | %s |"
              % (name, base, cur, change, "PASS" if ok else "FAIL"))

    if regressed:
        print("metric-gate: FAIL - regressed > %.1f%% vs baseline: %s"
              % (a.threshold, ", ".join(regressed)))
    if unmeasured:
        print("metric-gate: FAIL - not measured (a run that panics may "
              "report nothing): %s" % ", ".join(unmeasured))
    if regressed or unmeasured:
        return 1
    if not checked:
        # Nothing performance-wise was measured. That is only fine when the
        # safety metrics were present and clean - a run that panicked may
        # report no metrics at all, and that is a FAIL (issue #8).
        print("metric-gate: no gated metric was measured; nothing to gate")
        return 0
    print("metric-gate: PASS - %d gated metric(s) within %.1f%% of baseline"
          % (checked, a.threshold))
    return 0


if __name__ == "__main__":
    sys.exit(main())
