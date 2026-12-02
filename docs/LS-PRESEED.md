# LaunchServices pre-seed — design note (M0 / W3.2, PLAN-V2)

Status: approach B implemented 2026-12-02 (`tools/sweet-root-tweaks.py
--ls-preseed`, off by default); still unmeasured in a booted guest, so
nothing changes in a shipped image until the measurement in §"Measurement
plan" is done. Approach A (warm image) and C (do not do) unchanged.
Goal: first boot should not pay LaunchServices seeding at TCG speed.

## What "pre-seed" means

On first boot, `lsd` (LaunchServices daemon) scans every app bundle and
creates one data container per bundle through a synchronous
`containermanagerd` XPC. Under TCG that runs at roughly one bundle per
7 seconds (`tools/mkiosroot.sh`, "First-boot LaunchServices seeding").
SpringBoard waits on `lsd`, so that scan sits directly on the path to
the home screen and to the first tap. "Pre-seed" = do that work at build
time (or once, in CI) so a shipped / resumed image already has it.

## What the build already does (do not redo)

`tools/mkiosroot.sh` already attacks the same bottleneck three ways:

1. **Prunes the bundle set** to the four SpringBoard needs for first
   boot — `Preferences.app`, `Setup.app`, `MobileSafari.app`,
   `PosterBoard.app` — and moves the rest to `Applications.disabled/`.
   Fewer bundles = shorter seed scan.
2. **Starts `lsd` and `containermanagerd` at boot** (`RunAtLoad = True`
   in their LaunchDaemon plists *and* in the compiled launchd cache
   `System/Library/xpc/launchd.plist`, with the two jobs moved to the
   front of the cache dict). This fixes the deadlock where `lsd`'s
   startup journal recovery deadlocked against a queued blocking
   database fetch, and the race where SpringBoard's first container
   lookup arrived while `containermanagerd` was still initialising.
3. `tools/sweet-root-tweaks.py` `containers()` pre-creates the container
   directory skeleton (`private/var/containers/{Bundle,Data/System,
   Shared/SystemGroup,Temp}`) and `activation()` writes the
   mobileactivationd data ark (`Activated`, `DataMigrationCompleted`).

So the remaining first-boot cost is the *per-bundle* container creation
and the `lsd` database build itself — not daemon startup.

## Approaches, in order of preference

### A. Warm image (recommended first step)

Run the image once in CI (`rootfs.yml` smoke, `secs=3600`), let `lsd`
finish seeding, then ship that booted image as the "warm" image —
or, cheaper, `savevm` a snapshot after first boot and resume from it
(`qemu-sweet.py --resume` already picks the newest snapshot).
No new guest code, no database surgery. This is PLAN-V2's own
fallback ("warm image: seed once at build time").

Risks: a warmed image carries first-boot state (saved application
state, caches). `sweet-root-tweaks.py` `saved_state()` already drops
SpringBoard's saved state for exactly this reason; the warm-image job
must run the same cleanup before snapshotting, and must verify with
`fsck` that the SIGKILLed volume is clean (rootfs.yml already does
`fsck.hfsplus` before handing the image on).

### B. Pre-create the kept apps' data containers at build time

Extend `sweet-root-tweaks.py` with a `ls_preseed()` step: for each of
the four kept apps, create its `Data/<bundle-id>` container under
`private/var/containers/Data/` with a
`.com.apple.mobile_container_manager.metadata.plist` carrying
`MCMMetadataIdentifier = <bundle-id>` (the same metadata
`find_container()` already reads). This is the same pattern as the
existing `activation()` data ark — plain plists, no database format.

This only helps if `containermanagerd` accepts pre-created containers
instead of re-creating them. **Unknown — must be measured in a booted
guest** before shipping: compare `boot_to_home` and `tap_latency_ms`
with and without, via `tools/sweet-metrics.py` + the metric gate.
If the daemon ignores or rebuilds them, drop this approach.

Implemented 2026-12-02 in `tools/sweet-root-tweaks.py` as `ls_preseed()`,
opt-in behind `--ls-preseed` and off by default, so a shipped image is
unchanged until the measurement above is done. It reads each kept app's
`CFBundleIdentifier` from its `Info.plist` (known ids as fallback), skips
an app that is not in the image, and leaves alone a container the guest
already created (`find_container()` finds it), so it is idempotent.
Tested on a fake root: off by default, four containers with the right
metadata, re-run a no-op, missing app warned/skipped, guest container
kept, missing `Info.plist` falls back to the known id.

### C. Pre-build the LaunchServices database itself — do not do this

Hand-writing the `lsd` database (csstore / caches under
`private/var/mobile/Library/Caches/`) from the host would need the
exact on-disk format, the icon cache, and the container UUIDs to agree
with each other and with `containermanagerd`. A mismatch is the
PLAN-V2 risk #2 failure mode ("DB parse errors") and would break
every app launch instead of speeding it up. Only revisit if A and B
both fail *and* a booted guest can dump a known-good database to copy.

## Measurement plan

- Baseline first: current image, `boot_to_home`, `tap_latency_ms`,
  `app_launch_s` from `docs/PERFORMANCE.md` (2280 s / 9700 ms / 18.9 s
  worst observed) and `docs/metrics-baseline.json`.
- After A (or B): same metrics from a CI smoke run; the metric gate
  (`tools/sweet-metric-gate.py`) fails the build on >20% regression,
  so a pre-seed that makes things worse is caught, not shipped.
- M0 gate (PLAN-V2 §8): tap → `exec Preferences`; boot-to-UI ≤ 12 min.

## Open questions (answer in a booted guest, not by guessing)

1. Where exactly does iOS 16.7.2 keep the `lsd` database on this
   userland, and does it survive a snapshot/resume cycle?
2. Does `containermanagerd` accept pre-created data containers (B),
   or re-create them?
3. How long does the `lsd` seed scan actually take on the 4-app set
   today — is it minutes (worth pre-seeding) or seconds (not the
   bottleneck anymore, look at the 19-min stall instead)?
