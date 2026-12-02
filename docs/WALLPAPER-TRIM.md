# S1: animation / wallpaper trimming defaults in the image

Design note for PLAN-V2 S1. Exit: the image boots with Reduce Motion +
Reduce Transparency on and a solid-colour static wallpaper, so the CPU
rasteriser pays for neither app-open zoom, wallpaper parallax/motion,
blur, nor a live-rendered poster — and `tap_latency_ms` /
`app_launch_s` do not regress versus the S1 baseline in
`docs/PERFORMANCE.md`.

## Current state (2026-12-02)

- The animation half is done in code: `tools/sweet-root-tweaks.py`
  `reduce_motion()` merges `ReduceMotionEnabled` into
  `com.apple.Accessibility` and `reduceMotion` + `reduceTransparency`
  into `com.apple.universalaccess`, and runs unconditionally on every
  image build. Reversible in the guest at Settings > Accessibility.
  It is **unmeasured** in a booted guest — measure `tap_latency_ms` /
  `app_launch_s` before and after with `tools/sweet-metrics.py` +
  `tools/sweet-metric-gate.py`.
- The wallpaper half is open. The stock iOS 16 wallpaper is not a
  static image: it is a PosterBoard "LayeredAnimation" poster,
  rendered in real time from a CoreAnimation `.ca` bundle
  (`main.caml` transformations over image assets), with the clock and
  widgets composited on top. The CPU rasteriser therefore pays per
  frame for the lock screen and the home screen background, on top of
  the parallax/motion that Reduce Motion already disables.
- A solid-colour static wallpaper would remove that cost entirely:
  one flat fill, no per-frame poster render, nothing to decode or
  scale. Whether the saving is material is unmeasured — it may be
  small next to TCG itself — which is why the verify step measures
  before deciding (see "Stop rule").

## The idea

Keep Reduce Motion / Reduce Transparency as they are, and replace the
default poster with a solid-colour static one. Do not model a
wallpaper picker and do not touch the user's own wallpapers: the image
ships with one boring default, and the user can pick any wallpaper in
Settings > Wallpaper afterwards.

## Approach 1 (first): replace the Collections poster assets

On iOS 16 PosterBoard owns the lock screen. Its posters live in the
PosterBoard data container, under

```text
/var/mobile/Containers/Data/Application/[PosterBoardID]/Library/
  Application Support/PRBPosterExtensionDataStore/[ID]/Extensions/
  com.apple.WallpaperKit.CollectionsPoster/<UUID>/versions/<n>/contents/
```

