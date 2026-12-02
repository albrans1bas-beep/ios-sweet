# W4/S1: 750×1334 default panel profile

Design note for PLAN-V2 W4 + S1. Exit: the guest boots, draws and takes
touch at 750×1334 by default; 1125×2436 stays available via `--panel` /
`sweetpanel=`.

## Current state (2026-12-02)

- Everything defaults to 1125×2436 today: `tools/sweet-settings.py`
  default `'panel': '1125x2436'` (allowed: 1125x2436, 750x1334,
  563x1218); `tools/qemu-sweet.py` framebuffer at `0x9c000000`,
  1125×2436; `tools/mkadt.py` `FB_W, FB_H = 1125, 2436`
  (`FB_SIZE = 0x1700000`). All three were verified against repo HEAD.
- Patch 0097 reads `sweetpanel=WxH`; `mkadt.py` / `qemu-sweet.py`
  gained `--panel`; a 750×1334 boot ran on 2026-12-01.
- It does **not** take effect yet: the guest still reports
  `SWEET FB: swap … 1125x2436`.
- `sweetpanel` does reach the guest: the kernel prints
  `SWEET VIRTIO: panel 750x1334 (touch mapping)`, and touch mapping is
  exact — `sweet-input.py --panel WxH` maps panel pixels onto the
  tablet range, verified `tap 749,1333` → guest `touch down at
  749,1333` (the old 1080×2400 basis used to land at 520,741).
- The display surface is still 1125×2436 even with
  `sweetfb_native=1`, so the remaining source is the guest-side
  surface (backboardd / SpringBoard), not the ADT or the DSC patch.
- Why it matters: 750×1334 is 2.7× fewer pixels per frame
  (`docs/DISPLAY-PATH.md`); RGB565 halves the bytes again (~2 MB per
  frame at 750×1334). The panel profile is an S1 free win on the
  critical path to the 10-minute boot / 12–18 fps targets.

## The forcing places (and which are cleared)

1. **ADT canvas** — `mkadt.py --panel=` sets `FB_W` / `FB_H` / stride.
   Cleared by the 2026-12-01 experiment: not the ADT.
2. **DSC UIScreen patch** — the DSC patch that sets the UIScreen size.
   Cleared by the same experiment: not the DSC patch.
3. **SweetFramebuffer logical default** — the kernel framebuffer's own
   size. `sweetfb_native=1` did not move the surface, so either the
   kernel FB itself ignores `sweetpanel`, or the FB is right and only
   the composited surface is wrong. Not yet separated — see experiment 1.
4. **Guest-side surface (remaining suspect)** — backboardd / SpringBoard
   allocate the display surface at a size they read from somewhere
   other than the ADT, the DSC patch and the kernel FB default.

## What "default" means (the switch, once the surface follows)

- One place to change: `sweet-settings.py` `DEFAULTS`
  `'panel': '750x1334'`. The launcher (`--settings` / `--panel`),
  `mkadt.py --panel=` and the `sweetpanel=750x1334` boot-arg all follow
  from that one value; nothing else hardcodes a size.
- 1125×2436 stays a supported profile — the settings validation
  already allows all three, nothing to remove.
- Framebuffer allocation must shrink with the panel: `FB_SIZE` in
  `mkadt.py` (`0x1700000` covers 1125×2436 BGRA, ~10.9 MB; 750×1334
  BGRA is ~4.0 MB). Size the allocation to the panel at build time
  rather than hardcoding the large buffer.
- Touch: `sweet-input.py --panel` already takes the panel from the
  same value. No change needed — just keep the four in agreement
  (settings → launcher → mkadt → `sweetpanel` → `sweet-input`).

## Next experiments (need a booted guest)

1. Boot with `sweetpanel=750x1334` + `sweetfb_native=1`, dump `ioreg`
   for the SweetFramebuffer dimensions versus the SpringBoard /
   backboardd surface: is the kernel FB 750×1334 while the composited
   surface stays 1125×2436, or does the kernel FB itself stay
   1125×2436? That answer splits suspect 3 from suspect 4.
2. If the kernel FB is 750×1334 and only the surface is wrong: look at
   how backboardd sizes its display — main display mode from the
   IORegistry (`IODisplayMode` / `AppleCLCD` timing) or a hardcoded
   D22AP mode in the DSC.
3. If the kernel FB itself stays 1125×2436: the SweetFramebuffer
   logical default ignores `sweetpanel` — read the 0097 patch path and
   the `sweetfb_native` branch.
4. Try `sweetpanel=563x1218` as a second data point: if the surface
   follows neither, the size is fixed somewhere else entirely; if it
   follows 563 but not 750, the profile table itself is suspect.

## Verify

1. Boot with the default (no `--panel`): the ring dump shows
   `SWEET FB: swap … 750x1334` and `ioreg` shows the framebuffer at
   750×1334.
2. Status bar / Settings UI drawn at 750×1334 (screenshot lit-pixel
   check via `tools/sweet-shot.py`).
3. Tap 749,1333 lands at 749,1333 (already verified at 750×1334;
   re-check after the default switch).
4. `--panel 1125x2436` still boots and draws at 1125×2436 — no
   regression for the old default.
5. Re-run the S1 metric baseline afterwards: `boot_to_home`,
   `tap_latency_ms` and `app_launch_s` must not regress; frame time
   should improve (`docs/DISPLAY-PATH.md` mitigations).

## What must not break

- **Touch mapping.** Panel, `sweetpanel` boot-arg, ADT canvas and
  `sweet-input --panel` must agree; a mismatch silently offsets every
  tap (the 1080×2400 bug landed taps at 520,741).
- **RGB565 / frame presentation** in `docs/DISPLAY-PATH.md` assume the
  panel size; keep the profile as the single source of truth.
- **563×1218 stays available** (smallest profile, cheapest frames).

## Open questions (need a booted guest)

- Which component allocates the 1125×2436 surface — backboardd display
  mode, SpringBoard, or the framebuffer driver itself?
- Does SpringBoard cache the first display mode, so the profile has to
  be set before SpringBoard starts, or does it re-read on mode change?
- Is the D22AP DSC UIScreen patch really out of the picture, or does it
  only apply at a different layer (UIScreen bounds vs CA display)?

## Stop rule

If two booted-guest experiments cannot move the surface off 1125×2436,
stop and ship 1125×2436 as the default with 750×1334 as an opt-in
`--panel` (the touch path already works at 750×1334), and revisit when
the fork-side RAM-framebuffer console (`docs/DISPLAY-PATH.md`) lands —
the console owns the surface then.
