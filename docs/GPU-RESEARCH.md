# W4: GPU research spike — `reims-vgpu` / `metal2vulkan`

Research note for PLAN-V2 W4 ("L2 GPU (research, later)") and S3.
Status: spike only — no code, no build attempted. Read the sources,
then decide. Last checked 2026-12-02.

## Update 2026-12-02 — what a second pass verified

The original spike below (commit `195408ef`) still stands. This
update re-checked both projects live and read the pinned fork tree,
and it answers two of the old open questions while sharpening the
guest-side gap:

- **Licences — answered.** Both projects are dual-licensed
  `GPL-2.0-or-later OR LGPL-3.0-or-later` (reims-vgpu master
  `3731afd9`, metal2vulkan master `89fb4207`, both checked
  2026-12-02). Compatible with our GPLv2 fork; see
  `docs/LICENSING.md`. Nothing needs vendoring yet.
- **Windows-native build — no longer unproven upstream.**
  reims-vgpu now supports Windows directly: PowerShell install →
  MSYS2 + Git via winget, Windows Hypervisor Platform on (one admin
  step + one restart), library + QEMU built in MSYS2's CLANG64 shell
  with a Rust toolchain. Tested on an Intel UHD 630 on Windows 11;
  on Linux, on an RTX 5080 laptop GPU and a Radeon 780M. Video
  decode uses the host GPU on Windows (Mesa VA-API over D3D12);
  encode is still software on Windows. Windows support is newer
  than Linux's, and it is still unproven *for us* — the "do not
  attempt it on Windows first" advice below still stands.
- **The device is in our pinned fork tree — verified, not assumed.**
  In `74a7cda5` (`ios-sweet-qemu`, branch `vphone`):
  `hw/display/apple-gfx.c` + `hw/display/apple-gfx-mmio.c` drive
  reims-vgpu (the MMIO variant carries a second region for the
  IOSurface device); `meson.build:733-737` links `libreims_vgpu` as
  a static library via pkg-config
  (`PKG_CONFIG_PATH=<reims-vgpu>/target/dist-*/lib/pkgconfig`);
  `hw/vmapple/vresearch101.c:283-320` (`create_gfx`) instantiates
  the device named by the machine's `gfx-device` property at
  `0x30200000` (+ IOSurface window, IRQ 0x11), and
  `gfx-device=none` leaves both windows as unimplemented devices.
  So the GPU is opt-in per machine invocation, and a build without
  reims-vgpu has no device to instantiate.
- **Windows gap in our own tree, found in the same read.**
  `meson.build` only looks for reims-vgpu
  `if host_os in ['darwin', 'linux']` — on a Windows host the PVG
  device cannot even be configured into the build as the tree
  stands, even though reims-vgpu itself supports Windows. That is
  a fork-side patch (extend the host list, prove the MSYS2 Rust
  build links), not an upstream limitation.
- **Our fork CI does not build it yet.** The fork build runs
  (`46824256103`, `46828477364`, both green) do not set
  `PKG_CONFIG_PATH` to a reims-vgpu build, so `apple-gfx-mmio` is
  almost certainly absent from those binaries. First proof step:
  build `libreims_vgpu` in the fork CI Linux job and assert the
  built QEMU lists `apple-gfx-mmio`.
- **The guest-side gap is sharper than "unverified binding".**
  reims-vgpu's guest drivers are **macOS** drivers — `reims-ctl`
  injects them into a macOS VM's OpenCore image (x86-64) or via
  Ambrosia (arm64); supported guests are macOS 26.4+. iOS has no
  driver for the ParavirtualizedGraphics device and no published
  one exists. iOS Metal talks to AGX through `IOGPU`/`AGXDevice`
  and expects Apple's own GPU, so pointing it at a PVG device is
  new IOKit driver work, not a configuration change. The
  `gfx_asc_fw` code in the fork tree is the *native* ASC firmware
  path for real Apple silicon, not a shortcut.
- **Independent evidence the translation half works.**
  **UniXNU** (iPadOS on a Xiaomi Pad 6S Pro, Adreno 740) uses
  metal2vulkan to translate Apple's shader format (AIR) into
  SPIR-V in real time, feeding Mesa's Turnip driver — with a
  *native* kernel driver (`NativeAdreno`) on the guest side. The
  lesson: the shader translation is the easy half; the guest-side
  driver is the work, in both projects.
