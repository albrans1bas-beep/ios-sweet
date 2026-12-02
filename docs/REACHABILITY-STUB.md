# W2: reachability stub — report "online" so `NSURLSession` doesn't hang

Design note for PLAN-V2 W2. Exit: an `NSURLSession` task returns within
5 s — data, or a fast failure — and never hangs for 60 s+ waiting on
reachability. The stub is a stopgap, not a network: it must be removable
in one rebuild.

## Current state (2026-12-02)

- The guest has **no NIC by default**: `tools/qemu-sweet.py` attaches
  no network device unless `--net` is passed (commit `825780cd`), and
  the adapter binding is still unproven in a booted guest. Safari opens
  but stays blank, and any app that gates on reachability waits on a
  query that can never be answered.
- `docs/VIRTIO-NET.md` is the real fix (approach 1): QEMU `usb-net` +
  `qemu-xhci` + user NAT so iOS's `AppleUSBEthernet` binds the adapter
  as `ue0`. If that binds, reachability answers itself and **no stub
  is needed**.
- This note is VIRTIO-NET approach 2, for the case where the adapter
  refuses to bind in a booted guest: make the guest *believe* it is
  online so UI flows stop hanging, and accept that real fetches fail.
- W2 in `docs/PROGRESS.md`: virtio-net has a design note
  (`docs/VIRTIO-NET.md`) and the `--net` flag (`825780cd`), still
  unproven in a booted guest; battery/thermal/power stubs
  (`docs/BATTERY-THERMAL-STUBS.md`, `c31ba3e5`) and the silent audio
  sink (`docs/SILENT-AUDIO.md`, `eb2c1059`) have design notes. This
  stub is the last W2 design note; the remaining W2 work is proving
  each one in a booted guest.

## How iOS decides "online"

Two APIs, both must be covered — patching only one leaves the other
hanging:

1. **`SCNetworkReachability`** (`SystemConfiguration` framework):
   `SCNetworkReachabilityCreateWithAddress` /
   `CreateWithName`, then `SCNetworkReachabilityGetFlags` or an
   async callback on a run loop. The flags that matter are
   `kSCNetworkReachabilityFlagsReachable` (bit 1) and
   `kSCNetworkReachabilityFlagsConnectionRequired` (bit 2);
   `kSCNetworkReachabilityFlagsIsWWAN` (bit 18) marks cellular.
   Apps treat *Reachable and not ConnectionRequired* as online.
   Underneath, the flags come from `networkd`/`configd`, which watch
   real interfaces — with no interface, nothing ever answers.
2. **`NWPathMonitor`** (`Network` framework, what `NSURLSession`
   actually consults on iOS 16): reports an `NWPath` with a status
   (`satisfied` / `unsatisfied`) and an interface type. A stub that
   only fixes `SCNetworkReachability` still leaves `NSURLSession`
   waiting on a path update that never comes.

## Approach 1 (first): get the real network, skip the stub

Build VIRTIO-NET approach 1 first and test it in a booted guest. If
`ue0` appears and a fetch works, stop here — a stub would only mask
real network breakage in the CI metrics. Do not build the stub
speculatively; build it only after a booted-guest test shows the
adapter cannot bind.

## Approach 2 (the stub): patch the two public entry points in the DSC

Patch the dyld shared cache with the existing `patch-ios-dsc` tool
(the same technique as the gestalt stand-in in
`docs/GESTALT-STANDIN.md`):

- `SCNetworkReachabilityGetFlags`: always set `Reachable`, always
  clear `ConnectionRequired`, never set `IsWWAN`. Reporting Wi-Fi
  rather than cellular matters: with `IsWWAN` set, apps defer large
  downloads and background fetch behaves differently.
- `NWPathMonitor`'s path-update delivery: report a `satisfied` path,
  interface type Wi-Fi, `isExpensive = false`.

Patch the **public entry points** in `SystemConfiguration` and
`Network`, not `networkd`/`configd` themselves. Those daemons own
interface state; lying to them confuses everything downstream —
including the real network, when it eventually arrives — and a stub
inside a daemon is far harder to remove cleanly.

## Kill switch

The stub is off by default and lives behind a build flag, e.g.
`sweet-root-tweaks.py --reachability-stub`, applied at image-build
time only. Removing it is a rebuild without the flag — no guest-side
state, no plist left behind. It must never ship in a v1.0 product
image: a shipped stub would make the emulator claim connectivity it
does not have. While the stub is on, the App Store and software-update
flows must be treated as unsupported (they will attempt real downloads
and fail); record that in the UI copy when M3 gets there.

## Test plan (needs a booted guest — design only until then)

1. A small test binary calls `SCNetworkReachabilityGetFlags` for
   `8.8.8.8` and for a hostname; assert `Reachable` is set within
   1 s of the call.
2. An `NWPathMonitor` update fires with a `satisfied` path.
3. An `NSURLSession` data task to `https://example.com` returns
   within 5 s. The pass criterion for the stub is *fails fast, never
   hangs* — loading the page is the criterion for the real network
   (VIRTIO-NET approach 1), not for this stub.
4. Revert test: rebuild the image without the flag; the same calls
   report not-reachable again. If they still report online, the stub
   leaked somewhere it should not have.
5. Soak watch: with the stub on, check no daemon spins on background
   fetch / photo sync attempts that a "Wi-Fi" report can trigger;
   watch daemon CPU in the ring log during the nightly soak.

## Risks

- **Confusing failures**: apps attempt real downloads and get
  network errors instead of "offline" UI. Acceptable for a stopgap,
  but it must be labelled as such wherever the image is used.
- **Background-work spin**: a satisfied Wi-Fi path can wake
  background fetch, photo sync and other daemons that then retry
  forever. The soak watch in the test plan is there to catch this.
- **DSC patch breakage**: a bad patch breaks dyld-cache validation
  for every process. Apply it only through `patch-ios-dsc` and verify
  with the same marker-guard approach as the kernel patch series —
  a silently skipped patch must fail the build, not ship.
- **Masking**: if the real network (approach 1) is later fixed while
  the stub is still in the image, CI metrics will look fine while the
  network is actually broken. Remove the stub the same run the real
  network lands, and keep the revert test in CI.

## Related work

- `docs/VIRTIO-NET.md` — the real network; this stub is its
  approach 2.
- `docs/GESTALT-STANDIN.md` — the same DSC-patch technique for
  another lying-to-the-guest service.
- `tools/sweet-root-tweaks.py` — the install point for the build
  flag; it already merges image-time defaults.
- `tools/sweet-metric-gate.py` — tap/app-launch metrics should
  improve once apps stop hanging on reachability; if they do not,
  the hang is somewhere else.
