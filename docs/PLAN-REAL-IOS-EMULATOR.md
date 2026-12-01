# Plan: a real iOS emulator on Windows

Written 2026-12-01. Supersedes the phase sketch in `PHASES.md` (which stays
for history). Everything below is grounded in the measured state of this
tree, not in aspiration: every claim in §2 was observed on a boot we ran.

---

## 0. Executive summary

We ship **Sweet Runner**: a Windows application that boots *real* iOS 16
(XNU + the iPhone X userland, firmware 20H392) inside QEMU, lets the user
unlock it, run apps, and drive it with mouse/keyboard, and survives normal
use without corrupting its disk.

Two speed tracks, same payload:

* **Track A (x86-64 Windows + TCG)** — works today, patient-mode speed.
  This is v1.0's baseline and is *guaranteed deliverable*.
* **Track B (Windows on ARM + WHPX)** — hardware-virtualised, near-native.
  Same `-M virt` payload, different accelerator. Contingent on hardware.

Permanent limits, stated up front: **no Metal/GPU acceleration**, no SEP /
Face ID, no baseband, no Apple activation against Apple's servers. We do not
ship Apple's software; the user supplies their own IPSW/root image and our
tooling builds the bootable image on their machine.

Target dates are relative to **T0 = the week of 2026-12-01**:

| Milestone | Week | Result |
| --- | --- | --- |
| M0 | T0+1 | Taps open apps; the 19-minute stall is gone |
| M1 | T0+4 | Usable UI: lock screen, apps, typing, screenshots |
| M2 | T0+6 | Speed: 2–4× UI, TCG tuning, boot-time budget |
| M3 | T0+10 | **v1.0 product**: installer, image builder, recovery, docs |
| M4 | T0+13 | Fast track (WHPX on ARM64 Windows, or remote streaming) |
| M5 | optional | GPU spike → Metal path (research, not promised) |

---

## 1. Definition of done

A release counts as done when a Windows user, with no terminal, can:

| # | Requirement | Target |
| --- | --- | --- |
| R1 | Install the app, point it at their own IPSW, build the image | < 45 min, one screen |
| R2 | Cold boot to lock screen | ≤ 8 min (Track A) / ≤ 2 min (Track B) |
| R3 | Unlock by swipe; no dropped or misplaced input | 100 % of gestures |
| R4 | Open Settings and Safari, navigate 3+ screens each | works |
| R5 | Type text (on-screen keyboard + host keyboard), copy/paste | works |
| R6 | Take a screenshot; drag a file into the VM | works |
| R7 | Pause/resume; shut down cleanly; next boot keeps app state | works |
| R8 | 60-minute soak with no panic, no HFS+ journal damage, no daemon spiral | clean |
| R9 | Recover from a wedged VM (reset to last snapshot, one button) | works |
| R10 | Export a log bundle that lets us diagnose a failure | one click |
| R11 | Unsupported things are *stated in the UI*, not hidden | documented |
| R12 | Same build runs on x86-64 and ARM64 Windows | both |

Acceptance tests T1–T12 in §9 map 1:1 onto R1–R12.

---

## 2. Baseline: measured today

| Area | State | Evidence |
| --- | --- | --- |
| Kernel | Boots, 96-patch series, panel 1125×2436 | boots in CI + locally |
| Userland | launchd → backboardd → SpringBoard | ring log |
| Lock screen | Composites; swipe unlocks | verified, frame 9.6 %→18.5 % lit |
| Home screen | Draws; icon grid math broken | SpringBoard `UICollectionViewFlowLayout` warnings |
| Touch | End-to-end verified (host → guest HID) | `SWEET HID: touch 0 down at …` |
| Viewer input | Fixed 2026-12-01 (was silently dropped) | commit `0cdf917` |
| App launch | **Fails**: tap → `exec xpcproxy` → nothing | ring log, no `exec Preferences` |
| Stall | ~19 min SpringBoard→lsd→MobileGestaltHelper | symbolicated stacks |
| Boot arc (2 vCPU) | 5 min crash, 19 min self-wake, 38 min interactive | timed runs |
| GPU | None; CPU compositing into guest memory | no AGX device in ADT |
| Disk | HFS+ in qcow2 overlay; `--overlay` mandatory | corruption seen without it |

