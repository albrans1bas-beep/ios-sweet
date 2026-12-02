# W4: GPU research spike — `reims-vgpu` / `metal2vulkan`

Research note for PLAN-V2 W4 ("L2 GPU (research, later)") and S3.
Status: spike only — no code, no build attempted. Read the sources,
then decide. Last checked 2026-12-02.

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

- Licence of `reims-vgpu` and `metal2vulkan` (needed for W11
  packaging; check before vendoring anything).
- Whether iOS 16's IOGPU stack binds `apple-gfx-mmio` at all, or
  whether that binding is specific to the iOS 27 / PCC research
  platform.
- Whether the guest needs the SEP for GPU work (SEP is the nettle
  link issue above) or the GPU path works without it.
- Memory cost: GPU command buffers and textures share guest RAM
  with TCG translation; measure `host_cpu_seconds_per_boot` and
  peak RSS, not just fps.

## Sources

- `vphone-linux` project summary: https://shadowgraph.io/YahiaAngelo/vphone-linux
- `vphone-linux` issue #20 (build/NVRAM/GIC/ramdisk fixes, submodule
  pins, pvg-disabled finding): https://github.com/YahiaAngelo/vphone-linux/issues/20
- `metal2vk` (different project — compute only, not used here):
  https://www.joshuawarren.com/projects/metal2vk/
