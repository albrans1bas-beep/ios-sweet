# GPU research spike — design note (W4)

Status: **research spike only**. Nothing here is built, and nothing is
measured. The verdict (§5) is: the host side of a real GPU path already
exists and already links into our fork — but the guest side does not,
and that is the whole job.

PLAN-V2 lists this item as "L2 GPU (research, later):
`reims-vgpu` + `metal2vulkan` from vphone". Both projects are by the
same author (steelbrain), both are public, and both changed fast in
2026 — everything below is as of **2026-12-02** and names the exact
commits checked, because either project can move under us.

## 1. The two projects

### reims-vgpu — the virtual GPU

`steelbrain/reims-vgpu` — "an experimental virtual GPU for macOS
guests". It gives x86-64 macOS running in QEMU on Linux or Windows
accelerated graphics, on the host GPU's Vulkan driver. The guest drives
it with macOS drivers of reims-vgpu's own, which `reims-ctl` puts in the
VM's OpenCore image, so there is nothing to install in the guest
yourself. `reims-ctl` also ships a QEMU build that uses it.

- Status 2026-12-02: **beta** ("largely stabilized… how well it runs
  can still depend on your host and its GPU"). Master at
  `3731afd9`, ~7,972 commits, 887 stars.
- Hosts: x86-64 Linux or x86-64 Windows for x86-64 macOS guests;
  arm64 macOS guests run on Apple Silicon (HVF) or arm64 Linux (KVM),
  and under TCG on x86-64 Linux (much slower).
- Windows: supported, newer than Linux. Install is PowerShell →
  MSYS2 + Git via winget, Windows Hypervisor Platform on (one admin
  step + one restart), then the library and QEMU build in MSYS2's
  CLANG64 shell with a Rust toolchain. Tested on an Intel UHD 630 on
  Windows 11; on Linux, tested on an RTX 5080 laptop GPU and a Radeon
  780M. Video decode uses the host GPU on Windows (Mesa VA-API over
  D3D12); encode is still software on Windows.
- Linux caveat: needs **Linux 7.2 or later** — before that the kernel
  hands an AMD GPU the wrong pages of guest memory (`/dev/udmabuf`).
  `reims-ctl doctor` checks.
- License: `GPL-2.0-or-later OR LGPL-3.0-or-later`. Compatible with our
  GPLv2 fork; see `docs/LICENSING.md`.

### metal2vulkan — the shader translator inside it

`steelbrain/metal2vulkan` — "Translate Metal shaders to Vulkan, also a
Metal Device API backed by Vulkan". It reads Metal AIR (a metallib, or
AIR bitcode), compiles it into Vulkan pipelines (SPIR-V), and offers
the Metal API itself on top of a Vulkan device. Three published crates:
`metal2vulkan` (translator), `metal2vulkan-runtime` (Metal API on
Vulkan via `ash`), `metal2vulkan-air` (AIR front end).

