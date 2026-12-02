# Pinch gesture — W5 design note

2026-12-02. Design only; nothing here changes the image or the tools
yet. Pinch is the last open sub-item of W5 gesture polish (edge-back
and long-press shipped in `tools/sweet-input.py`, commit `bec87c72`);
this note records why it is deferred and the exact order of work that
unblocks it.

## Why pinch is impossible today

The whole input path carries one pointer:

- `tools/qemu-sweet.py` attaches `virtio-tablet-device,id=sweettab`
  (plus `virtio-keyboard-device`). Kernel patch 0082 binds only the
  **first** virtio-input device it finds in MMIO — `--input` picks
  which one is present "until the driver takes several".
- `tools/sweet-input.py` drives it with QMP `input-send-event`:
  absolute x/y mapped onto the tablet's 0..32767 range plus a single
  left-button down/up. The command targets the graphics device that
  owns a QemuConsole (`sweetgpu` by default — naming the virtio-tablet
  fails with "not bound to a QemuConsole"); the console routes the
  event on to the guest's virtio-input device.
- A pinch needs **two simultaneous contacts with overlapping
  lifetimes**. Backboardd's pinch recognisers (and UIKit's
  `UIPinchGestureRecognizer`) only fire when two touches are down at
  the same time and move together. One pointer, one button state
  cannot express that.

Two sequential swipes are not a pinch, and must never be shipped as
one: backboardd sees two separate one-finger pans, so Photos/Safari
would pan twice instead of zooming, and the second swipe would start
from wherever the first one ended. That is why `sweet-input.py`
deliberately has no `pinch` subcommand today.

## The route, in order

1. **Guest driver multi-touch first** (kernel patch, after 0082).
   The virtio-input driver must consume multi-touch slots — the
   Linux evdev multi-touch (type B) protocol: `ABS_MT_SLOT`,
   `ABS_MT_TRACKING_ID`, `ABS_MT_POSITION_X/Y`, one touch state per
   slot — and present both contacts to backboardd's HID services as
   a single multi-touch device. Two separate virtio-tablet devices
   are **not** a substitute: each is an independent pointer, and iOS
   would see two mice, not two fingers of one touch.
2. **QEMU side: an MT-capable device in the fork.** Stock
   `virtio-tablet` is a single-pointer device, so the device itself
   has to come from `ios-sweet-qemu` (S3) — the same class of work
   as the RAM-framebuffer console in `docs/DISPLAY-PATH.md`. The
   fork is where the device appears; the driver is where it is
   consumed. Note the fork's upstream import is currently blocked
   pending the owner's go-ahead (see `docs/PROGRESS.md`, S3), so
   this step cannot start yet.
3. **Host injection: check QMP first.** Verify whether QEMU 11.1.3's
   QMP `input-send-event` can express multi-touch at all (look for
   an MT event kind in QAPI `ui.json`). If it cannot, the fork needs
   its own injection path — a dedicated chardev or a QMP extension.
   Do not fake it with two interleaved `input-send-event` streams;
   that is the sequential-swipe mistake again, one layer down.
4. **Host tools, only after 1–3.** `sweet-input.py` gains
   `pinch CX CY R0 R1 [--steps N] [--ms M]`: two contacts on a line
   through the centre `(CX, CY)`, starting `R0` px from the centre
   and moving to `R1` px (`R1 > R0` = spread / zoom in,
   `R1 < R0` = pinch / zoom out). Both contacts go down before any
   move, step on the same clock, and go up after — the same
   down/move/up shape as `swipe`, with two contacts. `sweetctl.py`
   gains a `pinch` subcommand delegating to it, the way
   `tap` / `swipe` / `long-press` / `back` delegate today. The
   viewer two-finger gesture (Ctrl+drag or trackpad) is M3 runner
   work, after the CLI proves the gesture.

## Verify in a booted guest

- Photos: pinch out on a photo zooms in, pinch in zooms back out;
  no stray pan or tap fires.
- Safari: pinch on a page scales it. Maps: pinch zooms the map.
- Ring dump over the gesture shows two simultaneous touch streams
  (two tracking ids alive at once), not two sequential ones.
- Repeat 10 times: no dropped contact. A dropped second finger
  turns a pinch into a one-finger pan — that is the failure to
  watch for.

## What is not pinch

- **Double-tap to zoom**: two taps, already expressible with
  `sweet-input.py tap`. It zooms to a fixed level; it is not a
  continuous pinch.
- **Accessibility zoom**: a magnifier, a different feature, not a
  gesture.
- **Two-finger scroll**: same blocker, same fix — it also needs two
  simultaneous contacts, so it lands with pinch, not before it.

## Stop rule

One kernel-patch attempt for MT enumeration. If backboardd still
sees a single pointer after that attempt, stop: pinch stays out of
M3, and the UI's unsupported-features list (PLAN-V2 R11) keeps
saying so — `docs/PERFORMANCE-EXPECTATIONS.md` already lists "No
pinch gesture until the guest driver carries multi-touch". Revisit
only with the fork-side MT device in mind (step 2 above).

## Status

Design only, 2026-12-02. The W5 gesture-polish item stays in
progress until a booted guest proves a pinch; nothing in this note
changes tools, the image, or CI.
