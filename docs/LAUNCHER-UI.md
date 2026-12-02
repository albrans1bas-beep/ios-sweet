# Launcher UI — `ios-sweet-runner` window design

Status: design note (M3). Build-order steps 1–6 exist as a host-side
prototype: `tools/sweet-runner-ui.py` (Tkinter window shell +
transport bar — Play/Pause, Reset, Screenshot — over
`sweet-runner.py` / `sweet-reset.py` / `sweet-shot.py`, with a status
line and a read-only log pane), step 2's Settings panel exists in the
same prototype as a "Settings" button over `sweet-settings.py` (one
row per key, save via `set`, `qemu-args` preview, restart warning),
step 3's Snapshots panel exists as a "Snapshots" button over
`sweet-runner.py snapshot-*` (Save / Load / Delete / Rollback, newest
labelled "last known good"), step 4's one-click bundle export exists
as a "Log bundle" button over `tools/sweet-log-bundle.py`, and the
log pane itself now tails the QEMU log ("QEMU log" / "Serial log"
buttons over `<rundir>/qemu.log` / `<rundir>/serial.txt`, "Errors
only" keeps panic / error lines — `2e478c20`), and the W7 boot-time
report is in the window too ("Boot report" button over
`tools/sweet-boot-report.py`, run over the same two logs plus
`metrics.json` — timeline + counts in the pane, counts in the status
line), step
5's on-screen keyboard exists as a "Keyboard" button over
`tools/sweet-keys.py` (reusing `tools/sweet-osk.py`'s `OskModel` —
latching shift, double-tap caps lock, 123 / #+= pages — one
short-lived `sweet-keys.py KEY` call per key press on the runner's
`--mon`, never a second QMP client), and the W5 host keyboard
passthrough is in the prototype too as a "Host keys" toggle in the
transport bar: when it is on, a physical key pressed while the
window has focus is the same one-call-per-key `sweet-keys.py KEY`
forwarding (printables as themselves, Return / BackSpace / Tab /
Esc / arrows / Home / End / PgUp / PgDn / Delete / F1–F12 by name,
Ctrl+letter / Alt+letter as one combo call; bare modifiers and
unknown keys ignored silently); off by default, so typing into a
panel entry field stays local, and a space / Return pressed while
a button has focus stays with the button; step 6's Files panel exists
as a "Files" button over `sweetctl.py file-put` / `clip-set` /
`clip-get` (file picker + "Send to guest", clipboard entry + "Copy to
guest" / "Paste from guest", all gated on the `sweetbridge` helper
answering `ping` — while it does not answer the panel says so and the
buttons stay disabled). `tools/test_sweet_runner_ui.py`
covers the prototype (236 checks under xvfb, including a fake-QMP
end-to-end run of the keyboard against the real `sweet-keys.py` and a
fake framed bridge end-to-end run of the Files panel against the real
`sweetctl.py`).
The v1.0 Windows window is still WinUI 3; the prototype proves the
button-to-tool mapping, and the IPSW wizard (step 7) is now wired into
the prototype too (`tools/sweet-runner-ui.py` — "Wizard" button; the
last open prototype step is closed, the WinUI 3 window still the
v1.0 target). The Limits panel (PLAN-V2 R11) is also in the prototype
("Limits" button — read-only text of what the build cannot do yet,
from `RunnerModel.limits()`, the four R11 items of
`docs/LEGAL-NOTICE.md`). This note records the decisions so the runner window can be built in
one pass once the host pieces exist.

## Problem

Everything the user does today is a command line: `qemu-sweet.py` to boot,
`sweet-runner.py` / `sweetctl.py` to control the guest, `sweet-shot.py` for a
screenshot, `sweet-log-bundle.py` for logs, `sweet-reset.py` to go back to
clean. A v1.0 Windows product needs one window that does all of that, and
nothing the user cannot already do from the CLI — the window is a skin over
the tools, not a second implementation.

## Decision

One window, one guest, five areas. The window never talks QMP itself and
never re-implements a tool: every button shells out to (or imports) the
existing tool and shows its stdout/stderr in the log pane. If a tool is
missing or exits non-zero, the button shows the error, it does not guess.

- **Display**: the guest framebuffer, from QEMU's own display path
  (`--display sdl` on Windows; see `docs/DISPLAY-PATH.md`). Mouse down/move/up
  on the display sends touch through the same path `sweet-input.py` uses
  (QMP `sendkey` via the tablet device, panel-mapped). No separate viewer.
- **Transport bar**: Play/Pause, Reset, Screenshot, Settings.
  - Play/Pause = `sweet-runner.py pause` / `resume` (QMP `stop`/`cont`).
  - Reset = `sweet-reset.py --force` then re-boot from the clean image
    (overlay deleted, clean root untouched — the tool already enforces this).
  - Screenshot = `sweet-shot.py` (QMP stop/grab/resume, lit-pixel fraction
    reported; blank frame warns instead of saving a black PNG).
  - Settings opens the settings panel (below).
- **Settings panel**: the keys `tools/sweet-settings.py` already owns —
  RAM, vCPUs, panel, scale, tb-size, GPU, input, display, CPU. The panel
  edits the same JSON file (`sweet-settings.py set` validates before an
  atomic write), and shows the `qemu-args` line it will pass to
  `qemu-sweet.py` so the user sees exactly what the boot will do.
  Changing RAM/vCPUs/panel requires a restart; the panel says so and offers
  "Restart now" (shutdown + boot) instead of silently ignoring the change.
- **Snapshots panel**: `sweet-runner.py snapshot-list` / `snapshot-save` /
  `snapshot-load` / `snapshot-delete`, plus the `--resume` behaviour
  (newest snapshot loads by itself). Save/load pause the guest first — the
  tool already does that — so the panel never offers a save while paused
  twice. Rollback = load the snapshot taken before the last change; the
  panel keeps the newest snapshot labelled "last known good" automatically.
  Below the list, an offline-recovery section rolls the overlay disk back
  to the newest snapshot with `sweet-rollback.py` (`qemu-img snapshot -a`,
  the R9 path when the VM is wedged or stopped and QMP cannot help); the
  panel opens even when the snapshot list fails, so that button stays
  reachable with QEMU down, and the tool refuses while QEMU is still
  running. The next boot takes `--loadvm <name>` (or `--resume`).
- **Log pane**: tail of the QEMU log + ring dump (`sweet-runner.py logs`),
  with "Export log bundle" running `tools/sweet-log-bundle.py` (ring dump,
  QEMU log, screenshots, metrics.json, MANIFEST.txt — disk images excluded).
  The pane is read-only; it never edits a log. "Boot report" runs
  `tools/sweet-boot-report.py` over `<rundir>/serial.txt` and
  `<rundir>/qemu.log` (whichever exist) plus `metrics.json` when it is
  there: the boot timeline (kernel start, panel, launchd, SpringBoard,
  first frame, first input, app exec) with the counts in the pane and in
  the status line — the W7 boot-time report in the UI, so a wedged boot
  is diagnosable without leaving the window.
- **Files (drag-and-drop)**: dropping a host file onto the window copies it
  into the guest at `/var/mobile/Media` via the bridge channel
  (`docs/CLIPBOARD-DRAGDROP.md`); until the `sweetbridge` helper ships
  (W8 rung 2) the drop target shows "guest helper not installed yet" and
  does nothing. Clipboard (text both ways) shares the same channel and the
  same gate.

## IPSW wizard entry point

The window's first-run screen is the IPSW → image wizard (M3 item, step
7): pick the user's own IPSW on their machine, build the kernel + root
image with the CI-proven scripts, then land on the main window. The
wizard's design is recorded in `docs/IPSW-WIZARD.md` — download the
CI-built image first, build under WSL2 second, with the WSL2
prerequisites (`hfsplus`, FUSE, loop mounts) verified on the user's
machine before path A is promised. The wizard runs on the user's
machine only — no Apple bits ever leave it and none are redistributed
(`docs/LICENSING.md`). This note only reserves its entry point (a
"Build from IPSW" button on the first-run screen) so the window does
not have to be rearranged when it lands.