- Status 2026-12-02: **beta, 0.x** ("the API, the command line, the
  pipeline JSON and the emitted SPIR-V may change during the 0.x
  series. Version your cached outputs"). Master at `89fb4207`,
  ~9,711 commits, 355 stars. 0.2.0 is not on crates.io — depend on a
  git revision.
- Requirements: Rust 1.98 or newer; the runtime needs a **Vulkan 1.3**
  device. A compile that the device cannot run exactly fails with a
  typed refusal naming the Metal feature — it never returns a module
  that computes something else.
- License: same dual licence as reims-vgpu,
  `GPL-2.0-or-later OR LGPL-3.0-or-later`.
- **Not to be confused with `joshuaswarren/metal2vk`**, a different,
  smaller project (Metal compute kernels → Vulkan SPIR-V via
  clang/clspv, for MLX-style kernels on Apple Silicon under Linux).
  The one in the vphone/reims stack is steelbrain's.
- Independent evidence the approach works on real hardware: **UniXNU**
  (iPadOS on a Xiaomi Pad 6S Pro, Adreno 740) uses metal2vulkan to
  translate Apple's shader format (AIR) into SPIR-V in real time,
  feeding Mesa's Turnip driver — with a *native* kernel driver
  (`NativeAdreno`) on the guest side. That is the other shape of this
  solution: translation is proven, but it rides on a guest-side driver
  written for the specific GPU.

## 2. What is already in our fork

Checked against the pinned tree (`74a7cda5`, the `vphone` branch in
`ios-sweet-qemu`):

- `hw/display/apple-gfx.c` + `hw/display/apple-gfx-mmio.c` drive
  reims-vgpu: the device model implements the host side of Apple's
  ParavirtualizedGraphics device, and reims-vgpu is the library that
  implements it. `apple-gfx-mmio.c` is the arm64 MMIO variant, with a
  second MMIO region for the IOSurface device (guest IOSurfaces mapped
  to the host).
- `meson.build:733-737`: the device links `libreims_vgpu` as a static
  library, found through pkg-config
  (`PKG_CONFIG_PATH=<reims-vgpu>/target/dist-*/lib/pkgconfig`).
- `hw/display/meson.build:65`: the MMIO device builds when `pvg` is
  found and `CONFIG_MAC_PVG_MMIO` is set; `hw/vmapple/Kconfig`
  selects/implies it for the vmapple machines.
- `hw/vmapple/vresearch101.c:283-320` (`create_gfx`): the machine
  instantiates the device named by its `gfx-device` machine property
  at `0x30200000` (gfx window) + the IOSurface window, IRQ 0x11. Pass
  `gfx-device=none` and both windows become unimplemented devices —
  so the GPU is **opt-in per machine invocation**, and a build without
  reims-vgpu simply has no device to instantiate (it errors out if the
  named class is not in the build).
- **Windows gap, found in the same read:** `meson.build` only looks
  for reims-vgpu `if host_os in ['darwin', 'linux']`. On a Windows
  host the PVG device cannot even be configured into the build as the
  tree stands — even though reims-vgpu itself supports Windows. That
  is a fork-side patch (extend the host list, prove the MSYS2 Rust
  build links), not an upstream limitation.

Our fork CI builds (`qemu-fork-build.yml`, runs `46824256103` /
`46828477364`, both green) do **not** set `PKG_CONFIG_PATH` to a
reims-vgpu build, so `apple-gfx-mmio` is almost certainly absent from
those binaries. Nothing has proven the device present in our build
yet — §6 step 1 is that proof.

## 3. How the pieces fit together

```
iOS guest (Metal / AGX stack)
   │  needs a driver for the PVG device — DOES NOT EXIST (§4)
   ▼
apple-gfx-mmio  (QEMU device, already in the fork)
   │  drives libreims_vgpu (C API, reims_vgpu.h)
   ▼
reims-vgpu  (Rust, host side: windows, IOSurface, command streams)
   │  Metal AIR ──► SPIR-V ──► Vulkan pipelines
   ▼
metal2vulkan  (Rust crates, Cargo dep of reims-vgpu)
   ▼
host Vulkan 1.3 driver  (Windows: D3D12 via Mesa; Linux: native)
   ▼
host GPU
```

The top of the stack (QEMU device + host library + translator +
Vulkan) is done by other people and already wired into our fork. The
bottom (the guest driver) is the missing piece, and it is ours to
write or to wait for.

## 4. The gap: there is no iOS guest driver

reims-vgpu's guest drivers are **macOS** drivers. `reims-ctl` injects
them into a macOS VM's OpenCore image (x86-64) or via Ambrosia
(arm64); macOS 26.4+ is the supported guest. iOS is not macOS:

- iOS has no driver for the ParavirtualizedGraphics device, and no
  published one exists. Writing one means a new IOKit driver for iOS
  that speaks the PVG protocol to `apple-gfx-mmio`, presents
  IOSurfaces, and plugs into the iOS graphics stack — on a guest whose
  kernel we already patch, but whose Metal/AGX stack expects Apple's
  own GPU, not a paravirtual one.
- iOS Metal talks to AGX through `IOGPU` / `AGXDevice`; pointing that
  stack at a PVG device is not a configuration change, it is driver
  work plus whatever the AGX stack refuses to do without its firmware
  (`gfx_asc_fw` in the fork tree is the *native* ASC firmware path —
  a different thing, and not a shortcut).
- The UniXNU precedent (§1) shows the translation layer is the easy
  half: they got Metal working on Adreno by writing the native guest
  driver first and letting metal2vulkan do the shader translation.

So the honest statement for the plan: **GPU acceleration is blocked
on guest-driver work, not on host libraries.** Nothing in this spike
changes the R11 limit ("no GPU on x86", `docs/LEGAL-NOTICE.md`) or the
W4 item's status. The 2D path stays what it is: the framebuffer via
virtio-gpu / the existing viewer, with the 11 MB/frame copy still to
be removed by the "display path without per-frame copies" item.

## 5. Verdict

| Route | Verdict |
| --- | --- |
| reims-vgpu + `apple-gfx-mmio` (PVG device) | **The credible long-term route.** Host side exists, links into our fork already, runs on Windows via Vulkan, licence-compatible. Blocked only on the iOS guest driver (§4). |
| metal2vulkan on its own | **Not a standalone route for us.** It is a library inside reims-vgpu. Using it directly would mean re-implementing the PVG host side (windows, IOSurface, command streams) that reims-vgpu already is. Only revisit if reims-vgpu itself becomes unusable. |
| Native GPU passthrough / AGX firmware (`gfx_asc_fw`) | **Out of scope.** There is no Apple GPU on the x86 Windows host to pass through, and the ASC firmware path is for real Apple silicon, not a VM. |
| Keep software rendering | **The plan until the driver exists.** S1/S2/S3 (TCG, mixed-mode, dynarmic) are what make the emulator usable without a GPU; this track does not gate them. |

## 6. Next steps, in order

1. **Prove the device in our build (fork CI, no guest needed).**
   Build `libreims_vgpu` in the `qemu-fork-build.yml` Linux job
   (Rust toolchain + Vulkan headers in CI), set `PKG_CONFIG_PATH`,
   and assert the built QEMU lists `apple-gfx-mmio` as a device
   (`-device help` / `-machine help`). This turns "the fork links
   reims-vgpu" from a source reading into a CI fact. Cost: a CI job
   change; the reims-vgpu build itself is the unknown (build time,
   Rust version on the runner).
2. **Extend the PVG build to Windows (fork patch, no guest needed).**
   `meson.build` gates reims-vgpu to darwin/linux — extend it to
   Windows, following reims-vgpu's own MSYS2/CLANG64 install, and
   prove it in a Windows CI job (or on the user's machine, since the
   Windows smoke job only runs the launcher checks today). Until
   this lands, the GPU device cannot exist in the build the user
   actually runs.
3. **Scope the iOS guest driver (research, no guest needed).**
   Read what reims-vgpu's macOS guest driver does (protocol,
   IOSurface handling, command submission) and what iOS's AGX stack
   requires of a GPU device, and write the driver design note. This
   is the step that decides whether the track is months of driver
   work or a dead end — do it before promising any GPU date.
