# Guest bridge — design note (W8 rung 2, PLAN-V2)

Status: design only, 2026-12-02. Nothing here changes the image yet.
Goal: make `sweetctl launch` / `sweetctl install` actually reach the
guest, so a host command can open an app or install one without driving
the touchscreen and without a rebuild.

## Where rung 1 stands

`tools/sweetctl.py` (commit `f2ef9566`) is the host-side entry point.
Everything except `launch` / `install` already works by delegating to
the sibling tools. `launch` / `install` speak the guest bridge — one
length-prefixed frame per command over a TCP loopback endpoint
(`tcp:127.0.0.1:PORT`, written to `OUTDIR/bridge.txt` next to `mon.txt`,
same `D:\ios\run\out` convention) — e.g. `{"cmd": "launch", "bundle_id":
"com.apple.Preferences"}`, answered with `{"ok": true}` or `{"ok":
false, "error": ...}`. TCP loopback only, on every host (issue #6):
Windows has no Unix-domain sockets, and a second transport is a
second thing that can go untested. Until the guest side exists both
commands exit 2 with a plain message instead of pretending to work.
`install` already stages the file under `OUTDIR/stage/` first, so the
payload is ready when the bridge lands.

What does not exist yet is anything on the other end of that socket:
no QEMU device, no guest-side helper, no launchd job. This note
defines all three, and reconciles two protocol sketches that already
exist in the repo.

## The two sketches to reconcile

- `sweetctl.py` speaks **JSON-lines over a Unix socket**, 10 s
  timeout, one request → one line of response. Fine for control
  commands, but it cannot carry a binary payload: installing an
  `.app` means moving megabytes, and base64-ing them through JSON
  lines would be slow and memory-hungry on both ends.
- `docs/CLIPBOARD-DRAGDROP.md` (commit `7923b363`) proposes
  **length-prefixed frames** over one virtio-console channel shared
  by clipboard and files: 4-byte length, then a JSON header
  (`{"cmd": "clip-set" | "clip-get" | "file-put", ...}`), then payload
  bytes for file transfers, with an acknowledgement frame for every
  command and a stateless helper (each frame self-contained, so a
  dropped connection loses at most one command).

**Decision: one framing everywhere — length-prefixed frames.** The
clipboard framing wins because it is the only one that carries files,
and `launch` / `install` need the file path too (`install` streams
the bundle). Consequences, recorded here so they are not rediscovered
later:

1. `sweetctl.py`'s `bridge_call` must be updated to frame/unframe
   when rung 2 lands: send a 4-byte big-endian length + UTF-8 JSON
   header (+ payload for `install`), read one framed response. The
   JSON shape of requests and responses does not change, only the
   transport framing, so the `{"ok": ...}` contract stays.
2. The bridge endpoint stops being a socket `sweetctl` invents and
   becomes the TCP loopback endpoint of the QEMU chardev the
   virtio-console host end listens on (see "QEMU side" below),
   written to `OUTDIR/bridge.txt`. `sweetctl` connects to it
   directly; no relay process in between.

## QEMU side (host)

`tools/qemu-sweet.py` today has **no** virtio-serial / virtio-console
device. Its only serial use is `-serial file:<out>/serial.txt`, the
guest console log — that port stays exactly as it is; the bridge is a
second, separate device, never muxed onto the log port.

The launcher gains a `--bridge` switch (on by default once the guest
helper ships, off until then) that adds:

```text
-chardev socket,id=sweetbridge,host=127.0.0.1,port=<free port>,server=on,wait=off
-device virtio-serial-device
-device virtserialport,chardev=sweetbridge,name=org.sweet.bridge
```

(QEMU has no `tcp` chardev backend — `-chardev tcp,...` is refused with
"'tcp' is not a valid char driver name", which killed rootfs run
46870937857 in the smoke test. The TCP listener is a `socket` chardev;
only the endpoint sweetctl connects to stays spelled `tcp:`.)

and writes the endpoint (`tcp:127.0.0.1:<port>`) to `OUTDIR/bridge.txt`
next to `mon.txt`, so `sweetctl` keeps finding it through `--outdir`
with no new flag. The guest-side name `org.sweet.bridge` is the port
the helper opens; it is also the name the clipboard/file commands
address, so W5 needs no second device.

Open question, answerable only in a booted guest (same class of
question as the USB controller in `docs/VIRTIO-NET.md`): does XNU on
`virt` enumerate a virtio-console device, and does iOS user space
expose it as a `/dev` node a daemon can open? The kernel already
carries virtio drivers for blk, gpu and input (patch 0082 bound the
first virtio-input device), so a virtio-console driver patch in that
same style is the expected route if enumeration fails — one patch
attempt, then the stop rule below applies.

## Guest side: the `sweetbridge` helper

One daemon, one channel, three users: W8 bridge commands
(`launch` / `install` / `ping`), W5 clipboard (`clip-set` /
`clip-get`) and W5 file drop (`file-put`). One helper, not three,
because the hard parts — signing, launchd, the channel — are
identical for all of them and solving them three times is how the
project stalls.

- **Binary:** `/usr/local/bin/sweetbridge`, C, iphoneos SDK, arm64e —
  the same build pattern as `tools/mgprobe.c`, not Swift. The W8
  "Swift-for-Windows + SDK headers" item stays open and is not needed
  for this helper; C avoids it.
- **Install:** at image build time by `tools/sweet-root-tweaks.py`,
  alongside the other daemons and tweaks — a normal arm64 binary in
  the image, not a runtime injection.
- **Start:** a launchd job using the same repurposed-job pattern as
  `mgprobe` (exact cache key, `RunAtLoad`), or a new LaunchDaemon
  plist + compiled-cache entry like `lsd` / `containermanagerd`.
- **Runs as:** root. `install` has to write into `/Applications`,
  which a `mobile` process cannot do. Whether a root daemon can also
  write the general pasteboard (`UIPasteboard` from outside an app
  session) is an open question — if it cannot, the clipboard half
  splits out into a small `mobile` helper the bridge talks to, and
  the bridge stays the single channel. Do not guess; test in a
  booted guest.
- **Stateless between commands:** each frame is self-contained. The
  helper keeps no session, so a killed channel loses at most one
  command and the next `ping` re-proves the bridge.

## Protocol

One frame = 4-byte big-endian length `N`, then `N` bytes: a UTF-8
JSON header, then the binary payload for the commands that carry one
(`file-put`, `install`). Every command gets one framed acknowledgement
(`{"ok": true, ...}` or `{"ok": false, "error": "..."}`); no
fire-and-forget. Timeouts live on the host side: 10 s for `ping` /
`launch` / `clip-set` / `clip-get` (the current `sweetctl` default),
120 s idle for `install` / `file-put`, with a progress ack per chunk
so a stalled transfer is visible instead of silent.

| Command | Header | Payload | Answer |
| --- | --- | --- | --- |
| `ping` | `{"cmd": "ping"}` | — | `{"ok": true, "version": "1"}` |
| `launch` | `{"cmd": "launch", "bundle_id": "..."}` | — | `{"ok": true}` or error |
| `install` | `{"cmd": "install", "name": "Foo.app", "size": N}` | the bundle bytes, chunked | `{"ok": true}` or error |
| `clip-set` | `{"cmd": "clip-set", "text": "..."}` | — | `{"ok": true}` or error |
| `clip-get` | `{"cmd": "clip-get"}` | — | `{"ok": true, "text": "..."}` |
| `file-put` | `{"cmd": "file-put", "path": "name", "size": N}` | file bytes, chunked | `{"ok": true, "sha256": "..."}` or error |

Chunking follows the clipboard note: a 100 MB file must not be one
write, a failed chunk is retryable without resending the whole file,
and every chunk is checksummed. `install` is `file-put` plus the
install step — the host streams the bundle to a guest staging
directory, then the helper installs it (see below) and only then
answers. The `{"ok": ...}` shape is the same one `sweetctl` already
expects, so the host side needs no new parsing.

### `launch` — what the helper actually does

Ask the system to open the bundle id and report whether it worked.
First attempt: `LSApplicationWorkspace openApplicationWithBundleID:`
(or the equivalent `SB` open call available to a daemon). The
protocol only requires the helper to attempt and to report honestly:
on success the ring log shows the same `exec <App>` line the
`tools/sweet-app-check.py` gate already looks for, so a `launch`
success is independently verifiable from CI logs. If the daemon
context cannot open apps at all, that is a rung-2 finding, not a
protocol failure — record it and fall back to driving the tap from
the host (`sweet-input.py`), which already works.

### `install` — what the helper actually does

1. Receive the streamed bundle into a staging directory
   (`/var/mobile/Media/.sweet-stage/` — writable without touching
   app containers, same area the file-drop design already uses).
2. Copy it into `/Applications/<Name>.app`, fix ownership and
   permissions.
3. Trigger registration so SpringBoard shows it: rescan via `lsd` /
   `installd` if a trigger exists, otherwise a respring. Which
   trigger works is an open question for a booted guest.
4. Answer `ok` only after the app is visible; answer `error` with the
   failing step otherwise. A half-installed bundle must be removed,
   never left in `/Applications`.

Open by design: the `.app` the host sends must be signed in a way the
guest accepts — that is the same trust question as the helper itself
(see below). An unsigned or wrongly-signed bundle failing to launch
is an `install` error, not a bridge error; the two must not be
confused in the answer.

## Signing and trust — shared with `sweetgestalthelp`, not solved twice

The clipboard note already states this, and it applies unchanged to
the bridge helper: **how a helper binary is signed/trusted so
launchd will run it is an open question, shared with
`sweetgestalthelp`** (`docs/GESTALT-STANDIN.md`). Whatever answer W3
finds for the gestalt stand-in applies here too — do not solve
signing twice. If the helper cannot run, the whole design collapses
to QMP-only control (`sweetctl` minus `launch`/`install`) plus
keystroke typing plus build-time file injection.

One clarification against the clipboard note's wording: it says the
virtio-console channel is "one channel for gestalt, clipboard and
files". That is not quite right. The gestalt stand-in must answer
`com.apple.mobilegestalt.xpc` — a Mach XPC service, a different wire
from console frames, and it cannot be reached over virtio-console.
What is shared is the helper binary, its install, and its signing —
one daemon *process* may eventually host both endpoints (the XPC
service and the console channel), but the channels stay separate.
Do not merge the protocols.

## What rung 2 changes (checklist, in order)

1. `tools/qemu-sweet.py`: `--bridge` switch, chardev + virtio-serial
   + virtserialport, TCP loopback endpoint in `bridge.txt` next to `mon.txt`.
2. `tools/sweetctl.py`: `bridge_call` updated to length-prefixed
   frames; `launch` / `install` stop exiting 2 when the socket
   answers `ping`.
3. `tools/sweetbridge.c` (new): the helper — frame loop, command
   dispatch, `launch` / `install` / clipboard / file-put.
4. `tools/sweet-root-tweaks.py`: install the binary + launchd job at
   build time.
5. CI smoke: after boot, `sweetctl` sends `ping` over the bridge and
   the run fails if there is no answer — the bridge gets a gate the
   way `sweet-app-check.py` gave the tap chain one. Two stages:
   report-only first (the smoke attaches `--bridge`, pings while
   QEMU is alive, and records `bridge_ping` in `metrics.json`),
   then failing once the helper is installed and answering in a
   booted guest.

Status 2026-12-02: items 1–3 done. `tools/sweetbridge.c` (commit
`0dd126c7`) implements the frame loop, command dispatch, `launch`
(`LSApplicationWorkspace`, dlopen'd), clipboard (`UIPasteboard`,
dlopen'd), chunked `install` (stored/deflate unzip via zlib, +x on
the bundle executable) and `file-put` (photos to Media, the rest to
Media/Downloads), with per-chunk sha256 and a whole-file sha256 in
the final ack. Tested on a Linux host against the real `sweetctl.py`
wire functions (19 checks: ping, clip round-trip, 150 KiB file-put,
photo routing, install of a real `.app.zip`, bad-sha / out-of-order /
traversal / non-zip rejections, empty file — all pass; the test caught
a real bug, in-place NUL-termination of the header overwrote the
first payload byte, fixed by copying the header). Still unproven in
a booted guest: the Apple-only code (objc launch/clipboard) **now
compiles** — xnu.yml run `46815210548` (Dec 2, head `b65b2a9d`) ran the
"Build the guest bridge helper" step green, and the `sweetbridge`
binary (68,616 bytes, Mach-O 64-bit arm64e, sha256
`a9854571da172e43936c56f5ab7b4bbc1e6cc003e39b0b5c3477a166f91e1ccc`)
is published to the `kernel-latest` rolling release — and the
virtio-console `/dev` node is still unknown. Item 4 done: `tools/sweet-root-tweaks.py
--install-bridge` (commit `62abac7f`) installs the compiled helper
at `/usr/local/bin/sweetbridge` (0755, root) plus the LaunchDaemon
plist `/Library/LaunchDaemons/com.sweet.bridge.plist` and the matching
entry in the compiled launchd cache, keyed by the exact plist path
like the mgprobe jobs; RunAtLoad only, no KeepAlive (the helper
retries its device open internally); a missing binary or a cache with
no LaunchDaemons parent fails the run instead of shipping a
half-installed bridge; off by default, idempotent, tested on a fake
root (28 checks). Whether launchd picks up a `/Library` job from the
cache is still untested — the mgprobe repurpose pattern is the
fallback. Item 4 is now wired into the image build: rootfs.yml
fetches `sweetbridge` from `kernel-latest` next to `mgprobe` and the
"Apply SWEET root tweaks" step passes `--install-bridge` when the
binary was fetched. The fetch is guarded — the xnu.yml build step is
report-only, so a missing binary prints a note and the image ships
without the bridge instead of failing the build; a binary now exists
in `kernel-latest` (see above), so the next image can carry the
helper and the smoke ping gate can report `answered`. Item 5 done as the report-only stage: the rootfs.yml smoke
attaches `--bridge`, pings with `sweetctl ping` while QEMU is alive
(before `wait $QPID`), writes `qemu-out/bridge-ping.txt`
(`answered` / `no-answer` / `no-channel`, never failing the build),
and the Metric gate step records `bridge_ping` in `metrics.json`
(a string value, so the gate skips it). Tested locally (14 checks:
no channel, a fake framed bridge answering, a listener that never
answers — the 10 s ping timeout bounds the wait — plus the real
Metric-gate block and the gate itself). Promote it to a failing gate
when the helper is installed and answering in a booted guest.

TCP loopback only, decided Dec 2, 2026 (issue #6): `sweetctl.py`
parses `tcp:host:port` and nothing else — `--bridge` takes the
endpoint, or it is read from `OUTDIR/bridge.txt` — and `qemu-sweet.py
--bridge` attaches a `socket` chardev listening on TCP loopback on
Linux too, so there is no `os.name` branch and no `bridge.sock` left
anywhere. The
`sweetbridge.c` host-test build listens on the same TCP endpoint, and
`tools/test_sweetctl_bridge.py` binds its fake servers to TCP
loopback, so the whole suite runs on Windows instead of crashing on
`AF_UNIX` at line 83 the way it used to. No `AF_UNIX` reference
remains in `sweetctl.py` at all — the suite itself greps the source
and fails if one comes back. Still to prove: the suite green in CI
after this change, and the issue's own acceptance test on a Windows
box (`sweetctl.py --bridge tcp:127.0.0.1:PORT ping` → `pong` against
a fake server).

## Verify in a booted guest (first test)

1. Boot with the bridge device attached; the helper starts and
   answers a `ping` frame with its version.
2. `sweetctl launch com.apple.Preferences` reports `ok`; the ring log
   shows `exec Preferences` and the app-exec check passes.
3. `sweetctl install` a small test `.app` reports `ok`; the app
   appears on the home screen and launches.
4. Clipboard round trip from the clipboard note still holds over the
   same channel (`send-text` → long-press Paste; `get-text` after a
   guest Copy).
5. Kill the channel mid-transfer of a large file; re-send resumes or
   restarts cleanly instead of writing a corrupt partial file.
6. Kill and restart the helper; the next `ping` answers with no host
   restart (statelessness).

## Open questions (need a booted guest)

- Does the `virt` machine expose a virtio-console device the iOS
  serial stack enumerates, or does the guest need a kernel patch in
  the 0082 class?
- Which `/dev` node the helper opens for the console port, and what
  happens to the channel across a snapshot save/load.
- Whether a root daemon can write `UIPasteboard`, or the clipboard
  half needs a `mobile` helper.
- Which call actually opens an app from a daemon context, and which
  trigger registers a newly installed app with SpringBoard.
- What signature the guest accepts for the helper binary and for an
  installed `.app` (shared with `sweetgestalthelp`).

## Stop rule

If the guest helper cannot run (signing) after the W3 gestalt
stand-in has an answer, or no console device enumerates after one
kernel-patch attempt, stop: ship QMP-only control plus keystroke
typing plus build-time file injection as v1, state the limits in the
UI (R11), and revisit when the guest side is answerable. Do not build
a second channel (network, a fake USB device) to route around either
failure — the network does not exist yet and a second channel is a
second signing problem.
