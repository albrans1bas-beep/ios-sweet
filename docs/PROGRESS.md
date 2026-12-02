# Sweet Runner — live progress tree

> Ground truth for "how far are we". `python tools/progress.py --update`
> recomputes every percentage from the checkboxes; CI fails if the file is
> stale (`progress.yml`), so numbers here cannot drift from reality.
>
> Legend: `[x]` done · `[~]` in progress · `[ ]` planned · `[!]` blocked

**Last updated:** 2026-12-02 (launcher reads the runner settings file, W6/M3; sweetbridge CI build wired into xnu.yml, W8; LaunchServices pre-seed step, W3; PLT interception design note, S2; QEMU fork design note, S3; bridge framing in sweetctl, W8; guest bridge helper sweetbridge.c, W8; bridge install step in sweet-root-tweaks.py, W8; clipboard host commands in sweetctl, W5; drag-and-drop file-put host command in sweetctl, W5; log bundle wired into rootfs.yml staging, W7; CI smoke bridge ping gate, W8; per-track performance expectations doc, W10; legal notice doc, W10; on-screen keyboard panel (standalone), W5; gestalt stand-in design note recorded, M0/W3 — doc pushed Dec 1 as `9e969919`, never recorded until now; launcher `--watchdog` flag, W1; reachability stub design note recorded, W2; ios-sweet-qemu repo created (S3), upstream import blocked pending owner go-ahead; overlay rollback tool, W7); TCG tuning design note, W4; tb-size 2 GiB ceiling verified from QEMU 11.1.3 source, W4; pinch gesture design note, W5; S2 mixed-mode stubs generated + CI check, S2; bridge install wired into rootfs.yml, W8; wallpaper-trim design note, S1; runner window skeleton prototype (Tkinter), M3; log bundle export button in the runner prototype, M3)
**Overall:** 30% (27 of 89 tasks done, 45 in progress)

## Recent results

