# W5: clipboard + drag-and-drop

Design note for PLAN-V2 W5 and requirement R6 (screenshot, clipboard, file
drag-in works). Exit: copy text on the host, paste it in a guest app, and
drop a host file into the guest — and the reverse direction for text.

## Current state (2026-12-02)

- There is **no clipboard path at all** between host and guest, and no way
  to get a host file into a running guest.
- What exists is keystroke typing: `tools/sweet-keys.py --type` types host
  text into the guest over QMP `send-key` (commit `1983150c`). That moves
  text, but it is not a clipboard: nothing lands on the guest pasteboard,
  so apps cannot paste it, and there is no guest-to-host direction.
- Taps and gestures exist (`tools/sweet-input.py`, long-press + edge-back,
  commit `bec87c72`), so the guest side of a long-press → Paste menu can
  already be driven from the host.
- The guest has no network yet (`docs/VIRTIO-NET.md` is design only), so
  no clipboard sync over the network is possible — the channel has to be
  a QEMU device, not TCP.
- QMP takes one client at a time, so a host tool that talks QMP fights
  the runner/viewer for the monitor. Anything clipboard/file related
  should avoid QMP where it can.
- `tools/sweet-root-tweaks.py` already installs things into the image at
  build time (activation, daemons, containers, gestalt seed), so there is
  a known place to install a guest-side helper.

## Status 2026-12-02

The "no path at all" above is now out of date on the host side, and the
planned `sweet-share.py` was superseded: the host side consolidated
into the W8 bridge entry point `tools/sweetctl.py`, which already spoke
the framed bridge, instead of a second tool over the same channel.

- Clipboard host side done: `sweetctl clip-set TEXT` /
  `clip-get [--out FILE]` (commit `ff695769`), tested against the real
  `sweetbridge.c` host-test build.
- File-drop host side done: `sweetctl file-put FILE [--name NAME]`
  (commit `5bb78438`) — one file, 64 KiB chunk frames with a per-chunk
  sha256 and a progress line per chunk on stderr, whole-file sha256 from
  the final ack checked against the local file before success is
  reported; photos (jpg/jpeg/png/heic/heics/mp4/mov) to
  `/var/mobile/Media`, everything else to `/var/mobile/Media/Downloads`;
  directories rejected (they go through `sweetctl install`, which zips
  them first). Tested locally (45 checks: fake framed bridge + the real
  `sweetbridge.c` host-test build — a `.txt` lands in Downloads and a
  `.jpg` in Media, both byte-identical).
- Runner front end done (M3, LAUNCHER-UI.md build-order step 6): the
  "Files" panel in `tools/sweet-runner-ui.py` (commit `4d750366`) is the
  window over the same three `sweetctl` commands — file picker + "Send
  to guest", clipboard entry + "Copy to guest" / "Paste from guest" —
  on the runner's own `--mon` / `--outdir`, so it shares the one QMP
  session and never opens a second monitor client. Every action pings
  first: while the helper does not answer, the panel says "guest helper
  not installed yet" and the buttons stay disabled. Tested locally
  (113 checks in `tools/test_sweet_runner_ui.py`, commit `8338cd96`,
  under xvfb — including a fake framed bridge end-to-end run against
  the real `sweetctl.py`: a 70 KiB photo arrives byte-identical in
  Media, a `.txt` in Downloads, clipboard round-trips text with a
  newline). `clip-get` prints the text, so a paste loses
  leading/trailing whitespace — the exact-bytes form stays `sweetctl
  clip-get --out FILE`.
- Still open, needs a booted guest: the helper itself is not yet running
  in a guest, so whether a root daemon can write `UIPasteboard` and
  `/var/mobile/Media` is unproven, and the verify steps below (paste in
  Notes, file visible in Photos) are unrun. Guest → host file export
  stays out of scope for v1.

## The two problems, separated