---

## 3. Architecture and the track decision

```
 user IPSW ──► image builder (Windows) ──► rootfs.img (HFS+)
                                              │
 kernel CI ──► kernel + ADT ──► payload.bin ──┴──► QEMU (virt) ──► window
```

The payload is board-agnostic (standard `-M virt`, virtio devices), so the
accelerator is a runtime choice:

| Track | Host | Accelerator | Expected | Gate |
| --- | --- | --- | --- | --- |
| A | x86-64 Windows | TCG (`thread=multi`, `tb-size=2048`) | 10–50× slower than device | guaranteed |
| B | **ARM64 Windows** (Snapdragon X etc.) | WHPX | ~1–3× slower | one boot test |
| C | x86 Windows + fast host | stream from Mac/KVM box | near Track B | if no ARM64 hardware |

**Decision rule:** Track B is green-lit only if a single WHPX boot of the
existing payload reaches the lock screen in ≤ 2 min. If the hardware is not
available, M4 delivers Track C instead, and Track A remains the shipped
product.

---

## 4. Workstreams

Effort is in focused working days for one developer (with agent assistance).

### W1 — Boot chain and kernel (mostly done, 2 d)
* Keep the patch series green in CI on every change.
* Panel profiles as kernel boot-args: `sweet_panel=1125x2436|750x1334|563x1218`.
* Watchdog/timeouts: make guest hangs recoverable instead of fatal.
* Exit: three panel profiles boot; no new panics over 10 boots.

### W2 — Device model (8 d)
* virtio-net → `ue0` (loopback + host NAT) so `NSURLSession` stops hanging
  on "no route"; stub reachability as "online".
* Battery/thermal/power-source stubs so UIKit stops querying hardware that
  isn't there.
* Audio: silent ALSA-free sink (avoid audio stalls), optional later.
* Exit: no repeated `Failed to Soft Linked` / hardware-query timeouts in the
  first 5 minutes of a boot log.

### W3 — Core services (12 d) — **the current blocker**
1. Pre-create app data containers at build time (built 2026-12-01).
2. Pre-seed LaunchServices records for the kept bundles so `LSCopyServerStore`
   answers from disk instead of a blocked XPC.
3. **Stand-in `MobileGestaltHelper`**: signed arm64 daemon in the image that
   `bootstrap_check_in("com.apple.mobilegestalt.xpc")` and answers
   `MGCopyAnswer` from a static d22ap table. Removes the 19-minute stall at
   its source.
4. Fallback if the XPC wire format resists: DSC-patch the client stub to
   return a plausible value *without blocking*.
5. Sandbox: keep the permissive profile; log every denial we must allow.
* Exit: tap → Settings opens within 60 s; boot-to-UI ≤ 8 min on x86.

### W4 — Graphics and performance (10 d)
* L0 baseline: CPU compositing (today).
* **L1 (guaranteed):** smaller panel profile default 750×1334, RGB565 output,
  viewer presents every 2nd–3rd frame, animation/wallpaper motion trimmed via
  build-time defaults. Exit: scroll Settings ≥ 15 fps.
* Instrumentation: per-frame cost, QEMU thread CPU profile, boot-time budget
  in CI (fail if regression > 20 %).
* L2 (M5, research): `reims-vgpu` + `metal2vulkan` port. Not promised.

### W5 — Input and host integration (8 d)
* On-screen keyboard (UIKit sees a hardware keyboard today).
* Host clipboard ↔ guest pasteboard; file drag-and-drop into `/var/mobile/Media`.
* Gesture polish: edge-swipe back, long-press, two-finger pinch.
* Exit: type a URL in Safari using the host keyboard; paste into Notes.