4. **Only then: driver + measure.** Build the driver, install it in
   the image, and measure scroll fps / app launch against the
   `docs/PERFORMANCE.md` baseline. No measurement before step 3
   exists to run.

## References

- `steelbrain/reims-vgpu`, master `3731afd9` (2026-12-02):
  README (beta status, Windows install, Linux 7.2 requirement,
  tested GPUs), `GPL-2.0-or-later OR LGPL-3.0-or-later`
- `steelbrain/metal2vulkan`, master `89fb4207` (2026-12-02):
  README (crates, 0.x beta, Rust 1.98+, Vulkan 1.3, typed
  refusals), same dual licence
- `joshuaswarren/metal2vk` — a *different* project; not the one in
  this stack (§1)
- UniXNU / iPadOS on Xiaomi Pad 6S Pro (Adreno 740): metal2vulkan
  AIR→SPIR-V in real time + native guest driver + Turnip
  (pbxscience.com, Oct 2026)
- Pinned fork tree `74a7cda5` (`ios-sweet-qemu`, branch `vphone`):
  `README.md:22,35` (reims-vgpu link), `hw/display/apple-gfx.c`,
  `hw/display/apple-gfx-mmio.c`, `hw/display/apple-gfx.h`,
  `meson.build:733-737` (pkg-config, darwin/linux only),
  `hw/display/meson.build:65`, `hw/vmapple/Kconfig:33,41`,
  `hw/vmapple/vresearch101.c:283-320` (`create_gfx`,
  `gfx-device` property, `0x30200000`)
- `docs/QEMU-FORK.md` (fork pin + build workflow);
  `docs/PERFORMANCE.md` (baseline the GPU would be measured
  against); `docs/LEGAL-NOTICE.md` (R11: no GPU on x86)
- PLAN-V2: "L2 GPU (research, later): `reims-vgpu` +
  `metal2vulkan` from vphone"
