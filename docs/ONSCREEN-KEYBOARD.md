# W5: on-screen keyboard

Design note for PLAN-V2 W5 and requirement R6 (input works). Exit: the
user can type into any guest text field from a keyboard drawn on the
host, with no physical host keyboard attached — letters, shift/caps,
backspace, return, symbols, arrows, and a way to dismiss the guest
keyboard.

## Current state (2026-12-02)

- Host keyboard passthrough exists: `tools/sweet-keys.py --type` types
  text and `--stdin` presses one named key per line, both over QMP
  `send-key` on the virtio-input keyboard (commit `1983150c`). It holds
  shift for capitals and shifted symbols, and reads the monitor endpoint
  from `OUTDIR/mon.txt` when `--mon` is not given.
- Taps and gestures exist (`tools/sweet-input.py`, long-press + edge-back,
  commit `bec87c72`), so a text field can be focused from the host.
- **Guest keyboard delivery fixed (2026-12-05, issue #114).** The host
  half worked, but the guest half did not: the virtio-input driver in
  patch 0082/0092 forwarded only Home, power and volume to
  `sweet_hid_key`, so `sweet-keys.py --type` reached QEMU and was dropped
  in `vin_event`. Patch 0100 adds `SweetHIDKeyboard` (a keyboard-primary
  IOHIDEventService, product 3) and maps the Linux key codes QEMU's
  virtio keyboard delivers to USB HID page-0x07 usages, with press and
  release. Home (Linux 102) stays the iOS Home button. Still unproven in
  a booted guest: the next Safari smoke types `example.com` and presses
  Return; `SWEET HID: keyboard 0x.. down/up` in the ring is the proof.
- There is **no on-screen keyboard anywhere**: no keys drawn in the
  viewer/runner, and no way to type if the host has no physical keyboard
  (a tablet-style Windows host, or the user just preferring to click).
- The guest draws its own software keyboard whenever a text field is
  focused, but driving that keyboard by tapping its keys is fragile:
  key positions vary with app, language and autocorrect state, and a
  mis-tap types the wrong character with no feedback loop.
- iOS treats the QEMU keyboard as an external/hardware keyboard, and
  hardware key events reach the focused field even while the guest
  software keyboard is visible. That is the whole design: the host
  on-screen keyboard sends hardware key events, and iOS does the rest.
- Standalone panel shipped (2026-12-02): `tools/sweet-osk.py`
  pipes key names into `sweet-keys.py --stdin` (QWERTY, latching shift
  / double-tap caps lock, 123 + #+= pages, arrows, hold-to-repeat on
  backspace/arrows, Hide taps outside the field). `sweet-keys.py --stdin`
  now holds shift in one send-key call for capitals and shifted symbols
  (commits `b1d484a5`, `0009b38a`). Folded into the runner prototype
  (2026-12-02): `tools/sweet-runner-ui.py` gained a "Keyboard" button
  (M3, LAUNCHER-UI.md build-order step 5, commits `14660f09`,
  `25b6f1f4`) — the panel reuses this file's `OskModel`, and each key
  press is one short-lived `sweet-keys.py KEY` call on the runner's
  `--mon`, so the panel shares the runner's QMP session instead of
  holding a second client open. Build-order step 2 — verify in a
  booted guest — is still open.

## The design

The on-screen keyboard is a set of buttons that emit key names on the
exact protocol `sweet-keys.py --stdin` already speaks: one friendly key
name per line (`a`, `ret`, `backspace`, `shift`, `space`, `f1` …). No new
wire protocol, no new QMP call. The first implementation is a host-side
panel that pipes those lines into `sweet-keys.py --stdin`; the finished
version is a panel inside the runner window (M3 Launcher UI) that shares
the runner's QMP session instead of opening a second monitor client —
QMP takes one client at a time, so a standalone keyboard process would
fight the runner/viewer for the monitor.

### Layout

- Row 1–3: QWERTY letters, as the guest's US English keyboard shows
  them. One key per letter; the panel sends the letter's qcode.
- Shift: a latching key. Tap once for one capital / shifted symbol,
  double-tap for caps lock, exactly like the guest keyboard's own shift.
  Implemented as `shift` held for the next key only, through the same
  shift-holding code `sweet-keys.py --type` already uses.
- Backspace, Return, Space: dedicated keys, always visible.
- `123` toggle: swaps the letter rows for digits and common symbols
  (`1`–`0`, `-`, `/`, `:`, `;`, `(`, `)`, `$`, `&`, `"`, `.`, `,`, `?`,
  `!`, `'`), with a `#+=` second page for the rest. The toggle is a
  panel-side state change only — the guest never sees it; the panel just
  sends different qcodes.
- Arrows: left/right (and up/down) for moving the caret. These already
  exist as qcodes in `sweet-keys.py`'s KEYMAP.
- Hide keyboard: a dedicated key. There is no reliable qcode for
  dismissing the iOS keyboard, so this sends a tap outside the text
  field via `sweet-input.py` — the same gesture a user makes. Verify in
  a booted guest; if the tap lands on something tappable, the fallback
  is the field's own Return key where the app accepts it.

### Behaviour details

- Hold-to-repeat: holding Backspace or an arrow repeats the key. QMP
  `send-key` has a `hold-time` parameter; the panel repeats by
  re-sending, and the repeat rate is a panel setting (default ~10/s,
  matching the guest keyboard's repeat). Verify the rate feels right in
  a booted guest — too fast and backspace eats a sentence.
- No autocorrect interference: hardware key events go through the
  field's input the same way a Bluetooth keyboard's do, so autocorrect
  and predictions behave as they would for a real external keyboard.
  The panel does not try to replicate autocorrect itself.
- Focus: the panel is inert until a field is focused. The runner
  should show it only when the guest keyboard is up, or when the user
  opens it manually; it must never steal focus from the guest field in
  a way that hides the guest keyboard mid-typing.

## What this is not

- It is not a tap-driver for the guest's own software keyboard. That
  route was considered and rejected: per-app key positions, autocorrect
  bars and language layouts make it fragile, and it adds nothing once
  hardware key events work.
- It is not a clipboard (see `docs/CLIPBOARD-DRAGDROP.md`). Long text
  still goes through `--type` or the pasteboard helper; the on-screen
  keyboard is for short interactive typing.
- It is not a new input device in QEMU. No guest driver, no kernel
  patch, no new virtio device — the virtio-input keyboard already
  carries the events.

## Assumptions and limits

- The guest keyboard language is US English. QEMU qcodes are a US
  layout, so a guest set to another language will type the wrong
  characters for symbol keys. Document this in the runner; per-layout
  mapping is later work, after the panel ships.
- The runner owns the QMP monitor. Until the panel lives inside the
  runner, the standalone panel must be the only QMP client while it
  runs — same constraint as `sweet-keys.py` today.
- The guest software keyboard may still pop up and cover the lower half
  of the screen while typing. That is normal iOS behaviour with an
  external keyboard attached; the runner's viewer already handles the
  panel size, and hiding the guest keyboard is the Hide key above.

## Build order

1. Standalone panel (host-side, pipes into `sweet-keys.py --stdin`):
   the layout, the shift/symbols state machine, hold-to-repeat.
2. Verify in a booted guest: type into Notes and into Settings search
   using only the panel; check shift, symbols, arrows, Hide.
3. Fold the panel into the runner window (M3 Launcher UI) so it shares
   the runner's QMP session; the standalone pipe becomes the fallback.

## Open questions

- Does `send-key` `hold-time` repeat cleanly, or is re-sending the
  reliable repeat mechanism? (Booted-guest test.)
- Does the guest keyboard stay up or dismiss itself while hardware keys
  arrive? iOS normally keeps it up for a hardware keyboard; confirm.
- Repeat rate and long-press timing that feel right for Backspace.
- Non-US layouts: map at the panel or require the guest to be US?