### W6 — Image builder and installer (12 d)
* `sweetbuilder`: takes the user's IPSW (or a pre-extracted root), produces
  `rootfs.img`, applies our tweaks, verifies checksums, resumable.
* `SweetRunner.exe` (Python + tkinter or .NET tray UI): pick image, boot,
  window with bezel, Play/Pause/Reset, logs, settings (RAM, CPUs, panel).
* First-run wizard; per-version image cache; disk-space guard.
* Exit: R1, R7 pass on a clean Windows VM.

### W7 — Observability and recovery (6 d)
* Log bundle: ring dump, QEMU log, screenshots, config — one click.
* Snapshot/rollback of the overlay; "reset to clean image" button.
* Boot-time report (time to each milestone) shown in the UI.
* Exit: R9, R10 pass.

### W8 — Toolchain bridge (later, 15 d, optional for v1)
* `sweetctl`: install/launch/uninstall app, screenshot, log, crash.
* Guest-side bridge daemon over virtio-console.
* Swift-for-Windows + SDK headers from the user's IPSW; Hello-World template.
* Exit: build a UIKit app on Windows, install it, see it launch.

### W9 — QA and CI gates (continuous, 3 d setup)
* Every image build: boot, unlock, tap an app, assert `exec <App>` (added
  2026-12-01), collect logs, fail on panic/corruption.
* Nightly soak (60 min) on both accelerators.
* Release signing of our tooling; checksums; changelog.

### W10 — Documentation and release (5 d)
* Quick start, troubleshooting, "what doesn't work and why", performance
  expectations per track, legal notice (no Apple software shipped).
* Exit: a stranger can follow the quick start unaided.

---

## 5. Milestones, deliverables, gates

### M0 — "taps open apps" (T0+1, ~5 d)
Deliver: container pre-seed + LaunchServices pre-seed + gestalt stand-in;
CI tap-and-assert gate.
Gate: `exec Preferences` appears after a CI tap; boot-to-UI ≤ 12 min.

### M1 — "it is usable" (T0+4, +3 weeks)
Deliver: W4-L1 panel/frame work, W5 input, W2 net stubs, launcher skeleton.
Gate: R3, R4, R5, R6 pass on x86.

### M2 — "it is fast enough" (T0+6, +2 weeks)
Deliver: TCG tuning port (16 KiB pages, RAS, IBC), panel default 750×1334
*or* 1125×2436 at user's choice, boot-time budget in CI.
Gate: R2 at ≤ 8 min; Settings scroll ≥ 15 fps; UI actions ≤ 30 s.

### M3 — "v1.0 product" (T0+10, +4 weeks)
Deliver: W6 installer + image builder, W7 recovery/logs, W10 docs, signed
release artifacts.
Gate: R1, R7, R8, R9, R10, R11 pass on a clean Windows VM (x86).

### M4 — "fast track" (T0+13, +3 weeks, hardware-dependent)
Deliver: Track B (WHPX on ARM64 Windows) or Track C (streaming host).
Gate: R2 ≤ 2 min; R12 on both architectures.

### M5 — "GPU research" (optional, 2 d spike + 6–10 weeks if green-lit)
Deliver: measured CPU-compositing share; L2 go/no-go; if go, Metal path.
Gate: spike report with numbers; no promise beyond it.

---

## 6. Schedule at a glance

```
T0+1   M0  apps open, stall gone
T0+2..4    M1  usable UI (input, panel, net)
T0+5..6    M2  speed work + boot budget
T0+7..10   M3  installer, recovery, docs  -> v1.0
T0+11..13  M4  fast track -> v1.1
optional   M5  GPU spike / Metal
```

Critical path: **W3 (services)** → **W4 (perf)** → **W6 (installer)**.
Everything else can slide without moving v1.0.

---

## 7. Risk register

