# Making Sweet Runner fast on an x86 laptop

Target hardware: Intel i5-10300H, 4 cores / 8 threads, 2.5 GHz, Windows x64.
Guest: arm64 iOS 16. Cross-ISA, so there is no hardware virtualisation —
everything here is about how much work the software translator does and how
much work we ask the guest to do.

Ranked by expected win per day of effort. Estimates are estimates; each item
gets measured before it is kept.

---

## 1. Build QEMU properly (likely the largest single win)

Upstream QEMU builds were not using the host's ISA extensions at all until a
fix landed in 9.2; Linaro found this while making Android aarch64 boot on
x86-64 (see Sources). Our CI uses distro QEMU 8.2, i.e. *before* that fix.

Action:
- Build our own `qemu-system-aarch64` with `-O3 -march=native` (or at least
  `-msse4.2 -mavx2`), LTO on.
- Then a **PGO build**: run a scripted boot, collect the profile, rebuild.
  PGO typically buys 5–15 % on interpreter/JIT loops and costs one CI job.

Expected: 15–40 % overall if the distro build is as unhealthy as Linaro's.

## 2. TCG knobs that cost nothing

- `-accel tcg,thread=multi,tb-size=4096` — requested 4096, but QEMU 11.1.3
  silently clamps the code-gen buffer to 2048 MiB on x86-64 hosts, so we
  run 2048 today; the full 4 GiB only takes effect on ARM64 hosts
  (see `docs/TCG-TUNING.md` §3; the launcher passes the effective size
  and says so on one line).
- Never enable `-icount` (it forces single-threaded TCG).
- `-accel tcg,split-wx=off` on Windows if the build supports it (single RWX
  mapping, fewer mprotect flushes).
- Pin QEMU's vCPU threads to distinct physical cores (`start /affinity`),
  keep the host from scheduling them on SMT siblings.
- 2 vCPUs, not 4: measured, the stall is serial; more vCPUs cost cache.

## 3. Stop paying for things the guest does not need

- `-enable_kprintf_spam` **off** in normal use: every serial write is an MMIO
  exit from translated code.
- No `--snap-every` PNG encoding while interacting (it copies and zlib's the
  whole framebuffer on a timer).
- Remove virtio devices nothing uses (audio, second net) — fewer exits.
- Guest side: prune daemons the UI never touches (Spotlight, analytics, media)
  and keep 4 apps. Fewer processes = less translated code per second.

## 4. Do not copy 11 MB per frame

Our viewer reads frames with QMP `pmemsave` of the full framebuffer. That is
~11 MB per frame through a JSON control channel. Use QEMU's own display path
(`-display sdl`/`gtk` or `-display none` + `virtio-gpu` scanout) so the host
compositor reads the guest framebuffer directly. Interacting will *feel*
much faster even though guest compute is unchanged.

## 5. Give the guest less to draw

- Panel profile 750×1334 instead of 1125×2436: 2.7× fewer pixels for
  CoreAnimation's CPU rasteriser. RGB565 halves the memory traffic again.
- Trim animations: no app-open zoom, no wallpaper parallax/motion, no blur.
- Present at 30 fps instead of chasing 60.

## 6. Snapshot resume (instant-on)

Boot once, `savevm` the running VM, then `loadvm` on every later start.
Normal use never pays the cold-boot price. This is the highest perceived
speedup available on this laptop and it is independent of TCG quality.

### Resume measured (2026-12-02)

Cold boot to the lock screen on this laptop: **~33 min** (probe: 2.7 % lit at 15
and 25 min, lock screen with date and clock at 33 min, home screen 20 s after a
60-step unlock drag).

From a `savevm` snapshot: `qemu-sweet.py --resume` picks the newest snapshot by
itself, and the panel is already drawn when the monitor answers - the first
framebuffer read (0.1 s after the QMP port opened, ~25 s after process start)
showed 18.5 % lit, i.e. the previous session's screen. Cold boot and resume
differ by three orders of magnitude in what a developer waits for.

## Measured: tap to drawn frame (2026-12-01, live7)

First honest numbers from a warm guest (2 vCPU, TCG, 1125x2436, x86-64 host).
Method: `tools/sweet-latency.py` taps the icon through the virtio-tablet path,
then polls the framebuffer over QMP and reports two moments - the first
visible response, and when the screen stops changing for 5 s (the app has
finished drawing). State was reset to the home screen with a 60-step drag
before every run.

| App | tap -> first response | tap -> screen settled | notes |
| --- | --- | --- | --- |
| Settings | 5.5 s, 9.7 s | 10.4 s, 18.9 s | one run reached 98 % lit (full white Settings list), the other settled on a partially drawn page |
| Safari | 1.2 s, 1.9 s | 6.3 s, 6.8 s | Safari was already resident from an earlier launch, so this is a *warm* relaunch, not a cold start |

Reading:

- A cold app launch is on the order of **10-20 s**; a warm relaunch is **6-7 s**.
  That is the number a developer feels, and it is what the speed work has to
  move.
- Two samples per app is not a distribution. Treat these as magnitudes: the
  spread between runs is as large as the difference between apps.
- The 98 %-lit run shows the guest *can* draw a full app page; the runs that
  settle near 29 % are draws that stopped early, not black screens.