where each poster is a `.ca` bundle plus `wallpaper.plist`
(subsystem, asset list, light/dark assignment). LayeredAnimation
accepts any generic static image format as long as `main.caml`
refers to it, so the replacement is: a 1x1 solid-colour image (black
is the cheapest — no subpixel work at all, and it matches the
emulator's dark-room use) dropped into the `contents` assets folder
of the default Collections poster, with `main.caml` / `wallpaper.plist`
left otherwise alone.

- The catch is timing: the `[PosterBoardID]` container and the
  `PRBPosterExtensionDataStore` tree are created by PosterBoard on
  first run, so they may not exist at image-build time. The options
  are (a) pre-seed the whole tree at build time the way
  `docs/LS-PRESEED.md` approach B pre-creates app Data containers
  (the container path is deterministic once the bundle id is known,
  but the `[ID]` folder and the poster UUIDs are PosterBoard's own),
  or (b) do the replacement on first boot, before SpringBoard draws
  the lock screen — which needs a first-boot hook we do not have.
  Only a booted guest (or an unpacked PosterBoard container from a
  booted image) shows which of these is real.
- The other catch is selection: replacing the poster's assets only
  helps if that poster is the one SpringBoard actually shows. The
  default poster is the one in the quick-switch gallery
  (`configurations`, not `descriptors`); edit the wrong copy and
  nothing changes. Verify by screenshot (see "Verify").

## Approach 2 (fallback): legacy cpbitmap files

Before iOS 16 the wallpaper was two files in the mobile home
directory:

```text
/var/mobile/Library/SpringBoard/LockBackground.cpbitmap
/var/mobile/Library/SpringBoard/HomeBackground.cpbitmap
```

plus `LockBackgroundThumbnail.jpg` / `HomeBackgroundThumbnail.jpg`
for Settings > Wallpaper. A solid-colour cpbitmap there would have
been the whole fix — but on iOS 16 PosterBoard owns the lock screen,
so SpringBoard probably never reads these files, and cpbitmap is a
proprietary format with no writer in the tree (converters exist only
as web tools). Try this only if a booted guest shows SpringBoard
still reading the legacy paths, and only with a cpbitmap produced by
a known-good converter, never a hand-rolled writer.

## Approach 3 (not now): a built-in "Color" poster

iOS 16 ships a solid-colour poster type in the Add New Wallpaper
menu. Selecting it as the default would be the clean fix — no asset
 surgery, just a PosterBoard configuration choice — but the
configuration format (which plist, which keys select the active
poster and its colour) is unresearched. Only if approach 1 provably
cannot pre-seed the poster tree, and only after reading a booted
guest's PosterBoard configuration to learn the format. Do not start
this without that read.

## What "fixed" must not break

- **PosterBoard must still launch.** It is one of the four kept apps
  in the image (`docs/LS-PRESEED.md`). A malformed `.ca` bundle or
  `wallpaper.plist` must not crash-loop it or SpringBoard — a broken
  lock screen is worse than a slow one. If the poster replacement
  ever breaks the lock screen, delete the replacement and ship the
  stock poster.
- **Clock and widgets keep working.** The replacement touches image
  assets only; it must not edit the numbered-folder plists that hold
  the lock-screen clock and widget configuration.
- **Reversible.** The user picks any wallpaper in Settings >
  Wallpaper and the trim is gone. Nothing here writes a preference
  that survives a wallpaper change.
- **Do not fake a live wallpaper.** No animated poster, no
  depth-effect poster, no weather poster — every one of those is
  per-frame work on the CPU rasteriser, the thing this note removes.

## Verify in a booted guest (first test)

1. Boot with the stock image, take `fb` snapshots of the lock screen
   and home screen; record `tap_latency_ms` / `app_launch_s` from
   `tools/sweet-metrics.py`. This is the before.
2. Boot with the trimmed image. The lock screen and home screen show
   a flat black background; the clock, widgets and icons are
   unchanged. If the stock poster still shows, the wrong poster copy
   was edited (approach 1 catch) — stop and re-read the
   `PRBPosterExtensionDataStore` tree from the booted image.
3. `PosterBoard` does not restart in a loop (no repeated launchd
   respawn lines for it in the ring dump over 5 minutes).
4. Re-run the S1 metric baseline: `boot_to_home`,
   `tap_latency_ms` and `app_launch_s` must not regress — the trim
   removes rasteriser work, it must not add any. If the numbers do
   not move, the saving was too small to matter; see "Stop rule".
5. Settings > Wallpaper still opens and lets the user pick a
   different wallpaper (reversibility).

## Open questions (need a booted guest)

- Does the `PRBPosterExtensionDataStore` tree exist in a fresh
  image, or only after PosterBoard's first run? This decides whether
  approach 1 is a build-time step or needs a first-boot hook.
- Which poster UUID is the default one SpringBoard shows, and is it
  under `configurations` (quick-switch gallery) or `descriptors`
  (Add New Wallpaper presets)? Editing the wrong copy is the most
  likely silent failure.
- Does SpringBoard on iOS 16 still fall back to the legacy
  cpbitmap paths if PosterBoard has no poster? Only a booted guest
  with PosterBoard disabled proves it.
- How big is the saving, really? The before/after metrics in step 4
  are the only honest answer; if it is within noise, the wallpaper
  half is not worth the complexity.

## Stop rule

If approach 1 does not produce a flat black lock/home screen after
two booted-guest attempts (wrong poster copy, then pre-seeded tree
rejected by PosterBoard), stop and keep Reduce Motion +
Reduce Transparency only: the animation half is the measured win,
the wallpaper half is a nice-to-have. Revisit only if a metric
regression ever traces back to poster rendering.

## Sources

- PosterBoard system, poster layout (`PRBPosterExtensionDataStore`,
  `Extensions/com.apple.WallpaperKit.CollectionsPoster`, `.ca`
  bundles, `main.caml`, `wallpaper.plist`, `configurations` vs
  `descriptors`): Dulark / Dootskyre / MWRevamped, "Details on the
  iOS PosterBoard System", https://gist.github.com/MWRevamped/9161837f2bda90d13c7d24e285226691
- Legacy wallpaper paths (`Library/SpringBoard/LockBackground.cpbitmap`,
  `HomeBackground.cpbitmap`, thumbnails): iPhone system-folder
  references; cpbitmap is a proprietary Apple format with no
  in-tree writer.
- iOS 16 default wallpaper rendered in real time, not a static
  image: 9to5Mac, "iOS 16 wallpaper: download full resolution",
  https://9to5mac.com/2022/06/06/download-ios-16-wallpaper-in-full-resolution/