| # | Risk | Prob. | Impact | Mitigation | Trigger |
| --- | --- | --- | --- | --- | --- |
| 1 | Gestalt XPC stand-in won't speak the wire format | med | high | fallback DSC stub returning plausible values | 3 failed attempts |
| 2 | LaunchServices pre-seed rejected (checksums/DB version) | med | high | let lsd seed once at build time ("warm image") | DB parse errors |
| 3 | TCG still too slow for comfort | high (x86) | med | Track B/C; state expectations in UI | R2 miss twice |
| 4 | No Metal means some apps refuse to launch | high | med | documented limitation; prefer UIKit apps | app crash in Metal init |
| 5 | HFS+ corruption on hard kill | med | high | overlay mandatory, journal replay, reset button | any `hfs_swap_BTNode` line |
| 6 | Daemon cascade (jettison/watchdog spirals) | med | med | stub the failing services; rate-limit jetsam | ring shows repeated EXIT sig 9 |
| 7 | ARM64 Windows hardware/WHPX unavailable | med | med | Track C streaming | no test machine by T0+11 |
| 8 | Apple software redistribution | certain | legal | user-supplied IPSW only; no Apple bits in releases | any packaging slip |

---

## 8. Legal and compliance

* We ship: kernel source + patches, QEMU integration, tools, docs.
* We never ship: IPSW, dyld shared cache, Apple frameworks, or a built root
  image. The builder runs on the user's machine against the user's file.
* No Apple activation, no App Store purchases, no iCloud: substituted with a
  local catalog and documented as such.

---

## 9. Acceptance tests (release gates)

| Test | Steps | Pass condition |
| --- | --- | --- |
| T1 | Fresh install, build image from IPSW | completes, checksums verify |
| T2 | Cold boot | lock screen within budget |
| T3 | 20 swipes/taps at random points | all delivered (ring shows 20) |
| T4 | Unlock, open Settings, navigate General→About→back | 3 screens, no hang |
| T5 | Open Safari, type URL with host keyboard, load a local page | page renders |
| T6 | Screenshot; drag a PNG into the VM | file visible in Files/Safari upload |
| T7 | Pause/resume; clean shutdown; reboot | app state preserved |
| T8 | 60-minute soak with scripted taps | no panic, no journal damage |
| T9 | `kill -9` the VM; restart; "reset to clean" | recovers, image intact |
| T10 | Export log bundle | contains ring, qemu log, screenshots |
| T11 | UI lists unsupported features | visible, accurate |
| T12 | Same release on ARM64 Windows | boots with WHPX |

---

## 10. What each milestone gives the user

* **M0** — the icons you tap actually open.
* **M1** — a phone you can use: unlock, browse Settings and Safari, type, take
  screenshots, drag files in.
* **M2** — the same, but the waits are seconds instead of minutes, and the
  emulator reports its own boot timings.
* **M3** — a Windows product: installer, wizard, recovery, log export, docs;
  no terminal needed, nothing Apple shipped.
* **M4** — near-native speed if an ARM64 Windows machine is available (or
  streaming from one).
* **M5** — only if the spike says so: a Metal path, unlocking animation-heavy
  and GPU-dependent apps.

---

## 11. Next ten working days (concrete)

1. Finish M0's container pre-seed (CI run in flight) and verify
   `exec Preferences` in the smoke log.
2. Add LaunchServices pre-seed to `mkiosroot.sh`; add the warm-image option.
3. Build and install `sweetgestalthelp` (arm64, signed, launched by launchd,
   answers `MGCopyAnswer`); measure boot-to-UI before/after.
4. Add the boot-time budget gate to CI (fail if boot-to-UI regresses 20 %).
5. Start W4-L1: `sweet_panel` boot-arg + 750×1334 profile + viewer frame
   pacing; measure fps while scrolling.

What I need from you: (a) whether an ARM64 Windows machine is reachable, and
(b) an IPSW (or already-extracted root) you want as the reference image —
everything else I can drive from CI.

---

## 12. Permanent limitations (repeat them in the UI)

No Metal/GPU acceleration · no SEP/Face ID/Keychain attestation · no
baseband/cellular or real Wi-Fi · no Apple activation or App Store · camera,
GPS, sensors are stubs · performance on x86 is 10–50× slower than a device ·
Apple software is never distributed by us.
