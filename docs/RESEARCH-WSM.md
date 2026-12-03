# Code review: mxhm11cr/WSM — what transfers to ios-sweet

**Subject:** [mxhm11cr/WSM](https://github.com/mxhm11cr/WSM) @ `main`, 802 stars, 2026-12-02, C++20 + WebView2.
Windows Subsystem for macOS: a virtualized macOS x86_64 guest (`qemu-system-x86_64` + OVMF + OpenCore
+ a `reims-graphics-pci` ROM) whose individual app windows are composited into Win32 windows.

**Reviewed:** all of `src/` — `wsm-core/src/qmp_unix.cpp` (467), `wsm-core/src/vm_manager.cpp` (395),
`wsm-core/src/host_probe.cpp` (371), `wsm-runtime/src/window_streamer.cpp` (1377),
`wsm-runtime/src/guest_bridge.cpp` (185), `wsm-proto/include/wsm/protocol.hpp` (187),
`wsm-compositor/src/compositor.cpp` (756), `wsm-guest-agent/wsm_guest_agent.m` (314),
`tests/wsm_core_tests.cpp` (290), plus `docs/PERFORMANCE.md` and the packaging script.

**Licence: none.** No `LICENSE` in the tree, so the default is all rights reserved. This document is a
**design review, not a source of code to copy** — every item below is re-implemented in our own terms.
They also ship QEMU (GPLv2) with no licence of their own; that is their compliance question, not one we
should inherit.

**Verification level of their claims:** none of the numbers below are backed by CI or a published harness
(no `.github`, 290 lines of unit tests covering pure functions only). Treat them as *leads to verify on
our hardware*, which is exactly how §6 treats them.

---

## 1. The one finding that changes our display path: screendump/VNC hybrid

`window_streamer.cpp:834-950` is a hand-written **RFB 3.8 client** against QEMU's own `-vnc` server:
Raw encoding (`enc == 0`) plus `DesktopSize` (`-223`), ignoring everything else (`// never asked for
anything else`). Dirty rectangles are accumulated as `dirty_x0..dirty_y1` and only the changed rows are
uploaded to the compositor.

`window_streamer.cpp:951+` is the `capture_loop`, and its comment is the measured part:

> QEMU's VNC server checks the screen less often while it's quiet (up to seconds), so right after input
> the frames come from screendumps, which are always fresh; changes the app makes by itself (animations,
> new messages) come through VNC.
>
> (Tried: VNC only, with QEMU's refresh forced back to 30 ms after each input. **Measured slower than
> screendumps here: median 106 vs 68 ms key → pixel in Safari.**)

So the design is a **hybrid, chosen by measurement**: `typing = now - last_input < 1500 ms` selects
`screendump` while input is hot, VNC otherwise. Also `window_streamer.cpp:216-229`: change detection is a
**sampled hash (every 7th byte)**, and the per-frame PPM file goes to `%TEMP%` — on the system SSD — never
to the drive holding the runtime, so frame captures do not compete with the guest's own disk reads.

**Why this matters to us.** Our display path is `pmemsave` of `0x9c000000`, 16 MB per read, at an assumed
stride of 4500 and an assumed panel of 1125×2436. Three consequences we have already paid for:

| our current design | consequence |
| --- | --- |
| 16 MB blob per frame over QMP | expensive; caps the viewer at a low fps |
| QMP is single-client | viewer and `sweet-input.py` cannot coexist → we `taskkill` the viewer before every tap |
| hardcoded address/stride | 750×1334 work is blocked on "where is the surface", not on the guest |

An RFB client fixes the second one outright — VNC is a **separate TCP port and protocol**, so nothing
contends for QMP — and greatly reduces the first, because a caret blink costs a few hundred bytes rather
than 16 MB. It does not by itself fix the third, but it removes the stride/address assumption: RFB reports
the console's real geometry, so whatever the guest draws is what we get.

**Their negative result is as valuable as the positive one:** VNC *alone* was slower for input response
(106 vs 68 ms). QEMU's VNC throttles screen checks when idle, so a naive "just use VNC" viewer would look
smoother and feel worse. Copy the hybrid, not either half.

**Our change:** `-vnc 127.0.0.1:PORT` in `tools/qemu-sweet.py`, and `tools/sweet-rfb.py` — a ~200-line
RFB 3.8 client (Raw + DesktopSize, accumulate dirty rects) usable by `sweet-view.py` and by
`sweet-latency.py` for probing. `-vnc help` works on the QEMU 8.2 build our launcher resolves, so the
server side is already available; we do not need a fork patch for this.

## 2. QMP sessions must be persistent, one per hot path

`qmp_unix.hpp` documents the constraint we learned the hard way and then designed around badly:

> QEMU serves one client per QMP socket, so a session needs a socket of its own (RuntimeHost gives the
> runtime `wsm-in.sock` and `wsm-cap.sock`); when that socket isn't there it falls back to a per-command
> `QmpUnixClient` on the shared one.

> One QMP connection kept open for many commands (the `QmpUnixClient` pays a connect, the greeting and
> `qmp_capabilities` on every command, **which put that handshake into every keystroke and every frame**).

And in `capture_loop`: *"Its own QMP connection, kept open (a new one per screendump cost a handshake per
frame)."*