## Limits panel (PLAN-V2 R11)

The window states what is not supported yet instead of letting the
user discover it (PLAN-V2 R11, an M3 gate). The prototype's "Limits"
button opens a read-only panel with the four items from
`docs/LEGAL-NOTICE.md` ("What is not supported yet"): no GPU
acceleration on x86, no pinch gesture, no measured scroll/resume
baseline, no ARM-track numbers — plus the pointer to
`docs/PERFORMANCE-EXPECTATIONS.md`. The list lives in
`RunnerModel.limits()` as a static list on purpose: a limit leaves it
only when the track that removes it lands and the doc is updated
first, so the window can never promise what the docs do not. The
panel makes no tool call. The full legal notice (About box text) is
in `docs/LEGAL-NOTICE.md`; the WinUI 3 window carries the same list.

## What is deliberately not in v1.0

- No guest software keyboard tapping (see `docs/ONSCREEN-KEYBOARD.md` — the
  host-side panel is the keyboard; the runner window hosts it, it does not
  replace it).
- No multi-window / multi-guest mode. One guest, one window.
- No auto-update, no crash reporter, no telemetry. The log bundle is the
  support channel.
- No touch gestures beyond what `sweet-input.py` already does (tap, swipe,
  long-press, edge-back). Pinch waits on multi-touch in the guest driver.

