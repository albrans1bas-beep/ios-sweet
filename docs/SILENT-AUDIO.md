# W2: silent audio sink

Design note for PLAN-V2 W2. Exit: an app can open an audio session and
"play" without error, no sound reaches the host, and `coreaudiod` stops
logging device-missing errors in the first 5 minutes.

## Current state (2026-12-02)

- The QEMU `virt` machine has **no audio device at all**:
  `tools/qemu-sweet.py` attaches no sound hardware, and QEMU adds none
  to `virt` by default. The guest has no device that answers audio
  queries at all.
- iOS still asks. The path is: app (`AudioToolbox` / `AVFoundation`)
  → Core Audio HAL → `coreaudiod` (the audio server daemon) → the
  kernel audio driver (`IOAudioFamily`: `IOAudioDevice` /
  `IOAudioEngine` / `IOAudioStream`) → the codec hardware. With no
  device, `coreaudiod` has nothing to open, so system sounds (keyboard
  clicks, lock sound), Safari media, and any app that opens an audio
  session get errors — or silence-with-errors — instead of a working
  (if quiet) route.
- Whether `coreaudiod` spins or retries on the missing device is
  **unmeasured** — same class of problem as the gestalt stand-in (M0)
  and the battery/thermal stubs (W2): a delivered request with no
  reply. Count `coreaudiod` errors in a 5-minute ring dump before and
  after (see "Verify"); do not assume it spins.
- W2 in `docs/PROGRESS.md`: virtio-blk / gpu / input done; virtio-net,
  reachability and battery/thermal/power-source stubs have design notes.
  The silent audio sink is the last open W2 item.

## The idea

Do not model a codec. Publish a fake audio device whose engine accepts
buffers and discards them — a null sink. Fixed format (48 kHz, stereo,
32-bit float — Core Audio's native sample format), fixed volume, always
"playing". Same pattern as the gestalt and power stubs: a small set of
fixed, boring answers, not a real hardware model. An emulator does not
need a discharge curve or a DAC; it needs the audio server to stop
asking and the apps to stop failing.

## Approach 1 (first): a tiny kernel patch — fake `IOAudioDevice`

Add one small patch to the existing XNU patch series (same style as the
SweetFramebuffer / `sweet_panel` patches), registering a pseudo-device
that subclasses `IOAudioDevice` and publishes it in the IORegistry:

- The device creates one output `IOAudioEngine`, activates it with
  `activateAudioEngine()`, and adds the default controls (volume,
  mute) with `addDefaultAudioControl()` — the standard shape from
  Apple's `IOAudioDevice` documentation: a driver subclass must create
  at least one engine, activate it, and enumerate its controls.
- The engine's output path accepts each buffer, advances its sample
  counter, and discards the samples. It never touches hardware, never
  blocks on a DMA completion, and never underruns — there is nothing
  to underrun against.
- `coreaudiod` finds a device, opens a session, and "plays" into the
  void. System sounds and media calls return success; the host stays
  silent because no samples ever leave the guest.
- Format: one engine, 48 kHz stereo 32-bit float PCM. No input engine
  for now — the microphone stays absent; recording with no mic should
  fail fast, not hang (verify this, do not assume it).
- Why a kernel patch and not a device-tree node: a DT node still needs
  a driver to bind to it, and there is no codec driver for `virt`. A
  pseudo-device in the patch series needs no new hardware model and no
  QEMU-side device, and it follows the pattern the series already uses.
- Prior art: Apple's own `NullAudioDriver` sample (AudioDriverExamples)
  is exactly this shape — a virtual audio device with no hardware
  behind it.
- One check before writing the patch: `IOAudioEngine` was deprecated on
  macOS 10.10 in favour of user-space Audio Server Plug-ins, but iOS 16
  kernel extensions still use `IOAudioFamily`. Confirm the classes are
  present in the iOS 16 kernelcache (and which sample-rate / channel
  properties `coreaudiod` actually queries) from a booted guest's ring
  dump before writing the patch — do not write it blind.

## Approach 2 (fallback): DSC-patch the client side

If publishing a fake `IOAudioDevice` does not quiet `coreaudiod` (it may
also want codec-specific properties, a route, or a
`kAudioDevicePropertyDeviceIsRunningSomewhere` answer the stub does not
give), patch the client side the way the gestalt stand-in does: patch
`coreaudiod`'s view of the device list, or the `AudioSession` entry
points, in the DSC with the existing `patch-ios-dsc` tool (see
`docs/GESTALT-STANDIN.md`). This is a fallback, not the first try,
because it touches one daemon per patch instead of answering once in
the kernel. Patching `AudioServicesPlaySystemSound` alone to a no-op
is not enough — it would silence clicks while leaving real audio
sessions broken.

## Approach 3 (rejected for now): a QEMU-side audio device

QEMU has `virtio-snd` and PCI HDA devices, but iOS has a driver for
neither, so attaching one changes nothing in the guest — it would need
a guest driver too. Revisit only if the kernel patch proves impossible
*and* someone wants real host audio out. Then it stops being a stub and
becomes a real feature (route the discarded stream to the host), with
its own plan item.

## What the sink is not

- **Not host audio passthrough.** No sound reaches the Windows host.
  Real audio out is a separate M3 feature; the sink is the stub that
  keeps apps working until then.
- **Not a recording device.** Input stays absent; document it in the
  UI's unsupported-features list (M3 R11) rather than letting an app
  hang waiting for a mic.
- **Not a volume model.** Fixed volume, fixed format. If an app needs
  per-route volume, that is a later refinement, not part of the stub.

## Verify

- Boot the guest, take a 5-minute ring dump, and count `coreaudiod`
  errors / device-missing messages before and after the sink. Pass
  criterion: zero new audio errors after the sink, and no
  `coreaudiod` retry loop in the log.
- Play a system sound (keyboard click, lock sound) and a Safari media
  element: the calls return success, nothing surfaces an error to the
  app, and the host stays silent.
- Open Settings > Sounds: a volume slider that moves without error is
  a nice-to-have, not a gate.
- Recording path: open an app that requests the mic and confirm it
  fails fast with a clear error instead of hanging.

## Wiring

- Design only, 2026-12-02. Nothing here changes the image yet. When
  the patch is written it lands in the XNU patch series (0098+), and
  the CI smoke gains an audio check: play a system sound after unlock
  and assert no `coreaudiod` error appears in the ring dump.
- The sink is on by default once built — there is no reason to run
  without it, and unlike the reachability stub it cannot mask a real
  feature (there is no real audio hardware to mask).
