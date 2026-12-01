# PLAN v2 — a real, usable iOS emulator on Windows

2026-12-01. Supersedes `docs/PLAN-REAL-IOS-EMULATOR.md` (kept for history).
Merges the research (`docs/RESEARCH-PERFORMANCE.md`) and the measured baseline.

Assumption for all numbers: x86-64 Windows laptop, Intel i5-10300H
(4 cores / 8 threads, 2.5 GHz), unless marked otherwise. Guest: iOS 16.7.16
(20H392) iPhone X userland, arm64, 2 vCPU.

---

## 1. What changed since v1

1. **Performance has a real ladder now** (not "make it faster"): free wins
   (S1), published mixed-mode shared-library acceleration inside QEMU (S2),
   and a ready arm64→x86-64 JIT to integrate (S3: dynarmic), estimated at
   3–6 months instead of 1–2 person-years.
2. **Component reuse decided**: we integrate `dynarmic` (BSD-0) rather than
   writing a translator, and we copy the LCTES-2024 mixed-mode technique
   (2.7–6.3× average on library-heavy code).
3. **Two components we wrote are deleted**: our QMP `pmemsave` viewer is
   replaced by QEMU's own display path (or VNC), and cold boot is replaced by
   `savevm`/`loadvm` resume.
4. **The stall hypothesis is closed**: the dead-port "eat" trace showed all
   eaten messages are 52-byte notify registrations, so the 19-minute stall is
   a *delivered request with no reply*, not a dead port. The fix is to make
   the service answer (gestalt stand-in) and pre-create what it would have.

---

## 2. Definition of done

| # | Requirement | Target |
| --- | --- | --- |
| R1 | Install on Windows, build image from the user's own IPSW | < 45 min, wizard |
| R2 | Cold boot → home screen | ≤ 10 min (S1) / ≤ 3 min (S3) |
| R3 | Normal start (resume) | ≤ 30 s |
| R4 | Unlock, tap, scroll, type | no dropped input |
| R5 | Open Settings and Safari, navigate 3+ screens | works |
| R6 | Screenshot, clipboard, file drag-in | works |
| R7 | Clean shutdown; state preserved across restarts | works |
| R8 | 60-minute soak: no panic, no HFS+ damage, no daemon spiral | clean |
| R9 | Recover from a wedged VM in one click | works |
| R10 | Export a log bundle | one click |
| R11 | Unsupported features stated in the UI | accurate |
| R12 | Same build on x86-64 and ARM64 Windows | both |

---

## 3. Repositories (everything we use)

### 3.1 Ours

| Repo | Contents | Licence | Status |
| --- | --- | --- | --- |
| **`albrans1bas-beep/ios-sweet`** `D:/projects/ios-sweet` | XNU patch series (0001–0096+), shim, `tools/` (mkadt, mkpayload, mkiosroot, sweet-root-tweaks, qemu-sweet, sweet-input, sweetlog-extract, mgprobe, patch-ios-dsc), CI (`xnu.yml`, `rootfs.yml`, `mgprobe.yml`), `docs/` | ours | **active** |
| **`ios-sweet-qemu`** (create) | Our QEMU fork: `qemu-vphone` tree + our patches (panel profile, TCG tuning, display default, later `accel/dynarmic`), vendored `dynarmic` | GPLv2 (QEMU) | create at S1 |
| **`ios-sweet-runner`** (create, or `runner/` here) | Windows product: launcher, IPSW wizard, settings, recovery, log export, packaging | ours | create at M3 |

### 3.2 Adopted (with licence and role)

