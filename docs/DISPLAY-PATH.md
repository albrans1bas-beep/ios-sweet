# Display path without per-frame copies (W4 / S1)

2026-12-02. Design note for the PROGRESS.md item
"Display path without per-frame copies" (W4 Graphics & performance).

## 1. What the viewer does today

`tools/sweet-view.py` shows the guest screen by looping, once per frame:

```
QMP stop -> pmemsave FB_BASE (0x9c000000), 1125 x 2436 x 4 B -> QMP cont
```

The kernel draws into that fixed physical framebuffer (`FB_BASE`,
1125x2436 BGRA32, stride 4500 B) through the SweetFramebuffer driver.
One frame is 1125 * 2436 * 4 = 10,963,200 bytes (~11 MB), pushed through
the QMP control channel as a file write and then read back by the viewer.
At the viewer's default `--fps 2` that is ~21 MB/s of copies plus a
`stop`/`cont` pair per frame — the guest loses a scheduling slice on
every frame, and the QMP socket is busy moving pixels instead of
carrying input and monitor commands. `docs/PERFORMANCE.md` §4 states
the same number and the same conclusion: do not copy 11 MB per frame.

`tools/sweet-shot.py` uses the identical stop/pmemsave/cont sequence,
but only for one frame on demand. That is fine and stays: a one-shot
screenshot is not the problem; the per-frame live-view loop is.

## 2. Why QEMU's own display does not just work

`tools/qemu-sweet.py` already offers `--display sdl|gtk|egl-headless|none`
and `--vnc`, and the `--gpu` flag adds `-device virtio-gpu-pci`. But
none of that shows the guest screen today, for one reason: **the guest
never drives virtio-gpu**. The iOS guest has no virtio-gpu driver; it
writes pixels straight into RAM at `FB_BASE` and the SweetFramebuffer
driver is the only thing that knows about the panel. QEMU's display
consoles show what the emulated GPU presents, and the emulated GPU is
never given a scanout — so `-display gtk` shows a blank console while
`sweet-view.py` keeps copying frames over QMP.

The `virtio-gpu-pci` device is in the command line for a different
reason (see `qemu-sweet.py`): QMP `input-send-event` targets a graphics
device, so the device exists purely as an injection entry point for
touch and key events. That is load-bearing — see §4.

On a GPU-less CI runner `egl-headless` cannot initialise at all: QEMU
8.2 and 11 both exit with `egl: no drm render node available` when
`/dev/dri/renderD*` is missing, even with `qemu-system-modules-opengl`
installed (rootfs run 99). `rootfs.yml` therefore defaults to
`display=none`, which still creates the console `input-send-event`
needs, and `tools/check-qemu-display.sh` refuses `egl-headless` before
the image build instead of letting QEMU die after it.

## 3. Options

### A. QEMU-side RAM-framebuffer display (recommended)

Add a small display device to our QEMU fork (`ios-sweet-qemu`, S1)
that exposes the RAM framebuffer at `FB_BASE` as a QEMU console:
a `DisplaySurface` backed by guest RAM, refreshed on the normal
console dirty-tracking path, sized from the `--panel` profile
(1125x2436 today, 750x1334 once the panel profile lands). Then
`-display sdl` / `gtk` / `vnc` all show the guest with no per-frame
copy: the host compositor reads the surface directly, and QMP is
free for input.

This is the only option that removes the copy *and* keeps the
existing input path, because the console it creates is also the
console `input-send-event` routes pointer events through. It is
fork work, not guest work: no XNU patch, no new guest driver, and
the guest's `FB_BASE` contract is already stable (sweet-view.py,
sweet-shot.py and `sweet-latency.py` all rely on it).

Open questions for the implementation: how the surface learns the
framebuffer address/stride (a QEMU `-device` property set by
`qemu-sweet.py` is the obvious channel; hard-coding `0x9c000000`
is the fallback), and whether refresh is driven by a timer or by
dirty-page tracking on the framebuffer range. Timer first; dirty
tracking only if the timer costs measurable TCG time.

### B. Guest virtio-gpu driver (deferred, not now)

Write an XNU driver that submits real virtio-gpu commands, so the
guest's compositor draws through the emulated GPU and QEMU's
display path works unmodified. This is the architecturally clean
endpoint — and the same driver is the on-ramp to the L2 GPU work
(`docs/GPU-RESEARCH.md`, `reims-vgpu` / `metal2vulkan`) — but it is
a new kernel driver plus a CoreAnimation path that today bypasses
it entirely, so it is S3-adjacent work, not an S1 free win. Do not
start it until option A is measured.

### C. Mitigations without new code (do now, keep regardless)

These shrink the copy but do not remove it; they are worth doing
because option A needs the fork to exist first:

- **750x1334 panel profile**: 2.7x fewer pixels per frame
  (`docs/PERFORMANCE.md` §5), so ~4 MB per frame instead of ~11 MB.
- **RGB565 framebuffer**: halves the bytes again (~2 MB per frame
  at 750x1334). Needs the SweetFramebuffer pixel format changed;
  guest-side, no QEMU change.
- **Present every 2nd–3rd frame** (PERFORMANCE.md §5: 30 fps
  instead of chasing 60): fewer `stop`/`cont` pairs, less guest
  stall. `sweet-view.py --fps` already exposes the knob.
- **Skip unchanged frames**: the viewer already writes PNGs only
  on change; the pmemsave itself cannot be skipped without a
  cheaper change signal (a framebuffer hash would need the same
  read). Not a real saving until option A lands.

## 4. Constraint: the display console must stay

Whatever replaces the viewer, a graphics console has to exist.
`qemu-sweet.py` documents why: with `-nographic`/`-nodefaults`
there is no graphics console, QMP `input-send-event` has no handler
for pointer events and drops them (keyboards still work, because
`send-key` uses the text console). Today `--vnc` is added for
exactly that reason — the VNC console exists only to give the input
layer somewhere to route pointer events to, and nothing reads the
VNC stream. Option A satisfies this by construction (it *is* a
console); options B and C keep the current VNC/virtio-gpu console
in place. Any future change that removes `-display` or `--vnc`
must re-verify that a tap still reaches the guest.

## 5. Acceptance

- Live view at 30 fps with no `stop`/`cont` pair per frame and no
  11 MB QMP copy per frame (measure: QMP traffic and guest stall
  time while the viewer runs).
- Tap latency and scroll smoothness do not regress versus the
  pmemsave viewer (baseline: `docs/metrics-baseline.json`,
  tap 9700 ms, app launch 18.9 s).
- `sweet-shot.py` one-shot screenshots keep working unchanged.
- Input still reaches the guest with the new display in place
  (tap Settings -> `exec Preferences` in the ring log).

## 6. Build order

1. Mitigations in §3C (panel profile, `--fps` discipline) — no
   fork needed.
2. Option A in the `ios-sweet-qemu` fork, behind the existing
   `--display` flag in `qemu-sweet.py`; `sweet-view.py` becomes a
   fallback for headless/CI use and keeps its pmemsave path.
3. Measure (§5). Only then consider option B.