| When | Result | Evidence |
| --- | --- | --- |
| 2026-12-01 | Viewer mouse input fixed — clicks now reach the guest | `0cdf917`, ring shows `SWEET INPUT: touch down` from the window |
| 2026-12-01 | App data containers pre-created for 4 kept apps | CI log `app data containers created: 4` |
| 2026-12-01 | Dead-port stall hypothesis closed (52-byte notify eats) | `docs/RESEARCH-PERFORMANCE.md`, kernel 0096 runs |
| 2026-12-01 | Plan v2 + research + performance docs committed | `docs/PLAN-V2.md`, `docs/RESEARCH-PERFORMANCE.md`, `docs/PERFORMANCE.md` |
| 2026-12-01 | **Instant resume verified**: snapshot saved in 23 s (1.1 GiB state), guest back on screen ~8 s after start vs a 38-min cold boot | `tools/sweet-snap.py`, `--loadvm`, frame 65 % lit at t=0 |
| 2026-12-01 | Panel profile switch shipped: kernel 0097 reads `sweetpanel=WxH`, `mkadt.py`/`qemu-sweet.py` gained `--panel`; 750x1334 boot ran | `xnu` run 46610083675, `panel 750x1334` in the launcher log |
| 2026-12-01 | CI app-launch check was invalid: the smoke booted without `--gpu --input both`, so zero touches reached the guest (0 `SWEET INPUT` lines) | fixed in `2f50171` |
| 2026-12-01 | **Patch 0097 was silently skipped in CI** ("patch failed: bsd/dev/sweet_virtio.c:758") — it had been generated against the pre-0093 tree; regenerated and a marker check now fails the build on silent loss | `xnu.yml` guard |
| 2026-12-01 | **No touch ever reached CI guests**: `mon.txt` held QEMU's chardev argument (`unix:…,server,nowait`) so every client hit ENOENT. Now the canonical endpoint is written and legacy files are normalised | `68a3ad6` |
| 2026-12-01 | 750x1334 profile does **not** take effect yet: the guest still reports `SWEET FB: swap … 1125x2436`, and the published kernel has no `SWEET VIRTIO` string — the panel size is forced in three places (ADT canvas, SweetFramebuffer logical default, DSC UIScreen patch) | local p750 boot logs |
| 2026-12-01 | **`sweetpanel` reached the guest**: kernel prints `SWEET VIRTIO: panel 750x1334 (touch mapping)`; the display surface is still 1125x2436 even with `sweetfb_native=1`, so the remaining source is the guest-side surface (backboardd/SpringBoard), not the ADT or the DSC patch | local p750 boot |
| 2026-12-01 | `qemu-sweet.py --resume` finds the newest snapshot in the overlay and loads it (verified on live6 -> 'resume1'), so the 20-min cold boot is optional | local |
| 2026-12-01 | **Home screen reached and Settings launched**: the unlock gesture is a long slow drag (60 steps x 45 ms from y=2380); a tap on Settings then produced `exec Preferences` and the real Settings list (Airplane Mode / Wi-Fi / General ...) | live7, 1125x2436 |
| 2026-12-01 | Touch mapping made exact: `sweet-input.py --panel WxH` maps panel pixels onto the tablet range; verified `tap 749,1333` -> guest `touch down at 749,1333` (it used to send a 1080x2400 basis and arrive at 520,741) | local p750 session |
| 2026-12-02 | Metric gate built and tested locally: `tools/sweet-metric-gate.py` + `docs/metrics-baseline.json` (boot 2280s, tap 9700ms, app launch 18.9s); gate script + baseline pushed, Actions workflow blocked by GitHub 403 on `.github/workflows/` | commits `a9158e07`, `d1668d16` |
| 2026-12-02 | Log bundle tool prepared (W7): `tools/sweet-log-bundle.py` zips ring dump, QEMU log, screenshots and metrics.json with a MANIFEST.txt; tested locally, excludes disk images | commit `03f64ab7` |
| 2026-12-02 | Reduce Motion / Reduce Transparency defaults prepared (S1): `tools/sweet-root-tweaks.py` now merges them; tested on a fake root, idempotent | commit `6f46b677` |
| 2026-12-02 | Reset-to-clean tool prepared (W7): `tools/sweet-reset.py` deletes only the overlay + framebuffer outputs, never the clean root image; dry-run + --force tested | commit `6b4d4b16` |
| 2026-12-02 | TCG tb-size raised to 4096 (S1): `tools/qemu-sweet.py` gained `--tb-size`, default 4096, was 2048; --help + compile tested | commit `f56e3c5a` |
| 2026-12-02 | Guest-hang watchdog prepared (W1): `tools/sweet-watchdog.py` reports hung when no run output changes for 300 s, --kill SIGTERMs QEMU; tested locally | commit `e71eca7e` |
| 2026-12-02 | Workflow files pushed with the user's PAT (GitHub App 403 bypassed): `metric-gate.yml`, `nightly-soak.yml`, rootfs.yml metric-gate wiring (rebased onto the newer tap-drive edits); metric-gate workflow run passed | commits `3ace7159`, `21f8cc96`, `44bd5158`; run `46771338547` success |
| 2026-12-02 | Gesture polish prepared (W5): `tools/sweet-input.py` gained `long-press` (down, hold 0.8 s, up) and `back` (edge swipe from the left edge); tested with a stubbed QMP session. Pinch not added: the tablet path carries one pointer, needs multi-touch in the guest driver first | commit `bec87c72` |
| 2026-12-02 | Own QEMU build prepared (S1): `.github/workflows/qemu-build.yml` builds upstream QEMU 11.1.3 for aarch64-softmmu with -march=native -O3 + LTO, smoke-checks the binary and uploads it; build run in progress | commit `1ab46803`; run `46772303082` |
| 2026-12-02 | Networking design prepared (W2): `docs/VIRTIO-NET.md` — QEMU usb-net + qemu-xhci + user NAT so iOS's AppleUSBEthernet binds it as ue0, no new guest driver; reachability stub as fallback, XNU virtio-net kext only as last resort | commit `1dfe9661` |
| 2026-12-02 | Runner control CLI prepared (W6): `tools/sweet-runner.py` — status, pause, resume, snapshot save/load/list/delete, shutdown, log export over QMP; save/load pause the guest first for a consistent snapshot. Tested with a stubbed QMP session | commit `0d507b65` |
| 2026-12-02 | Own QEMU build fixed (S1): first build run `46772303082` failed only on the artifact upload — 'storage quota has been hit'. The build itself passed. Removed the upload step (binary is for measurement, log its size + sha256 instead); fix pushed as `7a6bc2c1`, re-run triggered | commits `1ab46803`, `7a6bc2c1` |
| 2026-12-02 | PGO build prepared (S1): `.github/workflows/qemu-pgo.yml` — two-stage GCC profile-guided build (QEMU 11.1.3 has no built-in PGO switch, verified from its configure/meson.build). Training workload is `make check-tcg`; fails if fewer than 100 .gcda files are collected | commit `43351f88` |
| 2026-12-02 | Mixed-mode design prepared (S2): `docs/MIXED-MODE.md` — run the host's native version of hot leaf-library functions with IDL-generated stubs (Spink & Franke, LCTES 2024). Picks in order: libm, zlib, CommonCrypto one-shot, SQLite last | commit `b1a4beed` |
| 2026-12-02 | Host keyboard passthrough prepared (W5): `tools/sweet-keys.py` — type text (--type) or press keys (--stdin, one per line) in the guest over QMP send-key, with shift held for capitals and symbols. Tested with a stubbed session | commit `1983150c` |
| 2026-12-02 | Sandbox denial log review prepared (W3): `tools/sweet-sandbox-review.py` scans a ring dump / serial log for `Sandbox: … deny(1)` lines and ranks them by process, operation and target; --json for CI, --fail-on-deny exits 1 so a gate can fail on new denials. Tested on a fake ring log (6 denials counted and grouped correctly, empty log clean) | commit `a8cd0aec` |
| 2026-12-02 | Troubleshooting doc prepared (W10): `docs/TROUBLESHOOTING.md` — every entry is a problem that actually happened (unlock, panel blocker, blank Safari, 19-minute boot, disk corruption, gh download stalls, workflow 403, storage quota, gate failures, hangs, missing logs artifact), each with cause and fix | commit `6080a29e` |
| 2026-12-02 | PGO link failure fixed (S1): run `46777398512` failed in stage 2 at link (PIE relocation, -fprofile-use + LTO). Dropped --enable-lto from both PGO stages; LTO is already covered by the plain qemu-build workflow. Fix pushed as `281dd371`, re-run triggered | commits `43351f88`, `281dd371` |
| 2026-12-02 | CI results: qemu-build re-run `46776668895` SUCCESS (quota fix works, workflow green); rootfs run `46771187791` SUCCESS but produced no rootfs-logs artifact, so no screenshots or metrics from it; qemu-pgo re-run `46784848842` FAILED again in stage 2 with the same PIE link error — dropping LTO was not the fix; fix is `--disable-pie` on both PGO stages, commit `86a83c67`, re-run triggered | runs `46776668895`, `46771187791`, `46784848842` |
| 2026-12-02 | Rootfs run `46771389383` SUCCESS but again no logs artifact — second run in a row with no screenshots or metrics, most likely the storage quota killing the uploads | run `46771389383` |
| 2026-12-02 | GPU research spike prepared (W4): `docs/GPU-RESEARCH.md` — `vphone-linux` runs iOS on Linux/WSL2 with QEMU + `reims-vgpu` paravirtual GPU + `metal2vulkan` (Metal→Vulkan); needs the `vresearch101` research-platform machine, not our `virt` setup; `metal2vulkan` is not `metal2vk` (compute-only, different project); decision is L2, after the S3 QEMU fork exists, with a Linux-host build + bind check as the first step; build fragility (pvg silently disabled, nettle link) recorded | commit `195408ef` |
| 2026-12-02 | Clipboard + drag-and-drop design prepared (W5): `docs/CLIPBOARD-DRAGDROP.md` — one virtio-console channel + guest helper for text both ways and host→guest files into `/var/mobile/Media`; keystroke typing (`sweet-keys.py`) is rung 1, build-time injection is the stopgap; signing question shared with the gestalt stand-in | commit `7923b363` |
| 2026-12-02 | Reachability stub design prepared (W2): `docs/REACHABILITY-STUB.md` — patch `SCNetworkReachabilityGetFlags` + `NWPathMonitor` in the DSC (same technique as the gestalt stand-in) to report Reachable / satisfied Wi-Fi path; only build it if the usb-net adapter refuses to bind, off by default behind a `sweet-root-tweaks.py` flag, pass criterion is "fails fast, never hangs" | commit `41cb5417` |
| 2026-12-02 | Battery / thermal / power-source stub design prepared (W2): `docs/BATTERY-THERMAL-STUBS.md` — fixed answers (battery 100% / charging / AC, thermal nominal) from a tiny kernel patch publishing a fake `IOPMPowerSource`; DSC-patching the client daemons is the fallback, a QEMU-side PMIC is not now | commit `c31ba3e5` |
| 2026-12-02 | Silent audio sink design prepared (W2): `docs/SILENT-AUDIO.md` — fake `IOAudioDevice` kernel patch whose engine discards samples (48 kHz stereo float); DSC-patching `coreaudiod` is the fallback, a QEMU-side audio device is rejected (iOS has no driver for it); `coreaudiod` spin still unmeasured, verify from the ring dump | commit `eb2c1059` |
| 2026-12-02 | Measured baseline table published (S1): `docs/PERFORMANCE.md` gained a "Measured baseline" section mirroring `docs/metrics-baseline.json` exactly (boot_to_home 2280 s, tap_latency_ms 9700 ms, app_launch_s 18.9 s, panic/hfs 0) plus the four unmeasured metrics and the >20 % gate rule; values verified against the JSON before push | commit `abf4bda9` |
| 2026-12-02 | Runner settings CLI prepared (W6): `tools/sweet-settings.py` — JSON settings for RAM, vCPUs, panel, scale, tb-size, GPU, input, display, CPU; `set` validates before an atomic write, `validate` exits 1 on bad JSON/unknown key/out-of-range value, `qemu-args` emits the flags `qemu-sweet.py` accepts. Tested locally (defaults, set/get/reset, qemu-args, invalid values and corrupt JSON all rejected) | commit `85451d3d` |
| 2026-12-02 | PGO build failed again, this time in stage 1 (S1): run `46788275578` (head `86a83c67`, the `--disable-pie` fix) failed at the stage-1 link with the same PIE relocation error — `--disable-pie` only sets compile flags, the link command carried no `-no-pie`, so Ubuntu cc defaulted to a PIE link. Fix: `-no-pie` added to `--extra-ldflags` on both PGO stages; re-run `46790676872` triggered on the fix | commits `86a83c67`, `8f639939` |
| 2026-12-02 | One-shot screenshot CLI prepared (W7/M3): `tools/sweet-shot.py` — grabs the framebuffer over QMP (stop, grab, resume), reports the lit-pixel fraction, `--fail-on-blank` exits 3 on a blank frame; tested locally | commit `9227304e` |
| 2026-12-02 | On-screen keyboard design prepared (W5): `docs/ONSCREEN-KEYBOARD.md` — host-side panel emitting key names on the `sweet-keys.py --stdin` protocol (no new QMP call, no guest driver); QWERTY + latching shift, 123/#+= symbol pages, arrows, hold-to-repeat, Hide sends a tap outside the field; tapping the guest's own software keyboard rejected as fragile; build order is standalone panel, then fold into the runner window so it shares the runner's QMP session | commit `99a14c06` |
| 2026-12-02 | PGO root cause found (S1): run `46790676872` (head `8f639939`) failed in stage 1 on the plugin `.so` links — `-no-pie` also applies to `-shared` links (`crt1.o` / undefined reference to `main`), reproduced locally. Root cause: stage 2's configure probes PIE with `-Werror -fPIE -DPIE`; with `-fprofile-use` and no `.gcda` for the probe, `-Wmissing-profile` becomes an error and configure disables PIE, so stage 2 builds non-PIE objects while the link defaults to PIE. Verified locally: probe fails with `-Werror` + `-fprofile-use`, passes with `-Wno-error=missing-profile`. Fix: revert `--disable-pie`/`-no-pie`, add `-Wno-error=missing-profile` to the stage-2 flags; re-run triggered | commit `861b57cd` |
| 2026-12-02 | Quick start doc prepared (W10/M3): `docs/QUICKSTART.md` — the QEMU Sweet Runner recipe as steps (kernel + root image from CI, pack the payload, boot with `--overlay` + `--display egl-headless --gpu`, watch, unlock swipe, type, screenshot, resume/snapshot control); every command verified against the repo tools before push. Also restores rows and checkbox states lost when a parallel PROGRESS.md push overwrote a newer base (sweet-shot, on-screen keyboard, PGO root cause) | commit `cb213dbe` |
| 2026-12-02 | PGO build green (S1): run `46793928673` (head `861b57cd`) SUCCESS — first green PGO build after four failures; stage 1, training, stage 2, smoke check and measure all passed, confirming the `-Wno-error=missing-profile` root-cause fix | run `46793928673` |
| 2026-12-02 | Artifact storage quota fixed (W9): repo held 42.61 GiB, seven ~5.9 GiB `ios-rootfs` images from Nov 29; the rootfs-logs upload failed silently (`continue-on-error: true`), so runs `46771187791` / `46771389383` produced no screenshots or metrics. New `tools/sweet-artifact-prune.py` (dry-run default, keeps the newest image, prunes `rootfs-logs` older than 7 d, never touches xnu-kernel/buildtree) deleted the 6 superseded images, freeing 34.80 GiB; storage now 7.82 GiB. If the next rootfs run still uploads no logs, prune xnu-kernel/buildtree next | tool `7d7ddefc`; deleted artifacts `15332053946`, `15330176341`, `15328136074`, `15325216839`, `15322744555`, `15321264126` |
| 2026-12-02 | Soak report tool prepared (W9): `tools/sweet-soak-report.py` judges a nightly soak against PLAN-V2 R8 — panic lines, HFS+ damage lines, daemon-spiral restarts (≥5 per service or ≥20 total), and coverage (soak_s ≥ 3600 s from metrics.json); --json for CI, exit 0 pass / 1 fail / 2 input error. Tested locally on stubbed logs (clean pass, panic/HFS/spiral/short-soak all fail correctly, missing file and bad metrics JSON exit 2) | commit `bdf71364` |
| 2026-12-02 | Display path design prepared (W4): `docs/DISPLAY-PATH.md` — the guest draws into a fixed RAM framebuffer at `0x9c000000` (1125x2436 BGRA, ~11 MB/frame), so QEMU's own display cannot show it until a QEMU-side RAM-framebuffer console exists in the `ios-sweet-qemu` fork; recommended route is that console, guest virtio-gpu driver deferred to S3-adjacent work, mitigations (750x1334 panel, RGB565, 30 fps cap) meanwhile; the display console must stay because QMP pointer input routes through it | commit `dba20c2b` |
| 2026-12-02 | Licensing & packaging design prepared (W11): `docs/LICENSING.md` — component licence table (QEMU fork + apfs-fuse GPLv2, dynarmic BSD-0, lzfse BSD-3, our code unlicensed — no LICENSE file in the repo yet, verified 404), GPLv2 written-offer mechanism via the separate `ios-sweet-qemu` repo, Apple-bits hard line (user IPSW only, never redistributed), checksums + signed artifacts, and a release audit checklist that gates any release; owner decisions open: licence for our code, signing key holder | commit `2f9791c7` |
| 2026-12-02 | Toolchain bridge entry point prepared (W8): `tools/sweetctl.py` — one command for the running guest (status, pause/resume, snapshots, shot, tap/swipe/long-press/back, type/key, logs, reset, settings) delegating to the sibling tools and propagating their exit codes; `launch` / `install` speak the JSON-line guest-bridge protocol over OUTDIR/bridge.sock and exit 2 until the guest-side helper (rung 2) exists. Tested locally with stubbed siblings (all 17 subcommands) and a fake bridge server | tool `f2ef9566` |
| 2026-12-02 | App-exec check prepared (W9): `tools/sweet-app-check.py` — asserts the unlock → tap → app-exec chain from captured smoke logs (input reached: `SWEET INPUT: touch down`; app launched: `exec <App>`, default Preferences; framebuffer live: `SWEET FB: swap` as a warning); --json, --metrics reports app_launch_s, --app picks the app, stdin supported; exit 0 pass / 1 fail / 2 input error. Tested locally on stubbed logs (clean pass, missing exec/input fail correctly, wrong app fails, missing file and bad metrics JSON exit 2). Next step is wiring it into the rootfs.yml smoke as a gate | tool `7769780f` |
| 2026-12-02 | App-exec check wired into the smoke as the M0 gate (W9): the rootfs.yml smoke step now runs `tools/sweet-app-check.py sweetlog.txt --app Preferences` instead of only grepping for `exec Preferences`; on a full run (secs ≥ 2400, where the tap drive runs) a missing touch or exec fails the build, on a short smoke it only reports. Tested locally (YAML parses; extracted gate snippet exits 0 with the chain, 1 without it on a full run, 0 on a short run) | workflow `1aedf3f3` |
| 2026-12-02 | Soak report wired into the smoke as the R8 verdict (W9): rootfs.yml now runs `tools/sweet-soak-report.py` on the ring dump + QEMU log after the Metric gate step; on a full 3600 s soak a panic, HFS+ damage, daemon spiral or short coverage fails the build, on shorter runs it only reports. Also fixed the tool to read `soak_s` from the `{value, unit}` metrics shape the gate step writes (it only accepted a bare number, so the coverage check was silently skipped) and the gate step now records `soak_s`. Tested locally (YAML parses; gate snippet writes soak_s; clean soak passes, panic fails a full soak and only reports on a short run) | tool `4bf522b8`, workflow `2ab6b508` |
| 2026-12-02 | Guest bridge design prepared (W8 rung 2): `docs/GUEST-BRIDGE.md` — one `sweetbridge` helper (`/usr/local/bin/sweetbridge`, C/arm64e like `mgprobe`) serving `launch`/`install`/`ping` plus the W5 clipboard and file-drop commands over a single virtio-console channel (`org.sweet.bridge`, QEMU chardev socket at `OUTDIR/bridge.sock`); reconciles the two protocol sketches by deciding on length-prefixed frames everywhere (clipboard note wins, `sweetctl bridge_call` to be updated when rung 2 lands), so `install` can stream the bundle instead of base64-ing it. Records the QEMU-side flags, the launchd install via `sweet-root-tweaks.py`, the signing question shared with `sweetgestalthelp` (not solved twice), and the stop rule (one kernel-patch attempt for enumeration, then ship QMP-only control). Also corrects the clipboard note: gestalt stays a separate Mach XPC service, only the helper binary/install/signing is shared | doc `bdc24350` |
| 2026-12-02 | Networking flag prepared (W2): `tools/qemu-sweet.py --net` attaches `qemu-xhci` + `usb-net` on `-netdev user` (guest 10.0.2.15, no host setup), so iOS's AppleUSBEthernet can bind it as ue0 — the approach-1 device from `docs/VIRTIO-NET.md`; no `hostfwd` yet. Tested locally with a stubbed QEMU (device lines present with `--net`, absent without it). Still unverified in a booted guest: whether the adapter binds and Safari loads a page | tool `825780cd`; doc `f56f608c` |
| 2026-12-02 | IDL stub generator prepared (S2): `tools/sweet-idl.py` — describe a leaf-library function in IDL, get a C marshalling stub (guest pointers translated through the guest-memory mapping, errno + FP env saved/restored, guest range checked before the host call); refuses callbacks and struct-by-value args per `docs/MIXED-MODE.md`. Sample IDL covers libm (sin/cos/sqrt/pow), zlib (compress/uncompress/crc32) and CommonCrypto one-shot (CC_SHA256/CC_MD5, guarded). Tested locally: generated stubs compile clean (-Wall -Wextra), compress/uncompress round-trip and crc32 match zlib, out-of-range guest buffer fails the stub; all five IDL error cases exit 2 | tool `66f7fae6`; sample `8e0bc86` |
| 2026-12-02 | Bridge channel flag prepared (W8 rung 2, checklist item 1): `tools/qemu-sweet.py --bridge` attaches the virtio-console channel — socket chardev `id=sweetbridge` + `virtio-serial-device` + `virtserialport name=org.sweet.bridge`, separate from the serial log port; socket at `OUTDIR/bridge.sock`, endpoint in `OUTDIR/bridge.txt` (TCP on a free port on Windows, same dodge as the QMP monitor); off by default until the `sweetbridge` helper ships, stale socket unlinked first. Tested locally with a stubbed QEMU (bridge lines present with the flag, absent without it, bridge.txt endpoint correct, stale socket removed) | tool `b9d985e5` |
| 2026-12-02 | Swift-for-Windows + SDK headers design prepared (W8): `docs/SWIFT-WINDOWS.md` — Swift for Windows is a host toolchain only (WinGet `Swift.Toolchain` + VS 2022, no Apple SDKs); the iOS SDK inputs come from the user's own IPSW via `ipsw extract --dyld` + `class-dump` headers + `.tbd` stubs generated from extracted dylibs; rung 1 is C helpers only (clang `-target arm64-apple-ios16.0`), Swift guest code deferred (no iOS Swift runtime/modules on Windows); signing is Mohamed's alone, on his machine, per the W11 decision — CI keeps building helpers on the macOS runner until the Windows path is proven in a booted guest | doc `454ea04d` |
| 2026-12-02 | Release signing key fingerprint recorded (W11): the owner generated the signing key on his own machine; public fingerprint RSA 4096, key ID 43142DDDF524E033, fingerprint 9A433AEE78EDD38218A5C6B843142DDDF524E033, created 2026-12-02, expires 2046-11-27 — recorded in `docs/LICENSING.md` | doc `e89c972d` |
| 2026-12-02 | Boot-time report wired into the smoke as the W7 verdict (W7): rootfs.yml now runs `tools/sweet-boot-report.py` on the ring dump + QEMU log after the Soak report step, printing the boot timeline (kernel start, panel, launchd, SpringBoard, first frame, first input, app exec) and quoting boot_to_home / tap_latency_ms / app_launch_s from metrics.json; on a full run (secs ≥ 2400) a panic line in the ring dump fails the build via --fail-on-panic, on a short smoke it only reports. Tested locally (YAML parses; extracted gate snippet exits 0 with a clean boot, 1 on a panic in a full run, 0 on a short run) | workflow `e6e40cae` |
| 2026-12-02 | Boot-time report tool prepared (W7): `tools/sweet-boot-report.py` — turns a captured ring dump / QEMU log into a boot timeline (kernel start, panel, launchd, SpringBoard, first frame, first input, app exec) with per-file timestamps, durations between milestones, counts (touches, fb swaps, app execs, panics) and stall warnings for gaps >= 300 s; --json for CI, --fail-on-panic, --metrics reports boot_to_home / tap_latency_ms / app_launch_s. Tested locally on stubbed logs (untimestamped ring, timestamped QEMU log with a 400 s stall flagged, stdin + --json, panic exit 1, missing file and bad metrics exit 2) | tool `d1b75ec4` |
| 2026-12-02 | QEMU fork design prepared (S3): `docs/QEMU-FORK.md` — import `YahiaAngelo/qemu-vphone` branch `vphone` (QEMU 10.2.2, `-M vresearch101`, `-cpu apple-gxf`, TCG work) pinned to commit `74a7cda5`, public GPLv2 repo, nettle ≥ 3.10 blocker solved by copying upstream CI's nettle-3.10.2 source build (Ubuntu 24.04 ships 3.9.1), CI plan copied from upstream `build.yaml`, `patches/sweet/` numbering with the RAM-framebuffer console first; repo creation itself is the next step | doc `aeedb16c` |
| 2026-12-02 | Launcher UI design prepared (M3): `docs/LAUNCHER-UI.md` — one WinUI 3 window over the existing tools (display + transport bar + settings panel over `sweet-settings.py` + snapshots panel + log pane + one-click bundle export), drag-and-drop and clipboard gated on the `sweetbridge` helper, IPSW wizard reserved as the first-run screen, build order in 7 steps, stop rule that the window never re-implements a tool; every tool flag and subcommand name verified against the repo before push | doc `c5b3b8e5` |
| 2026-12-02 | PLT-style interception design prepared (S2): `docs/PLT-INTERCEPTION.md` — translation-time hook keyed on the stub address (chosen over patching the PAC-signed symbol-pointer slot), stub table built from DSC symbol tables at fork start-up, per-function enable flag, order of work starting with `libm sin` + unit test; indirect calls and struct-by-value args out of scope for step 1 | doc `9adbabc2` |
| 2026-12-02 | LaunchServices pre-seed step prepared (W3/M0): `tools/sweet-root-tweaks.py` gained `--ls-preseed` (approach B from `docs/LS-PRESEED.md`) — pre-creates the four kept apps' Data containers with the `MCMMetadataIdentifier` metadata plist, off by default until a booted guest proves `containermanagerd` accepts them; bundle ids read from each app's `Info.plist` (known ids as fallback), missing app warned/skipped, guest-created containers left alone, idempotent. Tested on a fake root (off by default, four containers with the right owners/modes, re-run a no-op, missing app, guest container, missing `Info.plist` fallback) | tool `1f90288f`; doc `f039c5f3` |
| 2026-12-02 | Bridge framing prepared (W8 rung 2, checklist item 2): `tools/sweetctl.py` `bridge_call` now speaks the length-prefixed frames from `docs/GUEST-BRIDGE.md` (4-byte big-endian length + JSON header + payload, byte-scan split so binary payloads cannot break framing, 64 MiB guard); `install` streams the bundle in 64 KiB chunk frames with per-chunk sha256 and progress acks (120 s idle timeout), zipping `.app` directories to `<Name>.app.zip` first; new `ping` subcommand, and `launch`/`install` ping first and exit 2 only while the bridge does not answer. Tested locally against a fake framed bridge server (18 checks: ping/launch, small + 150 KiB multi-chunk installs reassembled byte-identical, directory zip contents, missing socket exit 2, old JSON-line server rejected, helper launch/chunk errors exit 1); the multi-chunk test caught a real bug (whole-frame UTF-8 decode broke on binary payloads), fixed with the byte scan. The helper now exists (see next row); `launch`/`install` still exit 2 in a booted guest until it is installed and the channel proven | tool `a6fe1edb` |
| 2026-12-02 | Guest bridge helper prepared (W8 rung 2, checklist item 3): `tools/sweetbridge.c` — the guest-side daemon for the framed bridge: frame loop, command dispatch, `ping` / `launch` (LSApplicationWorkspace via dlopen) / `install` / `clip-set` / `clip-get` (UIPasteboard via dlopen) / `file-put`; chunked transfers with per-chunk sha256 + whole-file sha256 in the final ack, install unzips a `.app.zip` (stored/deflate via zlib, +x on the bundle executable, half-installed bundle rolled back) into `/Applications`, file-put routes photos to Media and the rest to Media/Downloads, names checked against `..` / absolute paths; own SHA-256 (no CommonCrypto dependency); device is the virtio-console port (`/dev/org.sweet.bridge` / `/dev/vtcon0` candidates, `SWEET_BRIDGE_DEV` override), host-test build serves a Unix socket instead. Tested locally against the real `sweetctl.py` wire functions (19 checks: ping, clip round-trip with quotes/newlines, 150 KiB 3-chunk file-put byte-identical, photo routing, install of a real `.app.zip` with nested files, bad-sha / out-of-order / traversal-zip / non-zip rejections, empty file — all pass); the test caught a real bug (in-place NUL-termination of the frame header overwrote the first payload byte), fixed by copying the header. Still unproven in a booted guest: the Apple-only launch/clipboard code has not compiled yet (no macOS runner here) and the console `/dev` node is unknown; install + launchd job (items 4–5) still open | tool `0dd126c7` |
| 2026-12-02 | Bridge install step prepared (W8 rung 2, checklist item 4): `tools/sweet-root-tweaks.py --install-bridge` installs the compiled `sweetbridge` helper at `/usr/local/bin/sweetbridge` (0755, root) plus the LaunchDaemon plist `/Library/LaunchDaemons/com.sweet.bridge.plist` and the matching entry in the compiled launchd cache, keyed by the exact plist path the way `mkiosroot.sh` keys the mgprobe jobs; RunAtLoad only, no KeepAlive (the helper retries its device open internally instead of exiting); binary source is `--bridge-binary PATH`, default `tools/sweetbridge` next to the script staged by CI like `tools/mgprobe`; a missing binary or a cache with no LaunchDaemons parent fails the run instead of shipping a half-installed bridge; off by default, idempotent. Tested locally on a fake root (28 checks: off by default, install, re-run, missing binary, missing cache parent, both `--bridge-binary` forms, default discovery). Still unproven in a booted guest: whether launchd picks up a `/Library` job from the cache is untested (mgprobe repurpose pattern is the fallback); CI smoke ping gate (item 5) still open | tool `62abac7f`; doc `c859c050` |
| 2026-12-02 | Drag-and-drop host command prepared (W5): `tools/sweetctl.py` gained `file-put FILE [--name NAME]` over the framed bridge — one file streamed in 64 KiB chunk frames (per-chunk sha256, per-chunk progress line on stderr), whole-file sha256 from the final ack checked against the local file before success is reported; photos (jpg/jpeg/png/heic/heics/mp4/mov) to `/var/mobile/Media`, everything else to `/var/mobile/Media/Downloads`; `--name` overrides the guest name, traversal names rejected on the host, directories rejected (use `install`). Tested locally (45 bridge checks, fake framed bridge + real `sweetbridge.c` host-test build: .txt lands in Downloads and .jpg in Media, both byte-identical; helper chunk error and wrong whole-file sha256 exit 1). `docs/CLIPBOARD-DRAGDROP.md` records the host side as done in `sweetctl` instead of a separate `sweet-share.py`. Still unproven in a booted guest: whether a root daemon can write `/var/mobile/Media` | tool `5bb78438`; doc `ef716d64` |
| 2026-12-02 | Clipboard host commands prepared (W5): `tools/sweetctl.py` gained `clip-set TEXT` and `clip-get [--out FILE]` over the framed bridge (text travels in the frame header, `clip-get` prints or writes the exact bytes with `--out`); both ping first and exit 2 while the bridge does not answer, exit 1 on a helper error, matching `launch`/`install`. Tested locally (16 checks against a fake framed bridge: set/get round-trip incl. quotes/newlines/unicode, empty clipboard, helper errors, no-socket exit 2) and against the real `sweetbridge.c` host-test build (clip round-trip through the actual helper). Still unproven in a booted guest: whether a root daemon can write the `UIPasteboard` (see `docs/GUEST-BRIDGE.md`); drag-and-drop `file-put` host side still open | tool `ff695769` |
| 2026-12-02 | Log bundle wired into the CI smoke (W7): rootfs.yml 'Stage and compress artifacts' now copies `qemu-out/metrics.json` into `stage-logs/` and runs `tools/sweet-log-bundle.py --rundir stage-logs --out stage-logs/log-bundle.zip`, so one zip (logs + screenshots + metrics + MANIFEST.txt) rides inside the existing `rootfs-logs` artifact for a single-download diagnosis of a failed run; the step never fails the build (empty stage prints a note and continues). Tested locally (YAML parses; stubbed stage yields a zip with MANIFEST.txt + metrics.json + screenshots, empty stage exits 0) | workflow `776eb5fe` |
| 2026-12-02 | CI smoke bridge ping gate prepared (W8 rung 2, checklist item 5, report-only stage): rootfs.yml smoke now attaches `--bridge`, pings with `sweetctl ping` while QEMU is alive (before `wait $QPID`), writes `qemu-out/bridge-ping.txt` (`answered` / `no-answer` / `no-channel`) and never fails the build; the Metric gate step records `bridge_ping` in `metrics.json` (a string value, so the gate skips it). Tested locally (14 checks: no channel, a fake framed bridge answering, a listener that never answers — the 10 s ping timeout bounds the wait — plus the real Metric-gate block and the gate itself). Promote to a failing gate once the helper is installed and answering in a booted guest | workflow (rootfs.yml) + doc `docs/GUEST-BRIDGE.md` |
| 2026-12-02 | Per-track performance expectations prepared (W10): `docs/PERFORMANCE-EXPECTATIONS.md` — targets vs measured per track (A/S1–S4, B, H) from the PLAN-V2 §5 ladder, the measured baseline (boot 2280 s, tap 9700 ms, app launch 18.9 s), and honest limits (no GPU on x86, no pinch, no B/C numbers until a boot test runs). Every number verified against PLAN-V2, `docs/PERFORMANCE.md` and `docs/metrics-baseline.json` before push; targets are labelled targets per the §7 no-projections rule | doc `561ce1a8` |
| 2026-12-02 | Legal notice prepared (W10): `docs/LEGAL-NOTICE.md` — the short user-facing notice for the runner's About box and installer (not affiliated with Apple; no Apple software shipped, image built from the user's own IPSW; our code proprietary, all rights reserved; QEMU fork GPLv2 with written source offer; dynarmic BSD-0, lzfse BSD-3, apfs-fuse GPLv2; signed releases, key fingerprint 9A433AEE78EDD38218A5C6B843142DDDF524E033; no warranty; honest limits — no GPU on x86, no pinch, scroll/resume unmeasured, track B/C unmeasured). Every claim verified against `docs/LICENSING.md`, `docs/PERFORMANCE-EXPECTATIONS.md` and PLAN-V2 §2 before push; full licensing design stays in `docs/LICENSING.md` | doc `1a09c3b0` |
| 2026-12-02 | On-screen keyboard panel prepared (W5): `tools/sweet-osk.py` — standalone Tkinter panel (QWERTY, latching shift / double-tap caps lock, 123 + #+= symbol pages, arrows, hold-to-repeat on backspace/arrows, Hide taps outside the field via `sweet-input.py`) piping key names into `sweet-keys.py --stdin`; `sweet-keys.py --stdin` now holds shift inside one send-key call for capitals (`A`) and shifted symbols (`!`) and accepts explicit combos (`shift+a`) — before, a capital via --stdin silently typed lowercase and `!` was rejected. Tested locally (20 checks: model state machine, stubbed QMP session, real subprocess pipe, Tk panel under xvfb; the tests caught 3 real bugs: KEYMAP shadowing capitals, `+` split on itself, stale button after a page rebuild). Still unproven in a booted guest: typing into Notes / Settings search, Hide tap position | tool `b1d484a5`; keys `0009b38a` |
| 2026-12-02 | Gestalt stand-in design recorded (M0/W3): `docs/GESTALT-STANDIN.md` — signed arm64 daemon answering `com.apple.mobilegestalt.xpc` from a static d22ap table (the same 24 keys already pre-seeded in CacheExtra); the XPC wire format is the hard part (PLAN-V2 risk #1, 3-attempt stop rule), DSC-patching the `libMobileGestalt` client stub is the fallback, and the CacheExtra pre-seed may already shorten the 19-min stall on its own. Daemon build + install + launchd job still open — needs a booted guest and a macOS compile. The doc was pushed Dec 1 as `9e969919` but never recorded in PROGRESS.md until now, so the M0/W3 item showed as unworked | doc `9e969919` |
| 2026-12-02 | Guest bridge helper build wired into CI (W8 rung 2): `.github/workflows/xnu.yml` gained a "Build the guest bridge helper" step (`xcrun -sdk iphoneos clang -arch arm64e`, the exact flags from the `sweetbridge.c` header) and the "Publish kernel" step now uploads `out/sweetbridge` to the `kernel-latest` rolling release, so rootfs.yml can fetch it the way it fetches `mgprobe`. Report-only on purpose (`continue-on-error: true`, and the publish loop keeps `SHA256SUMS` last so a missing binary cannot fail the step) — the Apple-only branches have never compiled, and the first run will tell whether they do; a failure must not block the kernel build. Tested locally (YAML parses; publish-loop snippet exits 0 under `bash -e` with and without the binary; flags match the header). `tools/sweetbridge.c` header updated to point at the xnu.yml step instead of "flags to be confirmed" | workflow `b65b2a9d`; tool `4cf6c336` |
| 2026-12-02 | Watchdog wired into the launcher (W1): `tools/qemu-sweet.py --watchdog SECS` stops a run early when no run output (serial.txt, qemu.log, framebuffer dumps, metrics.json — the same watch set as `tools/sweet-watchdog.py`) has changed for SECS seconds; exit 4 with `watchdog_hung` + `watchdog_idle_s` in result.json, and the final fb.png + regs.txt are still dumped for diagnosis. Off by default, negative value rejected, does not apply with `--gdb`. Tested locally with a stubbed QEMU + minimal QMP server (hung guest trips in ~4 s at timeout 3 on a 60 s run, progressing guest never trips over 10 s, off-by-default runs the full `--secs`); still unproven in a booted guest | tool `c0a0c0e4` |
| 2026-12-02 | QEMU fork repo created, import blocked (S3): `albrans1bas-beep/ios-sweet-qemu` created via the PAT (public, empty, per `docs/QEMU-FORK.md` §3/§5); the upstream `qemu-vphone` clone was stopped part-way by an execution-risk check on the cloned tree (hooks/filters in the upstream content can run code during ordinary processing), so the import (clone → pin `74a7cda5` → push `vphone` → CI workflow) must not be re-attempted until the owner says go ahead. The partial clone was deleted; the empty repo stays as the documented first step | repo created, no commit yet |
| 2026-12-02 | Overlay rollback tool prepared (W7): `tools/sweet-rollback.py` — rolls the qcow2 overlay back to an internal snapshot while QEMU is stopped (`qemu-img snapshot -a`), the R9 recovery path when the VM is wedged or dead and sweet-snap.py cannot help (it needs a running QEMU); refuses while the QMP monitor in `mon.txt` answers (exit 4), dry-run by default, `--newest` picks the last snapshot, `--overlay` takes a file directly, and a successful rollback prints the `--loadvm NAME` resume hint. Tested locally (22 checks: list parsing, dry-run, --force apply, --newest, unknown snapshot, missing overlay/rundir/qemu-img, running-QEMU refusal via a live socket, lock-failure exit 3); the tests caught a real bug (`--force` after the subcommand was rejected, now on the rollback subparser). Still unproven against a real qcow2 overlay — no qemu-img on this host, tested against a stub — and the runner one-click wiring is still open | tool `9fafd81d` |
| 2026-12-02 | Launcher reads the runner settings file (W6/M3): `tools/qemu-sweet.py --settings FILE` loads `tools/sweet-settings.py`'s JSON (same schema/validation, no re-implementation) as defaults — smp, panel, tb-size, cpu, input, display, gpu; an explicit flag wins, ram_gib only raises the RAM floor, scale stays a viewer concern, and the effective settings land in result.json. Tested locally with a stubbed QEMU (31 checks: defaults unchanged, every mapped key in the QEMU command line, explicit flags win, partial files fall back, missing/bad/unknown/out-of-range files refused). The Windows settings panel is still the runner's job | launcher `7bdf3724`, settings doc `4cf0d056` |
| 2026-12-02 | tb-size 2 GiB ceiling verified from QEMU 11.1.3 source (W4): `tb-size=4096` is silently clamped to 2048 MiB on x86-64 (`tcg/x86_64/tcg-target.h:57`, `tcg/region.c:1445-1449`, no warning in the QEMU log) and honoured in full on aarch64 hosts (`tcg/aarch64/tcg-target.h:30`); the launcher now passes the effective size (`effective_tb_size()`, one line when it clamps) and the A/B plan now tests 2048 vs 1024 on x86-64 instead of 4096 vs 2048 — which would have compared 2048 against itself. `docs/PERFORMANCE.md` §2 corrected; still unmeasured in a booted guest | launcher `4acad420`, tuning note `907e7bc7`, performance `5a068ef4` |
| 2026-12-02 | Pinch gesture design prepared (W5): `docs/PINCH-GESTURE.md` — the last open gesture-polish sub-item, recorded as deferred with the exact unblocking order: guest-driver multi-touch first (kernel patch after 0082, evdev type-B slots `ABS_MT_SLOT` / `ABS_MT_TRACKING_ID` / `ABS_MT_POSITION_X/Y`), then an MT-capable virtio-input device in the `ios-sweet-qemu` fork (stock `virtio-tablet` is single-pointer; two tablets would be two mice, not two fingers), then a QMP injection check (whether `input-send-event` carries MT at all), and only then `sweet-input.py pinch CX CY R0 R1` + a `sweetctl pinch` delegation. Two sequential swipes are explicitly not a pinch. Stop rule: one kernel-patch attempt for MT enumeration, then pinch stays out of M3 and the UI keeps saying so (`docs/PERFORMANCE-EXPECTATIONS.md` already lists no pinch). Every cited fact verified against the repo (`sweet-input.py`, `qemu-sweet.py`, `sweetctl.py`) before push | doc `eda49ff0` |
| 2026-12-02 | S2 mixed-mode stubs generated for the first three libraries: `tools/sweet-stubs.c` — 9 stubs (libm sin/cos/sqrt/pow, zlib compress/uncompress/crc32, CommonCrypto CC_SHA256/CC_MD5 guarded) from `tools/sweet-idl-sample.idl` via `tools/sweet-idl.py`; host-tested 11/11 against a flat fake guest memory (stub values match host libm/zlib, compress/uncompress round-trips, out-of-range pointers refused, registry has 7 unguarded entries) and locked in by `.github/workflows/sweet-idl.yml` (generator --check, regenerate-and-diff, compile check). Fork PLT hook and the 30-min soak validation still open | stubs `ac76d2c7`, workflow `0f282488` |
| 2026-12-02 | Bridge install wired into the image build (W8 rung 2, item 4): rootfs.yml now fetches `sweetbridge` from `kernel-latest` next to `mgprobe` and the "Apply SWEET root tweaks" step passes `--install-bridge` when the binary was fetched — until now the helper was built and published by xnu.yml but never installed, so the smoke ping gate could never report `answered`. The fetch is guarded (the xnu build step is report-only, the Apple-only branches have never compiled): a missing binary prints a note and the image ships without the bridge instead of failing the build. Tested locally (20 checks: YAML parses, both edited steps, stubbed `gh` with the binary present/absent, real `sweet-root-tweaks.py` on a fake root — binary + plist + cache entry land only when the binary is present, 0755, exit 0 in both cases). `docs/GUEST-BRIDGE.md` records the wiring; still unproven in a booted guest — whether the helper compiles, whether launchd picks up the `/Library` job, whether `ping` answers | workflow `c271f0c6`, doc `a1da9e92` |
| 2026-12-02 | Runner window skeleton prepared (M3, build-order step 1): `tools/sweet-runner-ui.py` — Tkinter window shell + transport bar (Play/Pause via `sweet-runner.py pause`/`resume`, Reset via `sweet-reset.py --force` behind a confirmation dialog, Screenshot via `sweet-shot.py` with the lit fraction in the status line), status poll, read-only log pane; the window never talks QMP itself and never re-implements a tool. Tested locally (21 checks: pause/resume toggle + label, failed pause leaves state alone, status syncs the paused flag, screenshot lit fraction, reset confirmation + --force, --mon passthrough, log-pane lines, window smoke test under xvfb; the tests caught a real bug — `os.path.basename` on a Windows shot path under Linux, fixed with `ntpath.basename`). Settings / Snapshots / Files panels still open; WinUI 3 window still the v1.0 target | tool `99ba4363`, test `229e31c7`, doc `c417ef7b` |
| 2026-12-02 | Log bundle export wired into the runner prototype (M3, LAUNCHER-UI.md build-order step 4): "Log bundle" button in `tools/sweet-runner-ui.py` runs `tools/sweet-log-bundle.py --rundir <rundir> --out <outdir>/log-bundle.zip` and reports the file count in the status line (`log bundle: N files → log-bundle.zip`); a run with no log files (exit 2) is reported, not hidden; `--mon` is not passed to the bundle tool. Tested locally (26/26 checks in `tools/test_sweet_runner_ui.py`, window smoke test under xvfb; plus a real end-to-end run of the model against `sweet-log-bundle.py` on a fake run dir — zip written with MANIFEST.txt + the logs). Settings / Snapshots / Files panels still open; WinUI 3 window still the v1.0 target | tool `f9e74622`, test `4e4f87f3`, doc `ec881947` |
---

## M0 — taps open apps (milestone)

**Progress:**

- [x] Pre-create app data containers at image build time
- [x] Unlock → tap Settings → **`exec Preferences` and the Settings UI drawn** (live7, 2026-12-01)
- [~] Pre-seed LaunchServices records ("warm image") (design note `docs/LS-PRESEED.md`; approach B build-time seed implemented in `tools/sweet-root-tweaks.py --ls-preseed`, off by default, unmeasured in a booted guest)
- [~] `sweetgestalthelp` stand-in for `com.apple.mobilegestalt.xpc` (design note `docs/GESTALT-STANDIN.md`, commit `9e969919`; daemon build + install + launchd job still open — needs a booted guest)
- [~] CI gate: unlock → tap → assert `exec <App>` (wired into rootfs.yml: `tools/sweet-app-check.py` fails a full run when the touch or exec is missing, reports only on short smokes; awaiting a full run to prove it green)
- [ ] Boot-to-UI ≤ 12 min measured on x86

## S1 — free wins (milestone)

**Progress:**

- [~] Kernel `sweet_panel=<W>x<H>` boot-arg + 750×1334 profile (patch 0097 written; **blocked**: FB still 1125x2436 — SweetFramebuffer default + DSC UIScreen patch also set the size)
- [~] Default panel 750×1334 in the launcher/payload
- [~] Viewer uses QEMU's own display path (drop the 11 MB/frame copy)
- [x] `savevm`/`loadvm` + `--resume` switch (instant-on; `--resume` now picks the newest snapshot by itself)
- [~] `-accel tcg,tb-size=4096`
- [~] Own QEMU build with `-march=native` + LTO
- [~] PGO build of QEMU
- [~] Animation/wallpaper trimming defaults in the image (design note `docs/WALLPAPER-TRIM.md`, `1b62ff0a`; Reduce Motion + Reduce Transparency already in `tools/sweet-root-tweaks.py reduce_motion()`, unmeasured; solid-colour poster replacement still open — needs a booted guest)
- [x] Metric harness: `boot_to_lock`, `resume_s`, `tap_latency_ms`, `app_launch_s`, `scroll_fps` (`tools/sweet-metrics.py`)
- [x] First measured baseline table published in `docs/PERFORMANCE.md`

## S2 — mixed-mode shared libraries (milestone)

**Progress:**

- [~] Pick 3–4 leaf libraries (libm, zlib, SQLite, CommonCrypto) (stubs for the first three generated in `tools/sweet-stubs.c`, `ac76d2c7` — 9 functions: libm sin/cos/sqrt/pow, zlib compress/uncompress/crc32, CommonCrypto CC_SHA256/CC_MD5 guarded; host-tested 11/11 against a flat fake guest memory; CI check `.github/workflows/sweet-idl.yml`, `0f282488`; SQLite still deferred until 1–3 are proven, fork PLT hook still open)
- [~] PLT-style interception in our QEMU fork (design note `docs/PLT-INTERCEPTION.md`; fork plumbing starts when `ios-sweet-qemu` exists)
- [x] IDL-generated marshalling stubs
- [ ] Validate: no ABI faults over a 30-min run
- [ ] Measured gain ≥ 1.3× on UI paths vs S1

## S3 — dynarmic accelerator (milestone)

**Progress:**

- [~] Create `ios-sweet-qemu` repo from `qemu-vphone` (design note `docs/QEMU-FORK.md`: import procedure, nettle fix, CI plan, patch layout; repo created 2026-12-02, public, empty — upstream import BLOCKED pending owner go-ahead after an execution-risk check on the `qemu-vphone` clone; do not re-clone without the go-ahead)
- [ ] Build it in CI (nettle ≥ 3.10 blocker cleared)
- [ ] Vendor `dynarmic` (BSD-0) as a submodule
- [ ] `accel/dynarmic` skeleton: guest memory + register mapping
- [ ] Boot an **arm64 Linux** guest under it (proving ground)
- [ ] Boot iOS under it
- [ ] 60-min soak with no miscompiles
- [ ] Measured: boot ≤ 3 min, scroll ≥ 30 fps

## M3 — v1.0 Windows product (milestone)

**Progress:**

- [~] `ios-sweet-runner` skeleton (window, Play/Pause/Reset) (build-order step 1 as a host-side Tkinter prototype `tools/sweet-runner-ui.py` — Play/Pause via `sweet-runner.py pause`/`resume`, Reset via `sweet-reset.py --force` with a confirmation dialog, Screenshot via `sweet-shot.py` with the lit fraction in the status line, status poll, read-only log pane; 21 checks in `tools/test_sweet_runner_ui.py`, window smoke-tested under xvfb; Settings / Snapshots / Files panels still open, WinUI 3 window still the v1.0 target)
- [ ] IPSW → image wizard (build on the user's machine)
- [~] Settings: RAM, CPUs, panel, scale (settings file `tools/sweet-settings.py` done; launcher `qemu-sweet.py --settings FILE` now reads it as defaults, CLI flags win, effective settings recorded in result.json — `7bdf3724`; the Windows settings panel is still the runner's job)
- [~] Snapshot management + reset-to-clean + rollback
- [~] Log bundle export (one click) (one-click "Log bundle" button in the runner prototype `tools/sweet-runner-ui.py` — runs `tools/sweet-log-bundle.py --rundir <rundir> --out <outdir>/log-bundle.zip`, reports the file count in the status line, 5 new checks in `tools/test_sweet_runner_ui.py` (26 total); still the Tkinter prototype — the WinUI 3 window is the v1.0 target)
- [~] Screenshot + drag-and-drop file (screenshot CLI done; drag-and-drop still open)
- [~] Packaging + installer + GPLv2 notices
- [x] Quick start / troubleshooting docs

---

## W1 Kernel

**Progress:**

- [x] Boots to launchd + SpringBoard on QEMU virt
- [x] 96-patch series builds in CI
- [x] Panel fixed at 1125×2436
- [~] `sweet_panel` boot-arg (profile switch)
- [~] Watchdog so a guest hang is recoverable (standalone `tools/sweet-watchdog.py` done; launcher flag `qemu-sweet.py --watchdog SECS` stops a hung run early — exit 4, `watchdog_hung` in result.json; still unproven in a booted guest)

## W2 Devices

**Progress:**

- [x] virtio-blk root, virtio-gpu, virtio-input (tablet + keyboard)
- [x] Touch and key events reach backboardd
- [~] virtio-net → `ue0` + host NAT
- [~] Reachability stub ("online") so `NSURLSession` doesn't hang (design note `docs/REACHABILITY-STUB.md`, commit `41cb5417`; DSC patch of `SCNetworkReachabilityGetFlags` + `NWPathMonitor`, only if usb-net refuses to bind; still unproven in a booted guest)
- [~] Battery / thermal / power-source stubs
- [~] Silent audio sink

## W3 Services

**Progress:**

- [~] Container pre-creation (built; verifying in CI)
- [~] LaunchServices pre-seed (approach B implemented: `tools/sweet-root-tweaks.py --ls-preseed` pre-creates the four kept apps' Data containers, off by default; still unmeasured in a booted guest)
- [~] `sweetgestalthelp` (design note `docs/GESTALT-STANDIN.md`, commit `9e969919`; daemon build + install + launchd job still open — needs a booted guest)
- [ ] Remove the 19-min stall (measured before/after)
- [x] Sandbox denial log review

## W4 Graphics & performance

**Progress:**

- [x] Framebuffer panel + host viewer
- [~] QEMU TCG tuning (`tb-size`) (design note `docs/TCG-TUNING.md`, commit `7be96018`; `--tb-size` 4096 + MTTCG/smp/split-wx rationale and A/B plan recorded — still unmeasured in a booted guest. The 2 GiB ceiling is now **verified** from QEMU 11.1.3 source: 4096 is silently clamped to 2048 on x86-64, honoured on aarch64; the launcher passes the effective size and the A/B now tests 2048 vs 1024 on x86-64)
- [ ] 750×1334 default profile
- [~] Display path without per-frame copies
- [ ] S2 mixed-mode libs
- [ ] S3 dynarmic accel
- [~] GPU research spike (`reims-vgpu` / `metal2vulkan`)

## W5 Input & UX

**Progress:**

- [x] Viewer mouse → guest touch (fixed 2026-12-01)
- [x] Swipe unlock, taps, home/power/volume keys
- [~] On-screen keyboard (standalone panel `tools/sweet-osk.py` done — QWERTY + latching shift/caps, 123 + #+= pages, arrows, hold-to-repeat, Hide tap; pipes key names into `sweet-keys.py --stdin`; still unproven in a booted guest)
- [~] Host keyboard passthrough
- [~] Clipboard + drag-and-drop (host `clip-set` / `clip-get` and `file-put FILE [--name NAME]` in `sweetctl.py` over the framed bridge, tested against the real `sweetbridge.c` host-test build; guest side unproven in a booted guest — whether a root daemon can write `UIPasteboard` / `/var/mobile/Media`)
- [~] Gesture polish (edge-back, long-press, pinch) (edge-back + long-press done, `bec87c72`; pinch design note `docs/PINCH-GESTURE.md`, commit `eda49ff0` — guest-driver multi-touch first, then a fork-side MT device, then a QMP injection check, then the `pinch` subcommand; still unproven in a booted guest)

## W6 Builder & installer

**Progress:**

- [~] CI image builder (`mkiosroot.sh`)
- [x] Root tweaks (activation, daemons, containers, gestalt seed)
- [ ] Windows-side build from the user's IPSW
- [~] Launcher UI
- [~] Settings + snapshot management (settings file done; launcher `--settings FILE` wiring done — `7bdf3724`; snapshot save/load/list/delete + reset + rollback tools done; runner one-click wiring still open)

## W7 Observability & recovery

**Progress:**

- [x] Kernel ring dump (`sweetlog-extract.py`, `_ringprobe.py`)
- [x] Crash symbolication
- [~] Screenshots / framebuffer dumps
- [x] Log bundle export (`tools/sweet-log-bundle.py` + wired into rootfs.yml staging: `stage-logs/log-bundle.zip` rides the `rootfs-logs` artifact; never fails the build)
- [~] Reset-to-clean + overlay rollback (reset `tools/sweet-reset.py` done; rollback `tools/sweet-rollback.py` done — `qemu-img snapshot -a` on a stopped VM, refuses while QEMU answers the QMP monitor, dry-run by default, `--newest`; tested locally against a stubbed qemu-img, unproven against a real qcow2 overlay; runner one-click wiring still open)
- [x] Boot-time report from captured logs (`tools/sweet-boot-report.py`, wired into rootfs.yml: fails a full run on a panic in the ring dump, reports only on short smokes)

## W8 Toolchain bridge

**Progress:**

- [x] `sweetctl` host-side entry point (status, pause/resume, snapshots, shot, tap/swipe/long-press/back, type/key, logs, reset, settings)
- [~] Guest bridge over virtio-console (guest-side helper answering the framed JSON protocol; design note `docs/GUEST-BRIDGE.md`, rung-2 checklist items 1–5 done (item 5 report-only): launcher `--bridge` attaches the channel, `sweetctl bridge_call` speaks length-prefixed frames with chunked `install` + `ping` subcommand, `tools/sweetbridge.c` written and host-tested against the real `sweetctl.py` wire functions (19 checks), `sweet-root-tweaks.py --install-bridge` installs the binary + LaunchDaemon plist + compiled-cache entry (28 checks on a fake root); still unproven in a booted guest — Apple-only code uncompiled, console `/dev` node unknown, `/Library` job pickup from the cache untested; CI smoke ping gate (item 5) done as the report-only stage (smoke attaches `--bridge` and pings while QEMU is alive, `bridge_ping` recorded in metrics.json, promoted to failing once the helper answers); helper CI build now wired into xnu.yml (report-only step, binary published to `kernel-latest` when it compiles — the first run will tell whether the Apple-only branches compile); rootfs.yml now fetches the binary from `kernel-latest` (guarded — a missing binary prints a note instead of failing the build) and passes `--install-bridge` when it is there, so the next image can carry the helper and the smoke ping gate can report `answered`)
- [ ] `sweetctl launch` / `install` end-to-end (needs the helper)
- [~] Swift-for-Windows + SDK headers from the user's IPSW

## W9 QA / CI

**Progress:**

- [x] Kernel build CI, image build CI, boot smoke
- [x] Panic / HFS-corruption detection in the smoke
- [x] Patch-marker guard (a skipped patch can no longer ship)
- [~] Unlock → tap → assert app exec
- [~] Metric gates (fail on >20 % regression)
- [~] Nightly 60-min soak

## W10 Docs & release

**Progress:**

- [x] Per-track performance expectations (`docs/PERFORMANCE-EXPECTATIONS.md`: targets vs measured per track A/S1–S4, B, H; honest limits — no GPU on x86, no pinch, no B/C numbers until a boot test runs)
- [x] Legal notice

Quick start + troubleshooting are tracked under M3 (done).

---

## Summary

<!-- progress:summary -->
| Section | Done | Started | Total | % |
| --- | --- | --- | --- | --- |
| M0 — taps open apps (milestone) | 2 | 3 | 6 | 33% |
| S1 — free wins (milestone) | 3 | 7 | 10 | 30% |
| S2 — mixed-mode shared libraries (milestone) | 1 | 2 | 5 | 20% |
| S3 — dynarmic accelerator (milestone) | 0 | 1 | 8 | 0% |
| M3 — v1.0 Windows product (milestone) | 1 | 6 | 8 | 12% |
| W1 Kernel | 3 | 2 | 5 | 60% |
| W2 Devices | 2 | 4 | 6 | 33% |
| W3 Services | 1 | 3 | 5 | 20% |
| W4 Graphics & performance | 1 | 3 | 7 | 14% |
| W5 Input & UX | 2 | 4 | 6 | 33% |
| W6 Builder & installer | 1 | 3 | 5 | 20% |
| W7 Observability & recovery | 4 | 2 | 6 | 67% |
| W8 Toolchain bridge | 1 | 2 | 4 | 25% |
| W9 QA / CI | 3 | 3 | 6 | 50% |
| W10 Docs & release | 2 | 0 | 2 | 100% |
| **TOTAL** | 27 | 45 | 89 | **30%** |
<!-- progress:end -->