## Stack

Windows host, so the window is WinUI 3 (native, ships in the Windows App
SDK) rather than a web view or Electron: it has to own a QEMU SDL window
(or embed it) and stay light next to a TCG guest that already eats the CPU.
The window spawns `qemu-sweet.py` as a child process and owns its lifetime
(kill on window close; `--snap-every` autosnapshots keep running while the
window is open). All settings live in the one JSON file
`sweet-settings.py` reads — the window never keeps a second copy.

## Build order

1. Window shell + display embed + transport bar (Play/Pause/Reset/
   Screenshot) over the existing tools. No settings, no snapshots yet.
2. Settings panel (thin UI over `sweet-settings.py`) — done in the prototype (`tools/sweet-runner-ui.py`, `de025f2b`).
3. Snapshots panel + rollback label — done in the prototype
   (`tools/sweet-runner-ui.py`, `75768240`); offline overlay rollback
   wired in too (`tools/sweet-runner-ui.py`, `480a580e`, test
   `tools/test_sweet_runner_ui.py`, `657473f9`, 176/176 checks) — the panel opens
   even when QEMU is down, so the R9 button stays reachable exactly
   when it is needed.
4. Log pane + one-click bundle export — bundle export done in the
   prototype (`tools/sweet-runner-ui.py`, `f9e74622`); the pane itself
   now tails the QEMU log too (`tools/sweet-runner-ui.py`, `2e478c20`,
   test `tools/test_sweet_runner_ui.py`, `6d7a3466`, 188/188 checks):
   "QEMU log" prints the last 50 lines of `<rundir>/qemu.log` (the
   `-D` log `qemu-sweet.py` writes), "Serial log" the last 50 of
   `<rundir>/serial.txt` (the guest's own output, where panics
   appear), and "Errors only" keeps only panic / error / fail /
   corrupt / unhandled lines. A missing log is reported ("no QEMU log
   yet — start the guest first"), never a crash; the tail reads at
   most the last 128 KiB, so a multi-megabyte `-d int` log cannot
   stall the window. On-demand only — the window still does no
   background polling, so the tail refreshes when the button is
   pressed, like Status.
5. On-screen keyboard folded in (shares the runner's QMP session, per
   `docs/ONSCREEN-KEYBOARD.md`) — done in the prototype
   (`tools/sweet-runner-ui.py`, `14660f09`): one short-lived
   `sweet-keys.py KEY` call per key press on the runner's `--mon`,
   reusing `sweet-osk.py`'s `OskModel`; no persistent `--stdin` pipe,
   so no second QMP client. Hide taps outside the field via
   `sweet-input.py` (default 562,300 on 1125x2436).
6. Drag-and-drop + clipboard, gated on the `sweetbridge` helper —
   done in the prototype (`tools/sweet-runner-ui.py`, `4d750366`):
   "Files" button opens a panel with a file picker + "Send to guest"
   over `sweetctl.py file-put`, and a clipboard entry + "Copy to
   guest" / "Paste from guest" over `sweetctl.py clip-set` /
   `clip-get`, all on the runner's own `--mon` / `--outdir` (no
   second QMP client) and all ping-gated — while the helper does not
   answer, the panel says "guest helper not installed yet" and the
   buttons stay disabled. A send reports the guest destination
   `sweetctl` prints; a paste loses leading/trailing whitespace
   (`clip-get` prints the text — the exact-bytes form stays
   `sweetctl clip-get --out FILE`). Guest side still unproven in a
   booted guest: whether a root daemon can write `UIPasteboard` /
   `/var/mobile/Media` (see `docs/CLIPBOARD-DRAGDROP.md`).
7. IPSW wizard as the first-run screen — done in the Tkinter
prototype (`tools/sweet-runner-ui.py`, "Wizard" button): budget +
QEMU / WSL2 / CI-image checks, path B download, six path-A steps
with resume, and the handoff boot command. The dmg extract is wired
to `tools/sweet-dmgs.py` and the DSC patch to
`tools/sweet-dsc-patch.py`, so every path-A step has a tool now.

Each step ships with the CLI still working underneath it — the window must
never become the only way to do something.

## Open questions

- SDL embed vs separate QEMU window: embedding is nicer, a separate window
  is far less work and QEMU's SDL window already takes mouse input. Decide
  at step 1 with a one-day spike; if embedding fights back, ship separate.
- Signing: the runner ships as a signed installer only with Mohamed's key,
  on his machine (W11 decision). CI never signs.

## Stop rule

If the window starts re-implementing a tool (its own QMP client, its own
settings store, its own snapshot code), stop and move that logic into the
tool first. One implementation, two front ends.
