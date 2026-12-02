# Per-track performance expectations (W10, PLAN-V2)

Status: expectations, 2026-12-02. Targets are targets; measured numbers
are measured. Per PLAN-V2 section 7, no projection appears in a release —
this doc is the planning-side statement of what each track is *supposed*
to deliver, and which gate decides whether it does.

## Ground rules

1. Every number here comes from one of three places: PLAN-V2 section 5
   (the ladder — targets), PLAN-V2 sections 2 and 8 (requirement gates),
   or `docs/PERFORMANCE.md` + `docs/metrics-baseline.json` (measured).
   Nothing else.
2. "Measured" means a CI run or a live session produced it; "target"
   means the plan says it must be met before the stage is called done.
3. The metric gate (`tools/sweet-metric-gate.py`, fail on > 20 %
   regression versus the baseline) is what turns an expectation into a
   pass/fail on every build.

## Where we are today (measured, x86 TCG, S0/S1 boundary)

Reference machine for every number: x86-64 Windows laptop, Intel
i5-10300H (4 cores / 8 threads, 2.5 GHz), guest iOS 16.7.16, 2 vCPU,
1125x2436 panel — PLAN-V2's stated assumption.

| Metric | Measured | Source |
| --- | --- | --- |
| `boot_to_home` | 2280 s (~38 min) | `docs/PERFORMANCE.md` baseline 2026-12-01 (live7, worst observed run) |
| `tap_latency_ms` | 9700 ms | Settings tap → first response, worst of two live7 runs (5.5 s / 9.7 s) |
| `app_launch_s` | 18.9 s | Settings tap → screen settled, worst of two live7 runs (10.4 s / 18.9 s) |
| `panic_count` / `hfs_errors` | 0 | PLAN-V2 R8: a clean run has none |
| Resume | first frame ~25 s after process start | `docs/PERFORMANCE.md` section 6, 2026-12-02 — but `resume_s` was never timed end-to-end, so it has no baseline yet and the gate skips it |
| `scroll_fps` | unmeasured | No scroll measurement exists yet — needs a scripted scroll + framebuffer sampling |

Reading, from `docs/PERFORMANCE.md`: the 38-minute boot is dominated by
the ~19-minute stall (SpringBoard waiting on `com.apple.mobilegestalt.xpc`),
not by TCG speed. So the first boot improvements should come from the
stall fixes (pre-created containers, LaunchServices pre-seed, gestalt
stand-in), not from a faster translator.

## Per-track expectations (targets, PLAN-V2 section 5)

| Track | Cold boot → usable | Normal start (resume) | Tap | App opens | Scroll | Status |
| --- | --- | --- | --- | --- | --- | --- |
| **A / S1** free wins (x86 TCG) | ~10 min | 10–30 s | 1–2 s | 10–25 s | 12–18 fps | In progress — stall fixes, own QEMU build (`-march=native`, LTO, PGO green 2026-12-02, run `46793928673`), `savevm` resume, 750×1334 panel. Gates: R2 ≤ 10 min, R3 ≤ 30 s |
| **A / S2** mixed-mode libs (x86 TCG) | ~7–8 min | 5–20 s | < 1 s | 6–15 s | 18–25 fps | In progress — IDL stubs done, PLT-interception design done, fork plumbing waits on `ios-sweet-qemu`. Gate: ≥ 1.3× on UI paths vs S1 |
| **A / S3** dynarmic (x86 TCG) | 2–3 min | 3–10 s | instant | 2–5 s | 40–60 fps | Future — fork design done, repo creation is the next step. Gates: M4 boot ≤ 5 min, scroll ≥ 30 fps; M5 boot ≤ 3 min |
| **A / S4** tuning (on top of S3) | ~1.5–2 min | instant | instant | 1–3 s | ~60 fps | Open, after S3 |
| **B** ARM64 Windows + WHPX | near-native | — | — | — | — | No numbers published. PLAN-V2 section 4: one boot test green-lights it. No expectation until that test runs |
| **H** ARM host + streaming | ~1–1.5 min | 10–30 s | instant | 1–2 s | 60 fps | On demand. Streaming adds network latency the ladder does not price in |

## What the user should feel (plain words)

- **Normal start is resume, not cold boot.** After the first boot, starting
  is seconds, not minutes. Cold boot is a one-time cost (and the recovery
  path).
- **Taps:** today ~10 s worst case on a cold Settings launch; S1 target
  1–2 s; S3 "instant" means under the eye's notice, not literally zero.
- **Scroll:** today < 5 fps (S0) and unmeasured since; 12–18 fps at S1 is
  usable but not smooth; 40–60 fps is the S3 goal.
- **The 38-minute boot today is the stall, not the translator.** Killing
  the stall is what moves boot first; the translator work (S2/S3) moves
  everything after that.

## What is NOT expected (honest limits)

- **No GPU acceleration on any x86 track.** `reims-vgpu` / `metal2vulkan`
  is L2 research and guest graphics-stack binding is unverified for
  iOS 16 (`docs/GPU-RESEARCH.md`). The guest rasterises on the CPU; that
  is why the panel is 750×1334 and animations are trimmed.
- **No pinch gesture** until the guest driver carries multi-touch — the
  tablet path carries one pointer (`docs/PROGRESS.md`, W5).
- **`scroll_fps` and `resume_s` have no measured baseline yet.** The gate
  skips them until one is published (`docs/metrics-baseline.json`).
- **Track B/C numbers do not exist yet.** Do not quote the ladder's H row
  as a promise for a Windows ARM laptop until a boot test runs.

## How an expectation becomes a measurement

- Each build: the `rootfs.yml` smoke runs the metric gate, the boot-time
  report, the app-exec check and the soak verdict; `metrics.json` is
  published in the `rootfs-logs` artifact.
- Nightly: the 60-minute soak, judged against R8.
- When a stage's gate goes green on a full run, the `docs/PERFORMANCE.md`
  baseline is re-measured and this doc's "measured" section moves. The
  "target" column does not move.
- R1 (install < 45 min, wizard), R7 (clean shutdown, state preserved),
  R9 (one-click recovery), R10 (one-click log export), R11 (unsupported
  features stated in the UI) and R12 (same build on x86-64 and ARM64
  Windows) are yes/no gates, not numbers; they are met when the M3
  checklist says so.

## Sources

- `docs/PLAN-V2.md` sections 2 (R1–R12), 4 (tracks A/B/C), 5 (ladder),
  7 (measured gates), 8 (milestones M0–M5)
- `docs/PERFORMANCE.md` (measured baseline 2026-12-01, resume 2026-12-02)
- `docs/metrics-baseline.json` (machine-readable baseline)
- `docs/GPU-RESEARCH.md` (no GPU acceleration on x86 tracks)
- `docs/PROGRESS.md` (W5 pinch, W10 docs status)
