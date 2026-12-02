# Wiring the metric gate into rootfs.yml — design + patch (W9, PLAN-V2 §7)

Status: applied 2026-12-01 as commit `44bd5158` ("W9: wire the metric
gate into the smoke run"). The wiring in `rootfs.yml` is exactly this
design: live `sweet-metrics.py` calls in the smoke step plus the
post-hoc "Metric gate" step. (Applied with the user's PAT — the GitHub
App cannot push workflow files, 403 — not by hand on the website.)
First end-to-end proof still open: no full rootfs run has gated a real
`metrics.json` yet — runs `46771187791` and `46771389383` succeeded but
uploaded no `rootfs-logs` artifact, so the gate has only been proven on
the synthetic fixtures in `metric-gate.yml` (run `46771338547`,
success).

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
  step, once the wiring produces its first real
  `metrics.json`).
- `host_cpu_seconds_per_boot` needs `/usr/bin/time -v` around the
  QEMU process — one line in the smoke step when someone adds it.

## Patch

The patch was prepared against `.github/workflows/rootfs.yml` at HEAD
`9e969919` and verified 2026-12-02 (`git apply --check` passes, the
patched file parses as YAML, the Metric gate step sits between the
smoke test and symbolication). It was applied as commit `44bd5158`
instead of being kept as a `rootfs-metrics.patch` file in this
directory — the wiring now in `rootfs.yml` is the record of what was
applied.