| Repo | Role | Licence | Risk |
| --- | --- | --- | --- |
| **[`dynarmic/dynarmic`](https://github.com/dynarmic/dynarmic)** | arm64→x86-64 JIT for S3 (`accel/dynarmic`) | **BSD-0** | low — production JIT, has SMC/exception/page-table APIs |
| **[`YahiaAngelo/qemu-vphone`](https://github.com/YahiaAngelo/qemu-vphone)** (`vphone`) | QEMU base: 10.2.2 + iOS TCG work (16 KiB pages, RAS, indirect-branch cache) + apple-silicon devices | GPLv2 | medium — needs nettle ≥ 3.10 to build (one step from done) |
| **[`YahiaAngelo/vphone-linux`](https://github.com/YahiaAngelo/vphone-linux)** | Reference for GPU/SEP later (`reims-vgpu`, `metal2vulkan`) | GPLv2 | reference only |
| **`apfs-fuse`** | APFS DMG extraction from the user's IPSW (already in CI) | GPLv2 | stable |
| **`lzfse`** | Required by `hw/arm/apple-silicon/boot.c` | BSD-3 | stable |
| **[`sloppyman2567/bifrost-emu`](https://github.com/sloppyman2567/bifrost-emu)** | FrostJIT: **reference only** — design of IR→SSA, block chaining, and its verify-against-interpreter harness | Unlicense | high if used as a backend (missing exceptions, SMC, ASIDs, spilling) |
| **[`dslsdzc/a64tox64`](https://github.com/dslsdzc/a64tox64)** | Curated arm64→x86-64 DBT paper list + reference trees | — | reading list |
| **`linux-arm64` guest images** (for S3) | Proving ground: validate `accel/dynarmic` on an arm64 Linux guest *before* iOS | GPLv2 | de-risking step |

### 3.3 Explicitly rejected

- **`pound-emu/ballistic`** — GPLv2 *and* incomplete (Tier-2 missing); the
  licence would infect our tooling, and it has no exception handling yet.
- Any closed-source or fake "iOS emulator" (iPadian and similar).

### 3.4 Layout we will build

```
ios-sweet/                       kernel + tools + CI (small, stays fast to clone)
ios-sweet-qemu/                  QEMU fork
├── (qemu-vphone tree)
├── patches/sweet/*.patch        our QEMU-side patches
├── subprojects/dynarmic/        BSD-0 submodule
└── accel/dynarmic/              MMU, exceptions, TB cache glue
ios-sweet-runner/                Windows app (M3)
```

---

## 4. Architecture

```
 user IPSW ──► ios-sweet image builder ──► rootfs.img (HFS+)
 kernel CI ──► kernel + ADT ──► payload.bin ──┴─► QEMU (virt) ──► window
                                                     │
                                     accel: tcg (now) → dynarmic (S3)
```

Accelerator tracks (same payload, runtime choice):
- **A**: x86-64 Windows + TCG — shipped baseline (S1–S2).
- **B**: ARM64 Windows + WHPX — near-native, one boot test to green-light.
- **C**: run on an ARM host, stream to Windows — immediate "MacBook result".

---

## 5. Performance ladder (what you get, when)

| Stage | Content | Cold boot → usable | Resume | Tap | App opens | Scroll | Effort |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **S0 now** | stock QEMU 8.2, custom viewer, stalls | ~38 min | 38 min | 1–3 s / nothing | never | <5 fps | — |
| **S1 free wins** | stalls fixed (containers, LS pre-seed, gestalt stand-in), own build (`-march=native`, LTO, PGO), `tb-size=4096`, QEMU display path, `savevm` resume, panel 750×1334 | **~10 min** | **10–30 s** | 1–2 s | 10–25 s | 12–18 fps | 2–3 wk |
| **S2 mixed-mode libs** | LCTES-2024 style native redirection for libm/zlib/SQLite/crypto | ~7–8 min | 5–20 s | <1 s | 6–15 s | 18–25 fps | +3–6 wk |
| **S3 dynarmic** | `accel/dynarmic` replaces TCG translation | **2–3 min** | 3–10 s | instant | 2–5 s | 40–60 fps | +3–6 months |
| **S4 tuning** | peephole/fusion, NEON→AVX2 (saSLP) on top of S3 | ~1.5–2 min | instant | instant | 1–3 s | ~60 fps | open |
| **H ARM host** | same payload on M-series/Snapdragon X, streamed | ~1–1.5 min | 10–30 s | instant | 1–2 s | 60 fps | days |

---

## 6. Workstreams

### W1 Kernel (2 d) — nearly done
Panel profiles as boot-args (`sweet_panel=1125x2436|750x1334|563x1218`),
watchdog so a hang is recoverable, keep the patch series green.

### W2 Devices (8 d)
virtio-net → `ue0` + host NAT and a reachability stub ("online"), battery/
thermal/power stubs, silent audio sink. Exit: no hardware-query timeouts in
the first 5 minutes.

### W3 Services (12 d) — **the blocker, in flight**
1. Pre-create app data containers at build time — *done, verifying*.
2. LaunchServices pre-seed + "warm image" (seed once at build time).
3. **`sweetgestalthelp`**: signed arm64 daemon answering
   `com.apple.mobilegestalt.xpc` from a static d22ap table.
4. Fallback: DSC-patch the client stub to return plausible values without
   blocking.
Exit: tap → Settings opens ≤ 60 s; boot-to-UI ≤ 10 min on x86.

### W4 Graphics & performance (10 d + S2/S3)
- S1: 750×1334 default, RGB565, present every 2nd–3rd frame, animations
  trimmed, measurements wired in.
- S2: implement the LCTES mixed-mode redirection for 3–4 leaf libraries.
- S3: `accel/dynarmic` in `ios-sweet-qemu`, validated on an arm64 Linux guest
  first (same virt machine, no iOS complexity).
- L2 GPU (research, later): `reims-vgpu` + `metal2vulkan` from vphone.

### W5 Input & host integration (8 d)
On-screen keyboard, host keyboard passthrough, clipboard, drag-and-drop into
`/var/mobile/Media`, gesture polish (edge-back, long-press, pinch).

### W6 Image builder & installer (12 d)
`SweetRunner.exe`: IPSW wizard, resumable verification, image cache, settings
(RAM/CPUs/panel), Play/Pause/Reset, snapshot management, log export.
Windows-side image build via WSL `hfsplus-tools` when available; otherwise
pre-built-image download (no Apple bits redistributed).

### W7 Observability & recovery (6 d)
Ring dump, QEMU log, screenshots, config → one zip. Overlay rollback and
"reset to clean image". Boot-time report in the UI.

### W8 Toolchain bridge (optional, 15 d)
`sweetctl` (install/launch/screenshot/log), guest bridge over virtio-console,
Swift-for-Windows + SDK headers from the user's IPSW.

### W9 QA/CI (continuous, 3 d setup)
Every image build: boot, unlock, tap, assert `exec <App>`, collect logs, fail
on panic/corruption. Nightly 60-min soak. Regression gate on the metrics in §7.

### W10 Docs & release (5 d)
Quick start, troubleshooting, per-track performance expectations, legal notice.

### W11 Licensing & packaging (2 d)
GPLv2 compliance for the QEMU fork (source offer + notices), BSD-0 notice for
dynarmic, checksums, signed release artifacts.

---

## 7. Measured gates (no projections in releases)

Emitted by the harness on every build, published in `docs/PERFORMANCE.md`:

`boot_to_lock`, `boot_to_home`, `resume_s`, `tap_latency_ms`,
`app_launch_s`, `scroll_fps`, `host_cpu_seconds_per_boot`, `panic_count`,
`hfs_errors`.

Fail the build when `boot_to_home`, `tap_latency_ms` or `app_launch_s`
degrade > 20 % versus the previous release.

---

## 8. Milestones

| M | When | Deliverable | Gate |
| --- | --- | --- | --- |
| **M0** | +1 wk | containers + LS pre-seed + gestalt stand-in | CI: tap → `exec Preferences`; boot-to-UI ≤ 12 min |
| **M1 (S1)** | +3 wk | S1 complete: free wins, resume, panel, display path, input polish | boot-to-UI ≤ 10 min, resume ≤ 30 s, R4–R6 |
| **M2 (S2)** | +8 wk | mixed-mode libraries shipped behind a flag | ≥ 1.3× on UI paths vs S1 |
| **M3 v1.0** | +10 wk | installer, recovery, logs, docs, licence notices | R1, R7–R11 on a clean Windows VM |
| **M4 (S3 alpha)** | +20 wk | `accel/dynarmic` on Linux arm64 guest, then iOS | boot ≤ 5 min, scroll ≥ 30 fps |
| **M5 (S3 beta)** | +30 wk | dynarmic default on x86; TCG fallback | boot ≤ 3 min, R12 both archs |
| **H** | on demand | ARM host + streaming viewer | near-native |

Critical path: **W3 → W4/S1 → W6**. S2 and S3 run in parallel once S1 lands.

---

## 9. Risks

| # | Risk | Prob | Impact | Mitigation | Trigger |
| --- | --- | --- | --- | --- | --- |
| 1 | gestalt stand-in won't speak the XPC wire format | med | high | DSC stub returns plausible values without blocking | 3 failed attempts |
| 2 | LaunchServices pre-seed rejected | med | high | warm image: seed once at build time | DB parse errors |
| 3 | dynarmic system-mode glue (MMU/exceptions/SMC) harder than expected | med | high | prove on arm64 **Linux** guest first | >6 weeks without a Linux boot |
| 4 | PAC/arm64e instructions in userspace | med | med | probe which PAC opcodes actually execute; implement or NOP with proof | SIGILL in guest |
| 5 | mixed-mode ABI mismatch on Apple libs | med | med | start with pure-compute libs (libm, zlib, sqlite) | marshalling faults |
| 6 | HFS+ corruption on hard kill | med | high | overlay mandatory, journal replay, reset button | any `hfs_swap_BTNode` |
| 7 | TCG/IOS still too slow for comfort | high | med | S2/S3, route H, expectations in UI | R2 missed twice |
| 8 | QEMU GPLv2 compliance slip | low | high | separate repo, notices, source offer | release audit |
| 9 | Apple software redistribution | certain | legal | user-supplied IPSW only | packaging slip |

---

## 10. Next ten working days

1. M0: verify container fix in the in-flight CI run; add LS pre-seed; start
   `sweetgestalthelp` (build + install + launchd job).
2. Create **`ios-sweet-qemu`**: import `qemu-vphone` + our patches; fix the
   nettle-3.10 install so CI can build it (this unblocks S3).
3. S1 items: `sweet_panel` boot-arg + 750×1334 profile; switch the viewer to
   QEMU's display path; add `savevm`/`loadvm` and a `--resume` switch.
4. Add the metric harness and publish the first measured baseline table.
5. Create `ios-sweet-runner` skeleton with the wizard + Play/Reset buttons.

## 11. Open questions for the owner

1. Is an **ARM64 Windows machine** (or a Mac) reachable? Decides track B/C.
2. Which **IPSW** is the reference image for the builder?
3. Is **GPLv2** acceptable for the shipped QEMU binary (needed either way)?
4. Do you want the **Windows app** first (M3) or the **speed** track first (M2/S3)?