They solved the single-client wall by **multiplying sockets instead of serialising clients**: input gets
one, capture gets another, the human's viewer keeps the third. We serialised instead — kill the viewer,
open a session, tap, close — which is why driving our emulator is a choreography.

**Our change:** in `qemu-sweet.py`, add two more `-chardev socket,id=swin,path=...` +
`-qmp chardev:swin` pairs (`swin`, `scap`) beside the monitor; `sweet-input.py` and `sweet-latency.py`
hold a persistent session on their own socket. `tools/test_qemu_cmdline.py` already asks the real binary
about every chardev, so the whole thing is verifiable in CI.

## 3. HID injection pacing — and probably the answer to our unlock-gesture mystery

`qmp_unix.cpp:264-292`:

> Use explicit `input-send-event` down/up over one connection (rather than `send-key`'s async hold-time
> timer) and pace **below usb-kbd's 10 ms HID poll interval so its 16-entry queue never overflows and
> drops key-up / shift-up events** under WHPX jitter.

They also **release all modifiers before typing** (`shift`, `shift_r`, `ctrl`, `ctrl_r`, `meta_l`,
`meta_r` up) to clear anything a failed attempt left stuck.

**Why this matters to us.** We have an unexplained behaviour on record: the unlock gesture only works as a
**60-step drag at 45 ms/step**; 16-step and 30-step swipes are silently ignored. 45 ms is comfortably
above their 10 ms poll and their recommended pacing, while a 16-step swipe across the same distance is
~4× faster per event. A 16-entry queue with a 10 ms poll coalesces or drops that burst, the guest sees one
large jump instead of a drag, and the gesture recogniser rejects it. That is a hypothesis, but it is the
first mechanism anyone has offered for our observation that is consistent with the numbers.

**Our change:** document the floor in `sweet-input.py` (`SWIPE_MS_DEFAULT = 45` is right, do not "optimise"
it below ~12), and add modifier release before `key`/long-press sequences.

## 4. Guest↔host channel: shape confirmed, and it bounds issue #5

`wsm_guest_agent.m:235-254` — the guest agent binds **TCP 4445 inside the guest**; `vm_manager.cpp:91-94`
reaches it with `-netdev user,...,hostfwd=tcp:127.0.0.1:4445-:4445`. Their `protocol.hpp` carries a real
wire format: magic `0x57534D31`, plus reserved bands — `0x01xx` windows (`WindowCreated/Updated/Frame`),
`0x012x` input, `0x02xx` clipboard, `0x03xx` audio.

This confirms our issue #6 design (guest listener + host client over TCP) is the standard shape. It also
sharpens #5: their channel needs `virtio-net-pci`, and our iOS 16 guest has **no virtio-net driver**, so
their specific mechanism does not transfer. But the distinction matters for our issue text — our
`sweetctl` bridge already answers ping over TCP, so **host↔guest control does not need the NIC**; the NIC
is only needed for *guest outbound* traffic (Safari, DNS, app downloads). #5 should say that, because it
changes the priority: the NIC is a feature gap, not a blocker for automation.

## 5. Runtime lifecycle: a named state machine

`vm_manager.hpp`:

```
NotInstalled, Stopped, Starting, Booting, WaitingForGuest, Ready, Paused, Stopping, Crashed
```

`WaitingForGuest` is the state our CI gate is missing — my proposed "poll the panel every 60 s and
snapshot when the home band appears" *is* that state, unnamed. Naming it makes "the guest is up" a
condition rather than a sleep budget, which is exactly the failure mode of run `46942612833` (probe at
0.8 % lit at 33.75 and 41.4 min; both fixed passes landed before the guest was up).

Their snapshot calls match ours: `savevm`/`loadvm` through
`{"execute":"human-monitor-command","arguments":{"command-line":"savevm <tag>"}}`
(`vm_manager.cpp:335`), as do our `sweet-snap.py` / `--resume`.

