# Review: atomsprout/vphone-windows — the "iOS in a window" reference

**Subject:** [atomsprout/vphone-windows](https://github.com/atomsprout/vphone-windows)
0.4.1, 2026-12-06. Windows-native port of
[vphone-linux](https://github.com/YahiaAngelo/vphone-linux) /
[vphone-cli](https://github.com/Lakr233/vphone-cli).

**Verdict:** it is the first public project that actually shows a real iOS
system in a normal Windows window with working Safari and networking. It is
**not** a shortcut for this repo's SM7150 target: it boots Apple's *virtual
research iPhone* image, not the Redmi Note 10 Pro rootfs. Keep it as the
product reference, not as code to port.

---

## 1. What it is

| Layer | Implementation |
|---|---|
| CPU | QEMU's TCG JIT (`qemu-vphone` fork), arm64 -> x86-64, no WSL at run time |
| GPU | `apple-gfx` device -> `reims-vgpu` -> `metal2vulkan` -> the Windows Vulkan driver |
| Window/input | SDL3 window opened by the graphics library; USB touch and keyboard |
| Image | vphone-linux's `create-vm.sh` restores Apple's firmware onto a 64 GB disk, in WSL2, once |

Tested combination: **iPhone17,3 / iOS 27.0.1**, 2x display scale. The maker
downloads the 12.3 GB iPhone IPSW and the 1.2 GB cloudOS image from Apple
(roughly 13.5 GB total), then restores and patches them on the user's machine.
No Apple files are distributed. No Apple ID, App Store or iMessage is
supported; App Store binaries are FairPlay-encrypted.

**Works on the test machine:** lock screen, home screen, Settings, Safari with
real pages, Weather with live data, widgets, video in Safari, touch and
keyboard, battery, clean shutdown, a screenshot/volume/home menu.  App
launches take ~3.5-5 s; scrolling in an open app ~70 fps.

**Known limits:** slow for the first minutes after boot, quiet sound, camera
shows no picture, no long-run stability testing, and OpenGL ES apps do not
render (Metal apps do, via MoltenVK).

## 2. Why it does not replace this repo's target

The guest is Apple's *virtual research iPhone*. It expects a paravirtual
`apple-gfx` device and a firmware image built for the vphone platform; that is
why a GPU-backed window and Metal work at all. `sweet` (SM7150) is real phone
hardware with a framebuffer panel and no such device, so:

- this repo cannot boot its arm64 iOS 16 rootfs on the vphone device;
- the `apple-gfx`/vgpu path cannot be attached to the SM7150 machine model;
- its working networking is the guest's own stack, not the `sweetnet=1`
  virtio-net driver this kernel needs.

The two projects share only the top-level shape: QEMU + a guest-side control
channel + a host window.

## 3. Host requirements versus this workstation

| Part | vphone-windows | This PC |
|---|---|---|
| RAM | 16 GB or more (tested 32 GB) | 11.8 GB |
| CPU | 16 performance threads tested (i9-14900F) | i5-10300H, 4C/8T |
| GPU | NVIDIA with `VK_EXT_external_memory_host` (RTX 4080 SUPER tested) | GTX 1650 — extension present |
| WSL2 | required for phone creation only | not installed; VBS/Hyper-V is on, so `wsl --install` would work |
| Disk | ~150 GiB free during creation (80 GiB WSL + 70 GiB phone) | D: 190.6 GB free (fits, tight) |

Creation took 2 h 11 min and the first Windows start about 13 min on the
reference machine. On 4 cores and 11.8 GB the launcher's default 8 GB guest
would leave very little for Windows, so this box is below spec rather than
blocked by a missing feature.

Other CPUs, AMD/Intel GPUs, second PCs and Windows 10 are unverified by the
project itself; only that one machine was tested.

## 4. What does transfer

- **OS-level idle suppression.** Their launcher/simulator tuning is
  `pmset -a displaysleep 0 sleep 0` plus screensaver idle 0. The iOS
  equivalent is the SpringBoard idle/lock key set this repo already writes
  (`SBDisableIdleSleep`, `SBDisableAutoDim`, `SBDontLockEver`, ...), which is
  exactly the layer the current CI work is fixing.
- **The product shape.** One window, a status line, Home/Lock/Screenshot/
  Shut-down actions, and scriptable control (`vphone-ctl.ps1`, `vphoned.py`)
  over the QMP/serial channel. This repo's `sweet-runner-ui.py`,
  `sweet-input.py` and `sweet-shot.py` already occupy that role.
- **A phone folder is made once and reused.** The image is separate from the
  emulator, so users do not rebuild it every launch.

The GPU path and the firmware patch set do **not** transfer; they depend on
the vphone device.

## 5. Sources

- Repository and README: <https://github.com/atomsprout/vphone-windows>
- How it works: <https://atomsprout.com/vphone-windows/blog/2026/12/06/how-it-works>
- Requirements: `docs/guide/requirements.md` in the repository
- Phone creation: `docs/guide/phone-folder.md` in the repository
