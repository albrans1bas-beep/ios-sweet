# Wiring the metric gate into rootfs.yml — design + patch (W9, PLAN-V2 §7)

Status: patch prepared 2026-12-02, not applied. `rootfs.yml` is a workflow
file, so it cannot be pushed via the GitHub App API (403) — apply the
patch by hand on the GitHub website, or with the user's PAT once entered.

## Why this shape

`sweet-metrics.py` measures through the live QMP monitor (`pmemsave`
screendumps). Once `wait $QPID` ends the smoke run there is no monitor
left, so a post-hoc-only step cannot produce `tap_ms` or `scroll_fps`.
The wiring therefore has two parts:

1. **Live, inside the smoke step** — while QEMU is still running, in
   the `secs >= 2400` tap-drive window, after the two tap passes:
   `tap-latency 172 875` taps the Settings icon *and* records `tap_ms`;
   `scroll-fps 562 1800 562 600` records `scroll_fps`. Both write into
   `qemu-out/metrics.json`. Guarded by `[ -n "$MON" ]` and `|| true` so
   a failed measurement never fails a boot that otherwise worked —
   the gate skips missing metrics by design.
2. **After the run, new step "Metric gate"** — derives what can be
   derived from artifacts, then runs the gate:
   - `boot_to_home`: seconds of the first `fb-<N>s.png` snapshot whose
     sha256 differs from the first snapshot's (blank framebuffer).
     Coarse — granularity is `snap_every` (300 s on the soak) — and a
     heuristic, so it is only an estimate until `watch` can run live.
   - `panic_count`: 1 if `result.json` says panic, else 0.
   - `hfs_errors`: count of `hfs_swap_BTNode|BlockMarkFreeInternal`
     lines in `sweetlog.txt` (the smoke already prints this count).
   - Then `python3 tools/sweet-metric-gate.py --current
     qemu-out/metrics.json --baseline docs/metrics-baseline.json`.
     Exit 1 on >20% regression in `boot_to_home`, `tap_latency_ms` or
     `app_launch_s` — that fails the build, per PLAN-V2 §7.

## What this does not do (yet)

- `home_s`/`boot_to_lock`/`resume_s`/`app_launch_s` are not measured
  live here. `app_launch_s` needs a timed Settings launch (the tap
  drive already asserts `exec Preferences`; timing it is the next
  step, once this wiring lands and produces its first real
  `metrics.json`).
- `host_cpu_seconds_per_boot` needs `/usr/bin/time -v` around the
  QEMU process — one line in the smoke step when someone adds it.

## Patch

`rootfs-metrics.patch` in this directory, against
`.github/workflows/rootfs.yml` at HEAD 9e969919. Verified 2026-12-02:
`git apply --check` passes and the patched file parses as YAML, with
the Metric gate step sitting between the smoke test and symbolication.
Apply with `git apply rootfs-metrics.patch` on a checkout, or by hand.
