# sweetgestalthelp — design note (M0 / W3.3, PLAN-V2)

Status: design only, 2026-12-02. Nothing here changes the image yet.
Goal: kill the ~19-minute stall in SpringBoard's `libMobileGestalt` init
so tap → Settings opens in ≤ 60 s and boot-to-UI is ≤ 10 min on x86.

## The stall, as the repo already understands it

SpringBoard's `-[ISDefaults init]` blocks ~19 minutes in
`libMobileGestalt` waiting on a helper round trip
(`com.apple.mobilegestalt.xpc`). `tools/mkiosroot.sh` documents the
chain: the gestalt SystemGroup container never existed at runtime, so
every MobileGestalt cache write blocked, and the whole
SpringBoard → `lsd` → `MGCopyAnswer` chain sat in the wait.

## What the build already does (do not redo)

1. **CacheExtra pre-seed** (`tools/mkiosroot.sh`, "Pre-seed the
   client-side gestalt cache"): writes
   `/private/var/preferences/com.apple.MobileGestalt.plist` with
   `CacheExtra` (24 keys) + `CacheVersion: 1`. `MGCopyAnswer` consults
   CacheExtra *before* asking the helper, so a minimal known-good
   plist is a safe shape — if MobileGestalt rejects it, behaviour is
   unchanged. Keys are the d22ap (iPhone X) facts: `ProductType`
   `iPhone10,3`, `HardwareModel` `D22AP`, `MainScreenScale` 3,
   `MainScreenWidth/Height` 1125×2436, `CPUArchitecture` `arm64e`,
   `ChipID` 24576 (0x6000 = A11), `BoardId` 6, serials/IDs under the
   `SWEET…` / `000…0001` placeholders.
2. **Gestalt SystemGroup container pre-created** with the same metadata
   schema Apple ships (`MCMMetadataIdentifier`
   `systemgroup.com.apple.mobilegestaltcache`, UUID, `Library/Caches`
   owned by mobile/501).
3. **mgprobe** (`tools/mgprobe.c`, 13.4 KB): a standalone Mach-O built
   with the iphoneos SDK, launched by repurposing exactly one launchd
   job (`com.apple.mobilestoredemod`, matched by exact cache key —
   never by substring). It records the gestalt container, the on-disk
   cache plist, and which processes are alive while SpringBoard sits
   in the 19-minute block. Output goes to mobile's Caches and CI
   copies it out after the smoke run.

So the *client-side* answers already exist. What does not exist is
the *server side*: the helper the clients are waiting on.

## What sweetgestalthelp must be

A signed arm64 daemon that registers the Mach service
`com.apple.mobilegestalt.xpc` and answers `MGCopyAnswer` queries from
a static d22ap table — i.e. the same 24 keys already in CacheExtra,
kept as the single source of truth (one table, two consumers: the
CacheExtra plist at build time, the daemon at run time).

- **Build:** iphoneos SDK, arm64e, like `mgprobe`. Signed — PLAN-V2
  says "signed arm64 daemon"; what signature the guest accepts on
  this permissive image (ad-hoc vs. a real entitlement) is an open
  question, answerable only by trying it in a booted guest.
- **Install:** `/usr/local/bin/sweetgestalthelp`, started by a
  launchd job using the same repurposed-job pattern as mgprobe
  (exact cache key, `RunAtLoad`), or a new LaunchDaemon plist +
  compiled-cache entry like `lsd`/`containermanagerd`.
- **Answers:** start with the CacheExtra keys only. Any query for a
  key outside the table must return "unknown" promptly, never block.

## The hard part (PLAN-V2 risk #1)

The stand-in has to speak the real helper's XPC wire format: message
dictionary keys, reply shape, and which queries are synchronous. That
format is not in this repo — `mgprobe` links `xpc.h`/`dispatch` but
only *observes* (container, cache, process list); it does not see the
messages. Learning the format is the first implementation step, and
it needs a booted guest (trace what clients send while the stall is
happening). **Stop rule from PLAN-V2: 3 failed attempts, then fall
back.**

## Fallback (do this if the wire format resists)

DSC-patch the client stub: make `libMobileGestalt` in the dyld shared
cache return plausible values from the same static table without
ever calling out to the helper. Same table, no daemon, no wire
format to learn. Weaker (anything that talks to the real helper
directly still blocks), but it removes the stall on the SpringBoard
path, which is the M0 gate.

## Measurement plan

- Baseline: the 19-min stall, `boot_to_home` 2280 s worst observed,
  `tap_latency_ms` 9700 ms (`docs/metrics-baseline.json`).
- After: same metrics from a CI smoke run; the metric gate fails the
  build on >20% regression, so a stand-in that makes things worse is
  caught.
- M0 gate (PLAN-V2 §8): tap → `exec Preferences`; boot-to-UI ≤ 12 min.
  W3 exit: tap → Settings ≤ 60 s; boot-to-UI ≤ 10 min on x86.

## Open questions (answer in a booted guest, not by guessing)

1. What XPC messages do clients actually send to
   `com.apple.mobilegestalt.xpc`, and in what shape?
2. What user/domain must the daemon run in (mgprobe runs as
   mobile/501; the real helper's domain is not recorded here)?
3. What signature/entitlement does the guest accept for a daemon
   that owns a Mach service?
4. Does the CacheExtra pre-seed already shorten the 19-min stall on
   its own — i.e. how much of the stall is left for the daemon to fix?
   Measure before building the daemon.