Clipboard and file drop look like one feature in the UI ("share with the
guest") but they are different mechanisms with different failure modes.
Design them as one host tool over one channel, not two features.

## Clipboard

### Direction host → guest

Three rungs, in order. Stop at the first rung that works; do not build
rung 3 until rung 2 has failed in a booted guest.

1. **Keystroke typing (exists).** `sweet-keys.py --type` retypes the
   clipboard contents as key events. Good enough for short strings and
   passwords. Limits: no pasteboard entry (apps see typed text, not a
   paste), slow for long text, no images or rich text, and it needs the
   target field focused first.
2. **Guest helper + virtio-console channel (the real design).** A small
   guest-side helper, installed at image build time by
   `sweet-root-tweaks.py`, writes the text to the general pasteboard
   (`UIPasteboard`) on demand. The host sends it over the virtio-console
   channel that W8's `sweetctl` bridge is already planned to use — one
   channel for gestalt, clipboard and files, not three. The host side is
   a new tool, `tools/sweet-share.py send-text`, which reads the host
   clipboard and sends it; the user then long-presses → Paste in the
   guest app, driven by the existing `sweet-input.py long-press`.
3. **UI paste (fallback only).** Drive the guest's own long-press Paste
   menu from a host-side script. Fragile — menu position and timing vary
   per app — and it still needs the text to get onto the pasteboard
   somehow, so it is not a standalone solution. Only as a stopgap while
   rung 2 is being built.

### Direction guest → host

Same helper, opposite direction: `sweet-share.py get-text` asks the
helper for the current general-pasteboard string and puts it on the host
clipboard. Copy in the guest with the normal long-press → Copy, then
fetch. No polling: the fetch is explicit, so nothing exfiltrates the
guest pasteboard on a timer.

### What is deliberately out of scope

- Images and rich text on the pasteboard. Text first; images ride the
  file channel as files if an app needs them.
- Automatic clipboard sync. Explicit send/fetch only — syncing on a
  timer would fight the user and leak guest pasteboard contents to the
  host without an action.

## File drag-and-drop

### Direction host → guest

- Same virtio-console channel, same helper. `sweet-share.py send-file
  <path>` streams the file in chunks with a length-prefixed header and a
  checksum per chunk; the helper writes it to `/var/mobile/Media`
  (the PLAN-V2 W5 target). Chunking matters: virtio-console is a
  serial-style channel, not a disk — a 100 MB video must not be one
  write, and a failed chunk must be retryable without resending the
  whole file.
- Progress is reported per chunk on the host side, so a stalled transfer
  is visible instead of silent.
- Photos land where the Photos app looks; other files land in
  `/var/mobile/Media/Downloads` (create it if missing). Do not scatter
  files across app containers — the helper has no business knowing which
  app owns which container.

### Direction guest → host

Out of scope for v1, except screenshots, which already exist. File
export from the guest is a separate design (it needs a guest-side file
picker), not a clipboard feature.

### Fallback: build-time injection

If the live channel is not ready, files can still be injected into the
rootfs image at build time with `hfsplus-tools` (the W6 mechanism).
That covers fixtures and test data, but it is not drag-and-drop: it
needs a rebuild and a reboot. Ship it as the stopgap, label it as such
in the UI (R11), and do not call it drag-and-drop.

## The channel contract (to be built with W8)

One virtio-console device, one framing rule for every command:

- Length-prefixed frames: 4-byte length, then a JSON header
  (`{ "cmd": "clip-set" | "clip-get" | "file-put", ... }`), then the
  payload bytes for file transfers.
- Every command gets an acknowledgement frame (`ok` / `error` +
  message). No fire-and-forget: the host tool must know whether the
  pasteboard write or the file write actually happened.
- The helper is stateless between commands: each frame is self-contained,
  so a dropped connection loses at most one command.

## Guest helper: install and trust

- Installed at image build time by `sweet-root-tweaks.py`, alongside the
  other daemons and tweaks. It is a normal arm64 binary in the image,
  not a runtime injection.
- **Open question, shared with `sweetgestalthelp`**: how the helper is
  signed/trusted so launchd will run it. Whatever answer W3 finds for
  the gestalt stand-in (`docs/GESTALT-STANDIN.md`) applies here too —
  do not solve signing twice. If the helper cannot run, the whole design
  collapses to rung 1 (keystroke typing) plus build-time injection.

## Verify in a booted guest (first test)

1. Boot with the virtio-console device attached; the helper starts and
   answers a `ping` frame.
2. Host clipboard holds `hello sweet`; `sweet-share.py send-text`
   reports `ok`; long-press → Paste in Notes inserts `hello sweet`.
3. Copy `guest text` in the guest; `sweet-share.py get-text` prints
   `guest text` and the host clipboard holds it.
4. `sweet-share.py send-file photo.jpg` reports `ok` with matching
   checksum; the file is visible in Photos / `/var/mobile/Media`.
5. Kill the channel mid-transfer of a large file; re-send resumes or
   restarts cleanly instead of writing a corrupt partial file.

## Open questions (need a booted guest)

- Does the `virt` machine expose a virtio-console device the iOS serial
  stack enumerates, or does the guest need a device patch (same class of
  question as the USB controller in `docs/VIRTIO-NET.md`)?
- Which pasteboard API the helper can call without an app context —
  `UIPasteboard` from a daemon may behave differently from inside an app.
- Whether the helper runs as `mobile` or `root`, and what that means for
  writing to `/var/mobile/Media` and for the pasteboard server.

## Stop rule

If the guest helper cannot run (signing) after the W3 gestalt stand-in
has an answer, stop: ship rung 1 keystroke typing plus build-time file
injection as v1, state both limits in the UI (R11), and revisit when the
W8 bridge lands. Do not build a second, QMP-based clipboard path — QMP
is single-client and the wrong transport for bulk data.