## 6. Numbers worth re-measuring on our hardware

Their `docs/PERFORMANCE.md`, unverified and on their hardware (macOS x86_64 + WHPX + Vulkan GPU):

| claim | our current figure | note |
| --- | --- | --- |
| cold boot to ready 47–49 s | **~33 min** (iOS TCG, no GPU) | not comparable — theirs is HW-accelerated and same-arch. No action, just context. |
| resume from idle ~2.5 s | **~25 s** (loadvm, panel already drawn) | worth understanding: our 25 s is dominated by QEMU init + a 16 GB rootfs. Theirs is a small `disk.qcow2`. |
| warm app launch 1.4–2.4 s | **6–7 s** warm, 10–20 s cold | ours includes guest JS/SpringBoard, theirs is native macOS. |
| key → pixel ~46 ms median | **not measured** | we should measure this; `sweet-latency.py` already has the pieces (tap, poll, diff). |
| 68 ms screendump vs 106 ms VNC | n/a | the one number that decides our display design. Measure before switching. |

## 7. Defects not to copy

- `qmp_unix.cpp` `read_line()` does a **one-byte `recv` per character** (line ~100). Fine for QMP text
  volumes, wasteful for anything else; ours should read buffered and split on newlines.
- `QmpUnixConn::open()` calls `WSAStartup` per connection and `close()` calls `WSACleanup`. Their own
  `g_wsa_once` exists but the class still does per-connect startup/cleanup.
- `command()` matches `"return"` by **substring** while skipping up to 16 lines: a payload or error string
  containing the word `return` can be misread, and `EVENT` lines are skipped rather than parsed, so
  asynchronous events are invisible. Ours should parse JSON and keep a separate event queue.
- `screendump` **writes a PPM to disk and re-reads it** every frame. They mitigate placement (%TEMP%) but
  the round-trip is still there.
- Their tests cover pure functions (keycode maps, base64, ico, a socketpair framing test) — **nothing
  exercises QMP or RFB against a real QEMU**. Every number in §6 is therefore unreproducible by anyone,
  including them. Our suites already exceed this; keep it that way when borrowing.
- README admits the build "references development-machine paths and separately acquired dependencies".
  Not a template for our Windows packaging.

## 8. Adoption plan for ios-sweet

Ordered, each step independently verifiable:

1. **`tools/sweet-rfb.py` + `-vnc` in the launcher** (biggest win). Verify against a live boot: viewer
   stays up while `sweet-input.py` taps; measure key→pixel with and without VNC. Success = no
   `taskkill` needed, and the hybrid (screendump after input, VNC when idle) beats our `pmemsave`
   baseline on latency.
2. **Two dedicated QMP sockets** (`swin`, `scap`) with persistent sessions. Verify with
   `tools/test_qemu_cmdline.py` locally and in the Windows job.
3. **`WaitingForGuest` as a real state** in `qemu-sweet.py`/gate: replaces the two fixed snapshot passes
   from issue #1 with a poll loop that reports `lit N%` every minute.
4. **Input pacing + modifier release** in `sweet-input.py`, with the 10 ms/16-entry finding recorded as
   the reason the fast swipes were ignored.
5. **Protocol shape for the M3 UI**, borrowing the message-band layout from `protocol.hpp` rather than
   their code: `0x01xx` window, `0x012x` input, `0x02xx` clipboard, `0x03xx` audio.

Not adopted: WHPX (same-arch only — useless for ARM-on-x86, our dynarmic plan stands), `reims-graphics-pci`
(a GPU for a macOS **x86_64** guest; our guest is arm64e iOS with `AppleParavirtGPU`/AGX, so the ROM is
not portable), `isa-applesmc` OSK emulation (macOS only).

## 9. Adjacent projects this review surfaced

Not reviewed yet, but they define the state of the art for "iOS guest with a real GPU off Apple hardware",
which is the wall behind our 33-minute software-rendered boot:

- `Lakr233/vphone-cli` ★17,196 — virtual iPhone, Apple Silicon host.
- `YahiaAngelo/vphone-linux` ★367 — the same, **on Linux, via QEMU + `reims-vgpu` + `metal2vulkan`**.
- `steelbrain/metal2vulkan` ★357 — Metal → Vulkan translation.

Both iOS projects run Apple's `vresearch101` virtualisation-platform userland rather than a device IPSW
like our `d22ap`, and both are unlicensed, so they are reading material for the S2/S3 performance phase,
not dependencies.