- **metal2vulkan current state.** Beta, 0.x ("the API, the command
  line, the pipeline JSON and the emitted SPIR-V may change during
  the 0.x series. Version your cached outputs"). 0.2.0 is not on
  crates.io — depend on a git revision. Needs Rust 1.98+ and a
  Vulkan 1.3 device. A compile the device cannot run exactly fails
  with a typed refusal naming the Metal feature; it never returns
  a module that computes something else. Three published crates:
  `metal2vulkan` (translator), `metal2vulkan-runtime` (Metal API
  on Vulkan via `ash`), `metal2vulkan-air` (AIR front end).
  It is a library *inside* reims-vgpu (a Cargo dependency of it);
  using it standalone would mean re-implementing the PVG host side
  (windows, IOSurface, command streams) that reims-vgpu already
  is — only revisit if reims-vgpu itself becomes unusable.
- **Linux host caveat.** reims-vgpu needs Linux 7.2 or later —
  before that the kernel hands an AMD GPU the wrong pages of guest
  memory (`/dev/udmabuf`). `reims-ctl doctor` checks.

Net effect on the verdict below: unchanged — **L2, after the S3 fork
exists, guest driver still the blocker**. The R11 limit ("no GPU on
x86", `docs/LEGAL-NOTICE.md`) stands. What changed is the shape of
the work: the host side is now a CI-wiring job plus one meson patch,
and the guest side is a driver project to scope before any GPU date
is promised.

## What it is

`vphone-linux` (YahiaAngelo, updated 2026-11-27) runs a virtual
iPhone on Linux x86_64 or Windows WSL2 using QEMU, a paravirtual GPU
(`reims-vgpu`), and Metal-to-Vulkan translation (`metal2vulkan`). It
reuses the same VM bundles as `vphone-cli` and can create them
entirely on Linux. The guest runs on Apple's `vresearch101` research
platform (`-M vresearch101`; `-M vmapple2` for macOS guests), not on
QEMU's generic `virt` machine.

The stack is three submodules (pinned in `vphone-linux` issue #20,
2026-11-02):

| Piece | Role | Pin (Nov 2026) |
| --- | --- | --- |
| `qemu` (vphone branch) | QEMU with the Apple-silicon machine types and the paravirtual-GPU device | `3ed85774` |
| `reims-vgpu` | Paravirtual GPU: QEMU-side device + host-side Vulkan renderer (Rust) | `8ca9b8fb` |
| `metal2vulkan` | Translates the guest's Metal shaders / Metal device API to Vulkan | `fb0bd570` |

## How the chain works

1. The guest's Metal / IOGPU stack talks to the paravirtual GPU
   device (`apple-gfx-mmio`) that QEMU exposes on the research-platform
   machine — not to real Apple GPU hardware.
2. QEMU forwards the GPU commands to `reims-vgpu` on the host.
3. `metal2vulkan` translates the Metal calls to Vulkan.
4. The host GPU (any Vulkan-capable GPU) executes them; frames come
   back to the guest's display.

So the guest believes it has a GPU, and the host GPU does the work.
This is the only known route to real GPU acceleration for an iOS
guest — everything else in our plan (S1 framebuffer, S2 mixed-mode,
S3 dynarmic) only makes the CPU side faster. It complements S3
rather than replacing it: dynarmic speeds up translation, the GPU
path speeds up rendering. S1 scroll is 12–18 fps; S3 targets 40–60
fps, and that target is only credible with a GPU behind it.

## What it is not

- `metal2vulkan` (the vphone-linux submodule, steelbrain) is **not**
  `joshuawarren/metal2vk`. The latter is a separate, newer project
  that compiles Metal *compute kernels* to Vulkan SPIR-V via
  clang/clspv for MLX-style ML workloads on Linux. Compute-only, no
  Metal device API, not part of the vphone-linux stack. Do not mix
  the two up when reading docs or filing issues.
- It is not a drop-in for our current setup. Our guest runs on
  QEMU `virt` with a virtio-gpu framebuffer (`SweetFramebuffer`,
  software rendering). The reims path needs the research-platform
  machine type, its device tree, and the guest's IOGPU stack binding
  `apple-gfx-mmio` — none of which our payload has today.

## Build and integration facts (from the project's own issue #20)

- QEMU needs `--enable-pvg`; the device is compiled out otherwise
  (`-Dpvg=disabled`, `CONFIG_MAC_PVG_MMIO` unset, `Dependency
  reims-vgpu … skipped`). The build is fragile in exactly the way
  our CI has already bitten us: `build.sh` hardcodes
  `PKG_CONFIG_PATH=…/reims-vgpu/target/dist-vulkan/lib/pkgconfig`,
  but `make -C reims-vgpu` writes its dist under `$CARGO_TARGET_DIR`
  when that variable is set, so the path misses and the GPU device
  silently disappears from the build. Any CI for this must assert
  `apple-gfx-mmio` exists in the built binary, the same way `xnu.yml`
  now asserts patch markers.
- The same issue records the nettle link failure (`nettle_ecc_point_set
  / nettle_sha384_digest … DSO missing`): `hw/arm/apple-silicon/sep.c`
  needs nettle/hogweed/gmp while QEMU builds crypto on gnutls. This
  is the same nettle ≥ 3.10 blocker already listed for S3 in PLAN-V2
  §3.2 — the GPU path and the dynarmic path share it.
- `reims-vgpu` is Rust (cargo build, `target/dist-vulkan`). It is
  developed and built on Linux / WSL2. A Windows-native build is
  unproven; our product target is Windows x86-64, so the host side
  would need either a Windows build of the Rust crate plus a Vulkan
  driver on the user's GPU, or the whole GPU path running under WSL2
  with the display streamed back — a product decision, not a detail.
  (Update 2026-12-02: upstream now supports Windows natively —
  see above. Still unproven for us.)

## Decision

**L2, after S1/S2 and after the S3 QEMU fork (`ios-sweet-qemu`)
exists.** Reasons, in order:

1. It needs our own QEMU fork with `--enable-pvg` wired in and the
   research-platform machine type — that fork is S3 work, not S1.
2. The guest side (IOGPU binding `apple-gfx-mmio` on our payload)
   is unverified for iOS 16 on our kernel patch series; the public
   evidence is iOS 27 / macOS 27 on newer platforms.
3. The payoff (scroll fps) only matters once the CPU side is fast
   enough for the GPU to be the bottleneck. Today the CPU is the
   bottleneck.

**Do not** start this before M1 (S1 complete). **Do not** attempt it
on Windows first.

## First step, when we get there

1. On a Linux host, build the `vphone-linux` stack exactly as
   documented (qemu + reims-vgpu + metal2vulkan at the pins above).
2. Boot our iOS 16 payload under `-M vresearch101` with the GPU
   device enabled and watch the ring dump for the guest binding
   `apple-gfx-mmio`. If it does not bind, the spike stops there —
   report the exact driver / device-tree mismatch.
3. If it binds, run the S1 metric harness: `scroll_fps`,
   `boot_to_home`, `tap_latency_ms`, `app_launch_s`. Pass is
   scroll ≥ 30 fps with no regression in boot-to-home vs the S1
   baseline in `docs/PERFORMANCE.md`.
4. Only then scope the Windows host side (native Rust build vs
   WSL2 + streamed display).

## Open questions

- ~~Licence of `reims-vgpu` and `metal2vulkan` (needed for W11
  packaging; check before vendoring anything).~~ Answered
  2026-12-02: both `GPL-2.0-or-later OR LGPL-3.0-or-later` — see
  the update at the top.
- Whether iOS 16's IOGPU stack binds `apple-gfx-mmio` at all, or
  whether that binding is specific to the iOS 27 / PCC research
  platform. (Sharpened 2026-12-02: there is no iOS PVG driver at
  all — reims-vgpu's guest drivers are macOS drivers. Scoping that
  driver is the step that decides whether the track is months of
  driver work or a dead end.)
- Whether the guest needs the SEP for GPU work (SEP is the nettle
  link issue above) or the GPU path works without it.
- Memory cost: GPU command buffers and textures share guest RAM
  with TCG translation; measure `host_cpu_seconds_per_boot` and
  peak RSS, not just fps.
- Fork-side: extend the PVG meson gate to Windows, and wire
  `libreims_vgpu` into the fork CI build with an
  `apple-gfx-mmio`-present assertion (both found 2026-12-02).

## Sources

- `vphone-linux` project summary: https://shadowgraph.io/YahiaAngelo/vphone-linux
- `vphone-linux` issue #20 (build/NVRAM/GIC/ramdisk fixes, submodule
  pins, pvg-disabled finding): https://github.com/YahiaAngelo/vphone-linux/issues/20
- `metal2vk` (different project — compute only, not used here):
  https://www.joshuawarren.com/projects/metal2vk/
- `steelbrain/reims-vgpu`, master `3731afd9` (checked 2026-12-02):
  README (beta status, Windows install, Linux 7.2 requirement,
  tested GPUs), `GPL-2.0-or-later OR LGPL-3.0-or-later`
- `steelbrain/metal2vulkan`, master `89fb4207` (checked 2026-12-02):
  README (crates, 0.x beta, Rust 1.98+, Vulkan 1.3, typed
  refusals), same dual licence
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