Reproduce (viewer must be paused - QEMU's QMP takes one client at a time):

```
python tools/sweet-input.py --mon <EP> --panel 1125x2436 --steps 60 --ms 45     swipe 562 2380 562 400                 # go home
python tools/sweet-latency.py --mon <EP> --panel 1125x2436     --tap 172,875 --label Settings --stable 2 --settle 5
```

## Measured baseline (2026-12-01)

The consolidated baseline the metric gate measures against. Every value is
the worst observed run, so the gate only fires on a real regression — not on
run-to-run noise. Machine-readable copy: `docs/metrics-baseline.json`
(same values, same sources); keep the two in sync when a metric is
re-measured. Gate rule: a run fails when any measured metric is more than
20 % worse than this table (`tools/sweet-metric-gate.py`).

| Metric | Baseline | Unit | Source |
| --- | --- | --- | --- |
| `boot_to_home` | 2280 | s (~38 min) | Boot arc, §7: 5 min → crash, ~19 min stall, ~38 min to usable touch-driven UI |
| `tap_latency_ms` | 9700 | ms | Settings tap → first response, worst of the two live7 runs (5.5 s / 9.7 s) |
| `app_launch_s` | 18.9 | s | Settings tap → screen settled, worst of the two live7 runs (10.4 s / 18.9 s) |
| `panic_count` | 0 | count | PLAN-V2 R8: a clean run has no panic |
| `hfs_errors` | 0 | count | PLAN-V2 R8: a clean run has no HFS damage |

Not yet measured (the gate skips them until a baseline is published):

| Metric | Why no baseline yet |
| --- | --- |
| `boot_to_lock` | Lock-screen time was never isolated from the 38-min boot arc |
| `resume_s` | Resume is known fast (first frame ~25 s after process start, §6) but was never timed end-to-end |
| `scroll_fps` | No scroll measurement exists yet — needs a scripted scroll + framebuffer sampling |
| `host_cpu_seconds_per_boot` | No host-side CPU accounting was collected during a boot |

Reading: the 38-minute boot is dominated by the §7 stall, not by TCG speed,
so the first baseline improvements should come from the stall fixes (LS
pre-seed, gestalt stand-in, pre-created containers), not from faster
translation. Re-measure after each S1 item lands and update this table and
`docs/metrics-baseline.json` together.

## 7. Fix the stalls before optimising anything else

Measured boot arc today: 5 min → crash, ~19 min stalled in
SpringBoard → lsd → MobileGestaltHelper, ~38 min interactive. Most of that is
*blocking on services that never answer*, not arithmetic. Pre-created
containers, LaunchServices pre-seed and a stand-in gestalt helper should take
cold boot to ~10 min with no TCG work at all.

---

## The hardware ceiling

| Host | Accelerator | Boot → usable |
| --- | --- | --- |
| i5-10300H (yours) | TCG | 8–12 min cold, seconds from snapshot |
| Snapdragon X (Windows-on-ARM) | WHPX | 1–3 min |
| Apple Silicon Mac | HVF | ~90 s |
| ARM64 Linux (KVM) | KVM | 1–3 min |

Cross-ISA emulation of a modern OS on a 4-core laptop is the ceiling; the
items above move you along it, they do not remove it.

## If you need real speed on this laptop today

- **Cloud/streaming** is the honest answer: run the emulator where the
  hardware matches (Apple Silicon Mac mini, or an ARM64 Linux VM with KVM)
  and stream the screen to Windows. Our viewer already speaks QMP, so it can
  attach to a remote host over SSH/port-forward.
- **For app development only** (not real iOS userland): an x86 macOS VM on
  Windows with Xcode's iOS Simulator runs near-native, but it is the
  Simulator, not SpringBoard — different product, much faster.

## Sources

- Linaro, *QEMU: A Tale of Performance analysis* (2025-01-14) — profiling an
  aarch64 Android guest on x86-64 TCG, the missing-ISA-flags build fix, and
  the boot-time methodology: https://www.linaro.org/blog/qemu-a-tale-of-performance-analysis/
- Linaro wiki, *Android/QEMU boot time analysis* — the exact QEMU/QEMU-boot
  measurement recipe (perf + flamegraphs, `perf record -F 300`):
  https://linaro.atlassian.net/wiki/spaces/QEMU/pages/29465968650/Android+QEMU+boot+time+analysis
- QEMU docs, *Multi-threaded TCG* — MTTCG rules, `thread=multi`, and why
  `-icount` forces single-threaded:
  https://www.qemu.org/docs/master/devel/multi-thread-tcg.html
- Ubuntu, *Profile-guided optimization: a case study* — the PGO build recipe
  worth copying for our QEMU build: https://ubuntu.com/blog/profile-guided-optimization-a-case-study
- Parker, *Boosting Cross-Architectural Emulation Performance by Foregoing the
  Intermediate Representation Model* (2025) — a direct-translation prototype
  reported at up to 35× vs TCG, i.e. the theoretical headroom above QEMU's
  IR-based translator: https://arxiv.org/html/2501.03427
- Android Emulator internals, ch. 5 *CPU Acceleration* — why guest/host ISA
  match is the deciding factor and WHPX/AEHD/KVM/HVF all require it:
  https://aospbooks.github.io/android-emulator-internal-book/05-cpu-acceleration/
