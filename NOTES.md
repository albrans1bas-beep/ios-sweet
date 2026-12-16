# iOS 16 on sweet (Redmi Note 10 Pro, SM7150) - working notes

### Final capture shutdown order (#153)

The launcher now reaps QEMU after the final QMP session closes, before
reading or rendering the framebuffer. The new order check failed on
b3be645 and passed with the fix. An offline replay with a real sleeping
child could acquire a simulated overlay lock before the framebuffer read
and PNG encode. Host checks passed for the launcher (68), metrics (28),
QEMU settings (41), and log extraction (26). Live guest and qcow2 behavior
were not tested.

### Final QMP pause verification (#152)

Final capture now checks native `stop` and `query-status` on the capture
connection before reading registers or memory. Offline, a rejected stop, a
still-running guest and a missing running flag each produced `capture_failed`
with no final dumps. The periodic evidence survived and the child was reaped.
The paused control extracted exactly the current log. No live guest was run.

### Early QEMU exit in a reused output directory (#150)

On the host fixture, an immediate exit now leaves the periodic PNG intact and
records `qemu_exited` with the child status. The launcher clears the previous
final framebuffer (raw, PNG and decoded text) and register dump before launch.

### Final symbol capture (#151, offline checks, 2026-12-10)

On the #141/#150 branch at `a8f1ff2`, a rejected symbol save still let the
launcher report success. The #151 fixture reuses a directory containing an old
kernel ring and byte counter. With the fix, rejecting either save, omitting a
file or writing it short returns 1 and the extractor exits 2. A successful pair
extracts only the new log. The fixture also checks the framebuffer, periodic
symbol files and child cleanup.

### Final framebuffer capture (#141, #150; host checks, 2026-12-10)

On the #141 candidate (`e17a702`), the #150 regression fixture reproduced
stale output from a rejected final framebuffer save. With the follow-up
patch, rejection in clean and reused directories returns 1, records the
monitor error, and preserves the periodic PNG. A successful capture replaces
the seeded red frame with the fresh black frame. These are offline results.

### >>> UPDATE 2026-12-07 - the "black panel" was the iPhone Unavailable lock screen <<<

**Root cause of the missing home screen / Safari drive (#5):** every CI boot
since the always-on work was sitting on the iOS lockout screen, not the home
screen. `home.png` and the 1800-3000 s frames from run `47621812614` show the
dark wallpaper, a ticking clock and "iPhone Unavailable" with an Emergency
button; run `47634272986` was still on the boot spinner at 1560 s and then
went black. The tweak was the cause: `SBDeviceLockBlocked` is SpringBoard's
lockout *state*, so writing it `True` into a fresh rootfs marked the device
disabled. No key or tap can reach an app from there, which is why the whole
keyboard drive (Command-Space, "Safari", Return, Command-L, "example.com")
reached the HID service and still produced no `exec MobileSafari` and no
`TX flow`.

**Fix (`8e7293b`):** write the documented SpringBoardFoundation keys instead -
`SBDontLockEver`, `SBDisableIdleSleep`, `SBDisableAutoDim`,
`SBDontDimOrLockOnAC`, `SBDisableAttentionAwareness`, `SBSupportTapToWake` -
clear `SBDeviceLockFailedAttempts`/the block timestamp, and set
`SBDeviceLockBlocked` False. `sweet-wait-guest.sh` now rejects an in-band
frame that carries the lock screen's centred Emergency pill
(`sweet-latency.py --probe` prints `lock 0|1`), and `rootfs.yml` runs the
Settings tap and the Safari drive only when the home snapshot landed, so a
late boot can no longer be driven into a lockout. Run `47917713103` is the
first boot with the corrected prefs.

**Correction 2026-12-09 - that first boot never exercised the fix.** Run
`47917713103` read 1.1% (Apple logo) -> 0.2% (black) at every poll for its
whole 4200 s deadline; `47804012324` (head `583fd31`, old prefs) and the
`net=none` soak `48061941491` behave the same. SpringBoard never drew, so the
"iPhone Unavailable" fix is still unproven. The last run that drew a lock
screen is `47621812614`; kernel-latest at that moment was the `ee15db0`
build (`47606186103`), which carries virtio-net + SweetHIDKeyboard +
always-on. Everything from the `481133c` build onward stays black even
though its only kernel-source diff is the HID log cap (16 -> 64).

**Pin + budget (`270ed4f`):** `rootfs.yml` now takes `kernel_run`, an
`xnu.yml` run id whose `xnu-kernel` artifact replaces the rolling kernel, and
the rootfs job timeout is 210 min. Run `48276328743` boots the `ee15db0`
kernel (`kernel_run=47606186103`) with `secs=7200`, `snap_every=0` (no
periodic stop/pmemsave pauses) and `net=virtio`. The 70-minute deadline was
shorter than `47621812614`'s own boot, which reached the lock screen during
the drive after the wait had already timed out.

**Final capture cleanup (#141):** the host launcher replay injects the
final QMP greeting timeout seen in run 47917713103. It verifies that the
launcher reaps QEMU, removes ram.bin, preserves periodic evidence and
returns exit 1 with a failed capture record. On base `9abeb5a`, all 36
launcher checks passed. Host replays also retained watchdog exit 4 and panic
exit 2. The original live monitor timeout cause is still unknown.

**WSM (mxhm11cr/WSM) is not a shortcut for this target.** Its "iOS
Simulator" is Apple's CoreSimulator running inside a macOS guest (Xcode,
`xcrun simctl`), not an iOS device image: it cannot boot this arm64 rootfs
and its networking is the macOS guest's own stack. The transferable part is
only the OS-level idle suppression (`pmset -a displaysleep 0 sleep 0`,
screensaver idle 0), which maps to the SpringBoard keys above.

### >>> UPDATE 2026-12-06 - virtio-net: address/route/traffic proven, Safari page still open <<<

**What is proven in a booted CI guest** (run `47523692929`, kernel
`997e6fb`): `vnet0` gets `10.0.2.15/24` through
`in_control(SIOCAIFADDR)` (`rc 0`, readback `ifa 0 0x0a00020f mask
0xffffff00`), the default route via 10.0.2.2 (`rc 0`, scope 3), first TX
(ARP) and RX frames, and RX/TX counters climbing while Safari ran. The
guest survives the first RX frame that used to panic (#110).

**What is NOT proven:** Safari actually loading a page. The
`net=virtio` acceptance is still `refused` in every full run since.
What the recent runs showed, in order:
- the dock tap at 562,2265 launched the Home/TV tile (the dock is not
  stable across image builds), so the URL went to the wrong app;
- `cmd+space` for the Spotlight fallback was rejected by QEMU:
  `send-key ['meta_l','space']: Parameter 'data' does not accept value
  'space'`. QEMU's qcode is `spc`; fixed in `31be3da` (`sweet-keys.py`
  maps both `space` and ` ` to `spc`);
- the panel often goes black from ~1000 s and never returns, so the
  home-band wait times out. Patch `0101-sweet-fb-alwayson.patch`
  (boot arg `sweetfb_alwayson=1`, set by the smoke cmdline) stops the
  driver's display-power fade from blanking the panel; the ring shows
  `SWEET FB: display off ignored (sweetfb_alwayson)`. The panel can
  still go black for another reason - in the latest run SpringBoard was
  alive and compositing full-panel layers, but the layers were black -
  so this is not fully explained yet.
- `wait-guest` now presses the side button on a near-black panel
  (`984ad0b`) and reserves 10 minutes for the drive; the saved
  `home.png` / `spotlight.png` diagnostics are staged with the logs.

**Acceptance now requires a real exchange (#108):** the driver logs
`SWEET VNET: TX flow` requests (first 256) and `SWEET VNET: RX flow`
replies (first 64), and `--mode virtio` requires a TX to the pinned
example.com address on 80/443 *and* an RX from it, plus a `safari.png`
with dark page content. A brighter unrelated screen can no longer pass.

**Snapshot:** `sweet-runner.py` used QMP `snapshot-save` without the
required `job-id`/`tag` and every run logged "Parameter 'job-id' is
missing" (no `resume1`, no M0 gate). `658a55a` switches to HMP
`savevm`/`loadvm`/`delvm`.

**Latest run:** `47634272986` (head `481133c`, `secs=4800`). The guest ring
shows the whole keyboard drive reaching the HID service - Command-Space,
"Safari", Return twice, Command-L, "example.com", Return twice - but no
`exec MobileSafari` and no `TX flow` to the pinned address: Spotlight
opened a text field yet never launched the app, and the panel stayed
black. So the keyboard path is proven, the app-launch path is not.

The display still goes black after ~1000 s in most runs even with
`sweetfb_alwayson` (display power requests ignored) and the lock-block
prefs; a live workstation boot reached the home screen (28.8%) but went
black after ~2 min idle, and neither the power key nor a swipe woke it.
That wake defect is the main remaining blocker for any visual CI proof.

### >>> UPDATE 2026-12-01 - kernel-side dead-port trace (0096) is producing data <<<

Track A is un-paused with better instrumentation. Patch 0096
(xnu/patches/0096-sweet-ipc-inactive-eat-trace.patch) instruments both
places where a send to a dead port is silently reported as MACH_MSG_SUCCESS.

Four iterations, each driven by the previous run's output:

1. First version logged 80 eats then rate-limited itself out. All 80 were
   msgh_id 69, bits 0x80000012, to 77 DIFFERENT ports from early pids, so
   the next version filtered id 69 as noise.
2. With id 69 filtered the trace logged ZERO eats -> id 69 IS the dominant
   pattern. The filter was wrong.
3. Per-port hit counter (8 slots, log on hit 1/2/4/8/16): no hot port
   (max hit 2 of 400). msgh_ids present: 69, 875318, 536870912. So the
   stall is not one client hammering one dead port; it is a broad set of
   one-shot sends whose destinations have no receive right.
4. The identifying experiment: dump the first three printable strings of
   each eaten message (XPC requests embed a dictionary naming the target).
   The first version read a fixed 768 bytes and PANICKED the guest
   (Kernel data abort, far 0xfffffe24ccdb0000) because the read ran past
   the kmsg; the current version bounds the scan by hdr->msgh_size minus
   the header+descriptor offset.

First string seen: UserActivityLevels (a SpringBoard activity XPC whose
service is absent). No mobilegestalt string yet, so the eat trace does not
prove the gestalt port is among the dead ports.

Tree-specific lessons (each cost a CI cycle):
- ikm_header / ikm_size are NOT members of struct ipc_kmsg here; use
  ikm_inline_data(kmsg).
- msgh_descriptor_count lives in mach_msg_body_t, not in the header.
- A python generator emitting C one python string per C line must never
  split a C string literal across two python strings (that produced the
  "expected expression" builds twice). NL = chr(92)+'n' is still needed.

Track B (qemu-vphone, QEMU 10.2.2) - PARKED. The build now reaches linking
on CI, gcc-vs-clang issues are handled with --disable-werror, and the
remaining blocker is a hard nettle >= 3.10 requirement in
include/hw/arm/apple-silicon/sep.h (nettle/drbg-ctr.h): Ubuntu noble has
3.9.1, a from-source 3.10 configures and compiles but sudo make install
leaves nothing in /usr/local/lib (verified by ls in the same step), so
meson still resolves 3.9.1. Fix that one step and the binary builds.

## Agent handoff / active work (2026-10-15, latest)

### >>> UPDATE 2026-11-30 (later) - container pre-creation did not fix it; Track A paused <<<

Run 46319834890 (skip_probe=true + the gestalt SystemGroup container
pre-created with the standard layout: metadata plist + Library/Caches,
owner mobile):

- `gestalt container metadata written` in the build; the container exists
  in the image now.
- SpringBoard's symbolicated stall is UNCHANGED: `_mach_msg2_trap <-
  _dispatch_mach_send_and_wait_for_reply <- _xpc_connection_send_message_with_reply_sync
  <- NSXPCConnection <- ___LAUNCH_SERVICES_WAS_ASKED_TO_PERFORM_BLOCKING_IO_ON_THE_MAIN_QUEUE__
  <- __LSCopyServerStore <- LaunchServices::Database::Context::_get
  <- -[FBApplicationDataStoreRepositoryManager
  clearExpiredUninstalledApplicationsFromStoreIfNecessary]` - and this run
  shows NO libMobileGestalt frames in the sampled stack, so the visible
  blocker is the lsd sync XPC.
- MobileGestaltHel still sampled 61x, still frozen at the same
  CFRunLoopRun/mach_msg spot (unslid pc 0x1c2611030 with the run's slide
  0x190a4000).

Five black-box variants have now failed (CacheExtra seed, UserName=root,
MachServices unregister, waiter stub, container pre-creation).  The
remaining lever is launchd-internal (how this launchd registers and keeps
MachServices ports for system jobs under launchd_ios_sessions=1) or a
kernel-side mach port trace that can at least timestamp when the service
port's receive right changes hands.  PAUSING Track A - the cost per
experiment (~50 min CI + analysis) is not converging.

**Track B result stands: 2 vCPUs is the sweet spot** (wake ~23.5 min,
interactive ~38 min; 4 vCPUs adds nothing - the stall is serial-bound).

### >>> UPDATE 2026-11-30 - system-domain probe result; SMP works <<<

**Track A (MG check-in):** the second probe ran in the SYSTEM domain (root,
no UserName, hijacked mobilestoredemodhelper job) and saw exactly what the
mobile-domain probe sees:

```
control look_up(cfprefsd.xpc.daemon) -> 0x44e (BOOTSTRAP_UNKNOWN_SERVICE)
control xpc(cfprefsd.xpc.daemon)     -> Connection invalid
bootstrap_look_up(gestalt)           -> 0x0 port=0x1b0b (resolves)
xpc send to gestalt                  -> Connection invalid
bootstrap_check_in(gestalt)          -> 0x44c (NOT_PRIVILEGED)
```

cfprefsd - which demonstrably works (SpringBoard uses it constantly) - is
INVISIBLE to the probe even from the system domain, so the probe's
bootstrap namespace does not reflect what working clients see, and the
namespace-mismatch theory is dead in its simple form.  The hard fact
stands: the gestalt service name resolves everywhere but delivers to
nobody; the helper idles holding nothing.  The next real step is launchd-
internal (how this launchd registers/keeps MachServices ports for system
jobs under launchd_ios_sessions=1) - a launchd reverse-engineering project,
not a config tweak.  PAUSING Track A here.

**Track B (SMP): SUCCESS.**  `qemu-sweet.py --smp 2` + payload cmdline
`cpus=2` (payload-smp2.bin): the kernel boots stable on 2 vCPUs, the usual
~5 min container crash still happens, the panel wakes at ~23.5 min (vs
~28-30 min at 1 vCPU) and the swipe-up unlock works - interactive at
~38 min vs ~45-50 min baseline.  ~20% faster wall clock, no instability
observed.  Boot command for interactive sessions is now:

  python tools/qemu-sweet.py <payload> <out> --secs 14400 --snap-every 600 \
    --smp 2 --input both --display egl-headless --gpu --overlay \
    --disk D:/ios/rootfs/rootfs.img --kernel <kernel> \
    --dump-symbol sweet_log_ring:0x400000 --dump-symbol sweet_log_total:8

with the payload built via `mkpayload.py <kernel> <adt> <out> --cmdline
"... cpus=2 ..."`.  A 3-4 vCPU test is the natural next step.

### >>> UPDATE 2026-11-29 (night) - two tracks in parallel: MG control test + SMP <<<

Parallel plan (no sub-agents available; CI runners + local background
boots are the parallelism):

- **Track A (CI)**: mgprobe now runs its direct-XPC test against a CONTROL
  service too - com.apple.cfprefsd.xpc.daemon, a demand-started
  LaunchDaemon XPC service SpringBoard talks to constantly.  A live reply
  there proves the probe method is sound and isolates what is special
  about the gestalt service (which resolves but never delivers).  Rootfs
  run with the new helper in flight.
- **Track B (local)**: `qemu-sweet.py --smp 2` + payload cmdline `cpus=2`
  (payload-smp2.bin).  The kernel boots with 2 vCPUs (no early panic;
  SpringBoard exec'd; the ~5 min container crash still happened as
  usual).  The question is whether the constant-rate daemon-spawn/IOKit
  busy loop of the stall parallelizes and shrinks in wall time.  Monitor
  log: /d/ios/tmp/smp2-milestones.log; baseline (1 vCPU): interactive
  ~45-50 min after boot start.

### >>> UPDATE 2026-11-29 (late) - MG workarounds tried and what they showed <<<

| Attempt | Result |
|---|---|
| Seed `CacheExtra` in `private/var/preferences/com.apple.MobileGestalt.plist` (25 d22ap keys) | Probe: `ArtworkDevice1/2ProductDescription` -> NULL fast, `DeviceColor` -> `"unknown"` (the cache read path works), but the helper-backed keys still block. SpringBoard still stalls. |
| `UserName: root` on `com.apple.mobilegestalt.xpc` | No change - SpringBoard's stack still resolves to `_semaphore_wait_trap <- _dispatch_sema4_wait <- libMobileGestalt func_19c57c430/func_19c57c644/func_19c556440+648`. |
| Drop the job's `MachServices` (name cannot resolve) | No change and worse: run 46290821893 still hung on `DeviceColor` and the panel never woke within 1800 s. Reverted. |
| Stub `libMobileGestalt func_19c57c430` to `mov w0,#0; ret` in the dyld cache (rootfs.yml DSC step now patches two vaddrs) | Run 46295336549: `ArtworkDevice1/2` still NULL fast, `DeviceColor` still hangs - the wait is not this function alone (func_19c57c644/`func_19c57c084` in the same chain also wait). |

**What the guest says about the helper (all runs):** the process exists
(`MobileGestaltHel`, pid 96/95) and is frozen in `CFRunLoopRun -> mach_msg`;
`bootstrap_look_up("com.apple.mobilegestalt.xpc")` resolves (port 0xf07) but
every send dies with xpc `Connection invalid`; `bootstrap_check_in` from a
non-privileged caller returns 1100 (NOT_PRIVILEGED, i.e. the name is not
free).  The permissioname is therefore registered but **no live receiver
holds it** - the helper's check-in never lands.

**Why the remaining options are expensive:** the check-in is pure userspace
(launchd sees names only in its own protocol), so a kernel trace cannot name
the service; the helper's launch context is unreadable from a mobile-user
probe (`KERN_PROCARGS2` -> EINVAL).  The next real step is a launchd-side
investigation (how this launchd's `launchd_ios_sessions` path handles a
system-domain MachServices job) or accepting the stall and buying speed
elsewhere (TCG work from vphone-linux: `tb-size=2048` is already in).

**Diagnostic leftovers to remove before shipping an image:** the hijacked
`com.apple.mobilestoredemod` boot job runs `/usr/local/bin/mgprobe`; the
CacheExtra seed is still in place.  Both are harmless but are probes, not
features.

### >>> UPDATE 2026-11-29 - the helper's service port is dead; fail-fast workaround <<<

**Probe results (run 46286492783, `mgprobe` inside the guest):**

```
own bootstrap port:        kr=0x0 port=0x807
bootstrap_look_up(com.apple.mobilegestalt.xpc) -> 0x0 port=0xf07   (resolves)
bootstrap_check_in(same)                       -> 0x44c (=1100 NOT_PRIVILEGED)
xpc_connection_create(...) + send              -> event "Connection invalid"
MGCopyAnswer(ArtworkDevice1/2ProductDescription) -> NULL (fast)
```

So launchd knows the name, but the port it hands out has **no live
receiver**: every send dies immediately. MobileGestaltHelper is alive
(pid 96) and idle in `CFRunLoopRun -> mach_msg`, so it never claimed the
service port (its check-in does not reach launchd's slot). Consequences:

- Every helper-backed `MGCopyAnswer` waits for a reply that cannot arrive;
  with a reply timeout of ~19 minutes that delay *is* the boot stall
  (SpringBoard -> lsd -> MGCopyAnswer -> helper).
- `UserName: root` on the job did NOT change anything (SpringBoard's stack
  after that change still resolves to `_semaphore_wait_trap <-
  _dispatch_sema4_wait <- func_19c57c430/func_19c57c644/
  func_19c556440+648`), so the cross-user check-in theory is dead.
- `KERN_PROCARGS2` on the helper fails with EINVAL from a non-root probe,
  so its launch context is still unknown.

**Workaround under test (run 46290821893):** mkiosroot drops the job's
`MachServices` from the compiled cache, so the service name cannot
resolve and libMobileGestalt's helper XPC fails **immediately** instead of
blocking ~19 minutes. MG then takes the same fallback it already takes
today (NULL / "unknown"), which today is all it ever returns anyway - the
icons are `Waiting...` placeholders either way. If the boot becomes
interactive in minutes, the stall is proven to be purely the reply wait
and we can hunt the check-in with a fast-iteration setup.

**Guest-side facts worth keeping:** the gestalt SystemGroup container is
never created (the helper would create it); `libMobileGestalt` answers
`ProductType` from the device tree instantly; with a seeded CacheExtra
plist `MGCopyAnswer(MainScreenScale)` hangs, and with the plist present
`DeviceColor` answers `"unknown"` - the cache read path itself works.

### >>> UPDATE 2026-11-28 - the stall chain decoded: SpringBoard -> lsd -> MobileGestaltHelper <<<

**Root cause pinned by symbolicated samples (run 46021587214's auto-sample
step, with the cache slide measured by the probe, not guessed):**

- SpringBoard's blocked queue: `mach_msg2_trap <- mach_msg <-
  _dispatch_mach_send_and_wait_for_reply <- _xpc_connection_send_message_with_reply_sync
  <- -[NSXPCConnection _sendSelector:withProxy:arg1:]
  <- ___LAUNCH_SERVICES_WAS_ASKED_TO_PERFORM_BLOCKING_IO_ON_THE_MAIN_QUEUE__
  <- __LSCopyServerStore <- _LSContextInitCommon <- LSApplicationRecord
  _initWithNode: <- _LSDBEnumeratorGetNextObject
  <- -[FBApplicationDataStoreRepositoryManager
  clearExpiredUninstalledApplicationsFromStoreIfNecessary]` - a **synchronous
  XPC to lsd** that never replies (this is the `Waiting...` icon machinery).
- lsd's worker thread (same run): `_mach_msg2_trap` backtrace that unslides
  to `libMobileGestaltExtensions func_1a2e99cac+196`,
  `libMobileGestalt func_19c556440+792` and `_MGCopyAnswerWithError+24` -
  lsd is blocked inside a **MobileGestalt answer**.
- MobileGestaltHelper itself: frozen for the whole run at
  `CFRunLoopRun -> ___CFRunLoopServiceMachPort -> mach_msg` - **idle**, never
  receiving or never answering.

So the chain is SpringBoard -> lsd -> MGCopyAnswer -> helper -> (nothing).
Slide arithmetic is now verified: the probe's own dyld dump gives
libsystem_kernel hdr 0x1f61dc000 with slide 0x33bcc000, and
MGCopyAnswer=0x1d0122994 - 0x33bcc000 = 0x19C556994, exactly the known
`func_19c556440+0x554`.  Note the sampler's printed `slide` matches the
shared-cache slide in a real run (0x33bcc000) but a wrong guess of it made
two earlier symbolicate runs resolve to unrelated frameworks - always take
the slide from a dyld dump.

**Helper job config is intact in the compiled cache** (checked in the same
run): `Label com.apple.mobilegestalt.xpc  MachServices {'com.apple.mobilegestalt.xpc': True}
Program /usr/libexec/MobileGestaltHelper  UserName mobile  RunAtLoad None` -
so our own cache edits did not damage it.  The one unusual thing about the
job is that it is a **cross-user demand start** (mobile inside a system
domain), which is exactly where launchd's port check-in/transfer can fail
silently here.

**Experiment in run 46105347094:** mkiosroot rewrites that job's
`UserName` to `root`.  If clients unblock, the user-context switch is the
bug; if nothing changes, the port/check-in path itself is broken and the
kernel-side mach trace is the next step.

**Probe limitations found (do not repeat):** fork children hang before their
first line (run 46021587214 - a forked child inherits broken Mach port
state) and posix_spawn children never reach main() (run 46100392739 - this
port's third-party posix_spawn path does not work).  Only in-parent,
sequential MGCopyAnswer calls produce data; keys are now ordered
most-informative-first (Artwork*/DeviceColor/UserAssignedDeviceName/
ModelNumber before ProductType/HardwareModel/MainScreenScale and the
helper-backed SerialNumber/UniqueDeviceID).

### >>> UPDATE 2026-11-27 - the stall is the MobileGestaltHelper XPC round trip; probe now maps every key <<<

**mgprobe evidence (runs inside iOS as mobile, one iteration/minute):**

- The gestalt SystemGroup container is NEVER created (10/10 iterations,
  guest 4:47-14:37) while other daemons' containers (lsd.iconscache,
  configurationprofiles, nsurlstoragedresources, ...) DO exist with MCM
  metadata plists.  `/private/var/containers/Bundle/Application` is also
  missing - that is why every icon renders as `Waiting...`.
- In-process `MGCopyAnswer` returns FAST: `ProductType` -> `iPhone10,3`
  (the kernel device tree answers correctly!), `HardwareModel` /
  `MainScreenScale` -> NULL when no cache file exists.  So the ~19-minute
  SpringBoard block is NOT a slow in-process answer - it is the
  **MobileGestaltHelper XPC round trip** (matches the sampled
  `dispatch_semaphore_wait` inside libMobileGestalt).
- **With the seeded CacheExtra plist present, `MGCopyAnswer(MainScreenScale)`
  HANGS** (run 45997115265: iteration 2 logged `calling...`, iterations
  3-11 never ran).  Reading the cache sends MG into the cache-refresh path
  -> helper XPC -> the same hang.  The helper round trip is confirmed.
- Kernel sampler stacks of the helper during the stall (tb2k ring dumps):
  t0 frozen at the same PC every 600 s (blocked, not spinning),
  `pc 0x1c54b5030 lr 0x1c54c6b18 bt ... 0x189d00148 0x189d012e0
  0x189d05d20 0x189d44bec 0x1004f6844 0x1a74c8344`.  Two symbolicate runs
  of these addresses resolved to unrelated frameworks
  (UserNotificationsUIKit / UIKitCore / ANECompiler) - the sampler's
  `slide` field does not map to the shared-cache load address the way we
  assumed; the probe now prints its dyld image list so the cache slide is
  measured, not guessed (MGCopyAnswer=0x1da1ba994 in run 45952003614 with
  the known-good unslid 0x19c556994 pins the CI cache slide at 0x3dc64000).

**Fix candidate in the image now:** mkiosroot pre-seeds
`/private/var/preferences/com.apple.MobileGestalt.plist` with a 25-key
CacheExtra dict (d22ap facts, jailbreak-spoofed plist shape).  It did not
prevent the hang (the probe hung on MainScreenScale with it present); the
next probe run (fork per key, 20 s timeout) will map WHICH keys hang and
whether helper-backed keys (SerialNumber, UniqueDeviceID) hang worse.

**mgprobe v3 (commit series around 46021397068):** fork per MGCopyAnswer
call - the child calls and prints, the parent waits 20 s, logs `HANG: <key>
still blocked`, kills the child and continues; dumps the dyld image list
(header address + slide per image) once at start; asks 12 keys over 12
iterations including the helper-backed ones last.

**tb-size=2048 timing test (out-tb2k):** inconclusive - the host slept
mid-run (monitor log jumps 08:27->12:09) so wall-clock comparison is
polluted; the guest-time arc looked unchanged (wake ~2400 s).  The change
stays (it is free and correct), but re-measure only after the guest-side
fix lands.

### >>> UPDATE 2026-11-25 (later still) - compiled mgprobe helper, fast image-only CI works <<<

- Run `45685659077` (`skip_smoke=true`, `keep_image=false`) completed in
  **9m55s** vs ~46 min for a full run: `probe job set:` confirmed,
  `mgprobe.sh` installed, but the candidate scan found **no sh/bash/zsh/
  launchctl anywhere in the image** - the shell probe was dead on arrival.
- Commits `d9ffa02` (+ pushed): `tools/mgprobe.c` is a standalone Mach-O
  helper (directory dumps, cache plist dump, process list) built with the
  iphoneos SDK by the new ~1 min `.github/workflows/mgprobe.yml` and published
  to the `kernel-latest` release. `mkiosroot.sh` now requires `tools/mgprobe`
  and sets the exact-key job's `ProgramArguments` to `/usr/local/bin/mgprobe`.
  `rootfs.yml` downloads the helper with the kernel and checks its install.
- CI run `45688514954` (mgprobe helper build/publish) succeeded in 17 s;
  `mgprobe` asset is on `kernel-latest`. Two fast verification runs failed on
  plumbing (fetch step ordered after the build; downloaded mode 0644 rejected
  by an `-x` check) - fixed in `fd94af8` and `4873621`.
  Run `45691620875` **green in 7m17s**: `probe job set:` printed and the image
  contains `-rwxr-xr-x ... /usr/local/bin/mgprobe` (50,592 B).
- Full run `45696293894` failed on `userspace panic: unexpected exec of
  non-platform binary: /usr/local/bin/mgprobe` - the helper was **unsigned**.
  Commit `b1ea796`: `mgprobe.yml` now ad-hoc codesigns it (`Signature=adhoc`),
  and short smokes skip the `exec SpringBoard` assertion.
- Short run `45704132345` was green (no panic, `exec mgprobe` succeeded) but
  the helper exited 1: the hijacked job is in the **user/501** domain, so
  `mobile` cannot create root-owned `/private/var/log/mgprobe.txt`.
  Commit `960bf7b`: output moved to
  `/private/var/mobile/Library/Caches/mgprobe.txt` (dir created owner 501).
- Short run `45711168406` green: the probe log in the image had only
  `mgprobe start (compiled helper)` - later lines were dirty in the page cache
  when QEMU was SIGKILLed. Commit `1f9912b`: fsync after every line.
  Helper rebuild `45716110085` in flight; next is a full run with
  `keep_image=true`, `secs=1200` to capture all 10 probe iterations.

### >>> UPDATE 2026-11-25 (later) - exact-key probe wired, but the image has no /bin/sh; fast CI mode added <<<

- Commit `cfdb82b`: `mkiosroot.sh` repurposes **only** the exact compiled-cache
  key `/System/Library/LaunchDaemons/com.apple.mobilestoredemod.plist` for
  `mgprobe.sh`, prints `probe job set:`, and **fails the build** if absent.
  All broad substring kickstart edits (`restore`/`obliterat`/`demo`, ~12
  framework binaries) are removed; containermanagerd pre-warm is dropped.
- **Why mgprobe never ran (new finding):** the image has **no `/bin/sh`** and no
  `/usr/bin/launchctl`. Run `45515580528`'s guest log says
  `Missing executable detected ... Job: 'com.apple.mobilestoredemod' Executable:
  '/bin/sh'`; CI `test -x` reports `/mnt/post/bin/sh: no`,
  `/mnt/post/usr/bin/launchctl: no`. Fixing the cache key alone cannot help
  until the probe has a real interpreter path in the image.
- Commit `a96b1e0`: workflow gains a `skip_smoke` input (image-only run ~8 min
  instead of ~40), uses `gzip -1` for the >2 GB `qemu.log`, and prints
  shell/launchctl candidates found in the image. All commits are now pushed.
  CI run `45684342945` was triggered **before the push** (old workflow/code)
  and cancelled; run `45685659077` (`skip_smoke=true`, `keep_image=false`) is
  the fast diagnostic run - read `--- shell/launchctl candidates in the image ---`.
- CI cost measured from run `45515580528` (~46 min total): QEMU smoke 1801 s,
  stage/compress 241 s (gzip -9 of a >2 GB qemu.log), build root 193 s, image
  upload 164 s, free root disk 146 s, all other steps < 80 s each. The smoke
  `--secs` input dominates.

### >>> UPDATE 2026-11-25 - viewer QMP fixed, input verified end-to-end, launchd-cache kickstart withdrawn, mgprobe <<<

**Interactive session works; the boot is still ~40 min.**  Observed in a real
local boot (`D:\ios\run\out-live2`, kernel p0095, `--overlay`):

- **Input pipeline verified end to end.**  A viewer/`sweet-input.py` swipe
  produces `SWEET INPUT: touch down/up ...` in the kernel log *and*
  `SWEET HID: touch 0 up at 585,507 edge` (the kernel tags the bottom-edge
  drag as an unlock edge gesture).  The swipe **unlocked** the lock screen -
  the live frame went from 37 KB (lock screen) to 106 KB (home screen with
  icons).  The Home key redraws.  Taps open Settings/Safari.
- **Clicks that "do nothing" are usually dead spots**, not broken input: the
  two big white squares are `Waiting...` placeholders for apps whose
  containers do not exist yet.
- **QEMU's QMP chardev accepts ONE client.**  The viewer used a per-frame
  connection for grabs *and* a persistent session for input, so the two
  starved each other (`Connection refused`, silently dropped clicks, and
  half-open `CLOSE_WAIT` sockets that then blocked everything).  `sweet-view.py`
  now uses **short-lived sessions** for both grabs and input events (commit
  `8e1d1c7` + follow-up); the launcher's snapshot loop fits in the gaps.
- **Viewer window size matters**: at `--scale 2` the window is 562x1218,
  taller than a 1080p work area, so the bottom of the phone is cut off on
  screen.  Use `--scale 3` (375x812).
- **`qemu-sweet.py --secs N` is guest wall time, and hitting it terminates
  the run.**  A 2700 s limit killed a session seconds after it unlocked (the
  screen goes black, QMP refuses connections, the launcher log ends with the
  last snapshots and a `blank_screen` verdict).  Use `--secs 14400` for
  interactive sessions.
- **QEMU also exits early on its own**: `live3` (14400 s limit) died at
  guest ~12000 s with returncode 4294967295 (-1) while the screen sat idle;
  `qemu.log` shows only ordinary IRQ exception traces, no panic line.
  Treat long sessions as disposable: restart on exit, and always pass
  `--dump-symbol sweet_log_ring:0x400000 --dump-symbol sweet_log_total:8`
  so the last guest state stays recoverable from the ring dump.
- **CORRECTION to the previous section**: "first-launch crash FIXED in CI
  smoke" is wrong.  Run 45313051314 was one lucky smoke; local boots still
  crash deterministically (`exec SpringBoard` x2, `CRASH SpringBoard` x4 in
  out-live2).  The race is still present.

**Launchd-cache kickstart experiment: WITHDRAWN (too broad).**  Matching the
boot-task jobs by cache-key substring (`restore`, `obliterat`, `demo`)
repurposed ~12 jobs - including `FeatureStore.framework`,
`MobileObliteration.framework`, `nfrestore` and `com.apple.mobilestoredemod` -
and there is **no evidence** it makes containermanagerd start earlier (the
smoke still shows `exec containermanagerd` after SpringBoard).  Hijacking
unrelated framework binaries is unsafe; the next image keeps exactly ONE
repurposed job (exact key match) for the probe below.

**MobileGestalt stall (the ~19 min before the UI becomes interactive):**
- The gestalt SystemGroup container does **not exist in the image**:
  `private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache`
  is absent (the CI `find`/`ls`/`strings` on it print nothing), so there is
  no `Library/Caches/com.apple.MobileGestalt.plist` cache either.
- The kernel logs **nothing** about gestalt (the only match in a whole boot
  log is the boot-args line), so the stall cannot be diagnosed kernel-side.
- Stall activity profile (ring-buffer line counts, near-identical at guest
  1200 s and 2400 s => constant-rate busy loop, not a backoff):
  ~302 x `IOK backboardd: matching IOAcceleratorES`, ~190 x `exec xpcproxy`,
  ~150 x `SWEET AKS: contextstored sel 17`.
- **`tools/mgprobe.sh`** (new) is installed to `/usr/local/bin/mgprobe.sh`
  and is meant to run from ONE hijacked boot job; it records, ten times a
  minute apart, the SystemGroup listing, the gestalt cache plist, launchctl's
  state for `com.apple.mobilegestalt.xpc` / `containermanagerd`, and the
  Bundle/app dirs into `/private/var/log/mgprobe.txt`.  CI dumps that file
  after the smoke (`--- mgprobe ---`).
- **It did not run in run 45515580528** (that section is empty): the broad
  edit above overwrote the job's arguments back to `kickstart`, and no
  `probe job set:` line was printed.  Next attempt: exact-key match on
  `com.apple.mobilestoredemod.plist`, plus a workflow `ls -la` of
  `/usr/local/bin/mgprobe.sh` in the image so the install is confirmed.

**CI runs this session (rootfs):** `45499626699` green (label-only match
found nothing), `45507572080` green (key match, 7 jobs repurposed wrongly),
`45515580528` green (mgprobe installed, probe did not run).

**Next steps (agreed 2026-11-25):**
1. Fix the probe wiring: match ONLY the exact cache key
   `/System/Library/LaunchDaemons/com.apple.mobilestoredemod.plist` (no
   substring recursion), print `probe job set:`, and add a workflow
   `ls -la /mnt/post/usr/local/bin/mgprobe.sh` so the install is confirmed
   in the same run.
2. Boot a fresh session from the NEW image (`rootfs-kick3.img`, artifact of
   `45507572080`): 7 boot jobs kickstart containermanagerd and the smoke
   showed 0 SpringBoard crashes, so it may skip the ~5 min crash leg.
3. When the next mgprobe output lands, read `/private/var/log/mgprobe.txt`
   for: does the gestalt SystemGroup container get created, does
   `com.apple.MobileGestalt.plist` appear, is MobileGestaltHelper running
   and what state does launchctl report - that decides the stall fix
   (pre-seed CacheExtra vs repair the helper path).

**New image on disk:** artifact of `45507572080` (6,255,120,832 B zip)
downloaded to `D:/ios/dl/`, decompressed to `D:/ios/dl/rootfs-kick3.img.gz`
(raw 16 GB image, misleading `.gz` suffix) - install as
`D:/ios/rootfs/rootfs-kick3.img`, keep `rootfs.img` for running sessions.

### >>> UPDATE 2026-11-24 (later) - CI smoke happened to be clean (timing luck, see 2026-11-25); panel 1125x2436; MobileGestalt init block identified <<<

- **`AGENTS.md` rewritten (commit `ce41024`)**: compact current-state guide -
  verified host quirks (no WSL, QEMU under `C:\Program Files\QEMU`, D: artifacts,
  `gh run download` stalls), CI/QEMU command lines, `--overlay` and
  `--display egl-headless --gpu` requirements, patch numbering, device rules.

**Containermanagerd pre-warm**: the factory
`System/Library/LaunchDaemons/com.apple.containermanagerd.plist` ALREADY has
`RunAtLoad = True`, and so does the compiled launchd cache job
(`com.apple.containermanagerd RunAtLoad = True` printed by mkiosroot) - so
RunAtLoad was never the missing piece; the daemon is still demand-started
after SpringBoard (`exec SpringBoard` line 700, `exec containermanagerd`
line 834 in the CI smoke sweetlog).  mkiosroot now also sets RunAtLoad on
the `.system` variant and the cache edit is robust (dict Labels crash fixed).

**CI smoke run 45313051314 (rootfs, green):**
- **ZERO `CRASH SpringBoard`** and exactly ONE `exec SpringBoard` in the
  whole 45-min smoke - the first-launch container race did NOT fire this
  boot.  One data point, not proof, but the boot is on the good path.
- Screen progression: Apple logo (120-600 s) -> kernel console text
  (720-960 s) -> SpringBoard spinner on black (1560 s -> end).  The second
  `SWEET FB: display on` (self-wake) lands near the very end of the smoke -
  the boot is a few minutes behind out-final2's pace but on the same track.
- fsck-after: clean, 0 hfs corruption lines.

**Panel is now 1125x2436 (device-native, no cropping)**: SpringBoard renders
at the d22ap native 375x812@3x = 1125x2436 regardless of the panel size we
report, and the IOMFB swap path copies WITHOUT scaling - the right 45
columns and bottom 36 rows of every screen were cropped off (Settings rows
cut at the bottom, battery at the edge).  Fixed everywhere at once:
- `mkadt.py` FB_W/FB_H/FB_STRIDE = 1125/2436/4500, ADT regenerated,
- `qemu-sweet.py` FB_W/FB_H + dump sizes (fb.png/raw),
- kernel patch **0093** `VIN_PANEL_W/H` = 1125/2436 (CI run 45311121816
  green, sha256 bd30f2a3ffa2c6db, saved as
  `D:\ios\kernel\kernel.development.sweet.p0093`),
- payload rebuilt: `D:\ios\run\payload-0093.bin` (16,606,624 B, same
  cmdline incl. `wdt=-1`).
Touch <-> display are consistent by construction now (digitizer and panel
share the same constants); the old 1080x2400 runs remain valid history.

**19-minute init root-caused (not yet fixed)**: symbolicate of the
relaunched SpringBoard's 600 s sample (run 45308254704): the MAIN thread is
blocked in `dispatch_semaphore_wait_slow` <- libMobileGestalt
(func_19c556440 +648 with 4 nested frames) <- `-[ISDefaults init]`
(IconServices, dispatch_once).  MobileGestaltHelper is UP and IDLE in its
run loop at the same instant, so this is NOT an XPC round-trip - it looks
like libMobileGestalt waiting out a long timeout before falling back to
local computation (fits: boot completes eventually).  The MobileGestalt
cache dir
`private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache`
is EMPTY even after a full boot, so there is no cache to seed from yet.
Next lever if boot time matters: capture which MG keys ISDefaults asks for
and pre-seed CacheExtra, or trace why the helper path stalls.

**In flight**: fresh image with the above from run 45313051314
(`ios-rootfs` artifact, 6,263,713,405 B zip) downloading to
`D:\ios\tmp\rootfs-art2`; next local boot = payload-0093 + new image +
`--overlay --input both --display egl-headless --gpu`, expect: no crash,
lock screen in ~20 min, UNCROPPED UI, touch 1:1.

### >>> UPDATE 2026-11-24 - FULLY INTERACTIVE: unlock, home screen, Settings app <<<

**The emulator is now interactive end to end** (run `D:\ios
un\out-final2`,
clean image + `--overlay`, kernel 0092, both input devices):

1. Boot: root mounts through the qcow2 overlay with **0** hfs corruption.
2. First SpringBoard instance crashes on the container race (~300 s), launchd
   relaunches it (exec SpringBoard x2).
3. **The relaunched SpringBoard turns the panel back on BY ITSELF** - guest
   log: `Unbalanced calls to begin/end appearance transitions for
   <SBCoverSheetPrimarySlidingViewController>` then `SWEET FB: display on`
   and swaps resume. No power key needed; it just takes ~19 minutes of TCG
   time after the relaunch. Do not send keys before that - they do nothing.
4. `SWEET INPUT: touch down/up at X,Y` in the ring for every QMP tap.
5. **Swipe up from the bottom edge unlocks**: 30-step swipe 540,2380 ->
   540,600 produced the cover-sheet dismiss animation (swaps 16 -> 19) and
   the HOME SCREEN: status bar with time, app grid (Settings, Safari in the
   dock, "Waiting..." placeholders), Search pill.
6. **Tapping the Settings icon launches the real Settings app** - fully
   rendered list (Airplane Mode, Wi-Fi, Notifications, Sounds, Focus, Screen
   Time, General, Control Center, Display & Brightness, Home Screen,
   Accessibility), "Sign in to your iPhone" card, status bar clock ticking.

Touch mapping note: the guest UI is 375x812@3x = 1125x2436 but the digitizer
scales to the ADT panel 1080x2400; taps still land correctly (icon positions
estimated from the 1080x2400 framebuffer dump hit what they should), but the
45/36 px skew should be fixed in the driver (VIN_PANEL_W/H or read the real
mode from sweetfb).

Colors: the lock-screen clock, dock and Search pill render red/pink instead
of white/gray in our FB dumps - worth checking the surface format the swap
path copies (fmt 0x42475241 = 'BGRA') vs what the viewer assumes.

### >>> UPDATE 2026-11-23 (later night) - crash root cause narrowed; image corruption; 0092 kernel <<<

- **0092 (virtio-input binds every device) is built and verified in the
  guest**: `SWEET INPUT: virtio-input "QEMU Virtio Keyboard" at transport
  29` AND `"QEMU Virtio Tablet" at transport 30`, both followed by the blk
  probe - no panic. Touch and keys can now coexist.
- **The 32-transport bug**: the ADT advertised a 0x20000 virtio-mmio window
  but QEMU virt maps only 32 x 0x200 = 0x4000. A scan that runs past the
  last transport reads unmapped phys and takes a synchronous external
  abort. This panicked EVERY nodisk boot in `_sweet_vio_rootdev` (blk scan,
  never noticed) and, once 0092 scanned past slot 31, the full boot too.
  Fixed in 0092 (both scans capped at 32) and mkadt.py (0x4000).
  Consequence: the earlier nodisk "touch does not arrive" tests were run on
  panicked kernels - disregard them; the `--device sweetgpu` requirement
  was still real (proven on the live out-clean guest).
- **First-launch SpringBoard crash root cause narrowed**: the crash is in
  `dispatch_once_callout -> +[SBWallpaperController sharedInstance] + 112`
  (CI symbolicate run 45247815826). containermanagerd is exec'd AFTER
  SpringBoard and, sampled at 600 s, sits idle in its run loop
  (mach_msg/CFRunLoop) - so the first launch queries it while it is still
  initializing, the lookup returns nil, SpringBoard aborts; the relaunch
  finds it ready and reaches the lock screen. Our sandbox stand-in
  (0050) returning ENOENT for op 4 (container path) forces the XPC
  fallback, which is what races. Fix candidates: answer op 4 in the kernel,
  or pre-warm containermanagerd. Not blocking: the relaunch path works.
- **The clean image got corrupted again** by hard-killing QEMU with the
  volume mounted (`hfs_mark_inconsistent` spam, daemon crash-looping, and
  the power key no longer waking the panel). `qemu-sweet.py --overlay` now
  boots through a throwaway qcow2 so the base image can never be dirtied;
  use it for every local boot from now on.

### >>> UPDATE 2026-11-23 (night) - LOCK SCREEN COMPOSITED + TOUCH WORKING <<<

**Milestones reached this session (all observed in a real boot of the clean
image, `D:\ios
un\out-live`):**

1. **The lock screen composites.** After the deterministic first-launch
   SpringBoard crash (container lookup, see below), launchd relaunches it and
   the SECOND instance reaches the lock screen: date line, large clock,
   charging battery, camera shortcut, swipe-up indicator. `SWEET FB: swap`
   climbs past 3 and keeps going (swap 21 observed), i.e. CoreAnimation is
   presenting continuously - the earlier "only swap 2/3 then nothing" was the
   crash, not a display bug.
2. **The crash is deterministic and unrelated to the image.** Both the dirty
   and the freshly downloaded clean image die with the identical
   `NSInvalidArgumentException -[NSURL initFileURLWithPath:]` chain
   `-[SBMainWorkspace start] -> +[SBCoverSheetPresentationManager
   sharedInstance] -> +[SBWallpaperController init] ->
   -[PBUIPosterViewController init] ->
   +[PBUIPathProvider scopedSystemContainerForCurrentProcess] ->
   -[BSSystemContainerForCurrentProcessPathProvider defaultPath]` returning
   nil. Unsliding both runs (slides 0x4da54000 / 0x3da8000) gives identical
   addresses. The `com.apple.springboard` system container DOES exist in the
   image, so the lookup - not the container - is what fails. Still open.
3. **Touch now works end to end.** Two separate host-side bugs had to be
   fixed, both in tools/, no kernel change needed:
   - **The kernel driver binds only ONE virtio-input device** (patch 0082
     scans the mmio window and `break`s at the first `VDEV_ID_INPUT`).
     With the tablet and the keyboard both attached the keyboard won and
     touch was dead (`0 x SWEET INPUT: touch` for a whole boot, while
     `SWEET HID: key 0x30` proved keys worked). Workaround:
     `qemu-sweet.py --input tablet` attaches the tablet alone. Real fix
     pending: the driver should keep one state per device.
   - **QMP `input-send-event` does not take the input device.** Naming the
     tablet fails with `Device sweettab (head 0) is not bound to a
     QemuConsole`; with no device name the event is accepted and silently
     dropped (`-nographic` gives QEMU no graphics console at all). The
     event has to enter through a GRAPHICS device that owns a QemuConsole,
     and QEMU then routes it to the guest's virtio-input device. Hence
     `qemu-sweet.py --display egl-headless --gpu`
     (`-device virtio-gpu-pci,id=sweetgpu`), and `--device sweetgpu` on
     `sweet-input.py` / `sweet-view.py`. Verified:
     `SWEET INPUT: touch down at 540,1200` / `touch up at 540,1200` in the
     guest ring. `--vnc` alone was NOT enough.
4. **Viewer hangs ("not responding") explained.** `tools/sweet-view.py`
   does blocking QMP calls from a Tk callback, and the QMP chardev wedges if
   a client is killed mid-command (observed: connections stuck in
   `CloseWait`, every later client hanging). `qmp_session()` now sets a 20 s
   socket timeout and raises instead of blocking forever. Still prefer a
   clean exit over `taskkill` of anything holding QMP.

**Commands that work now:**

```
python tools/qemu-sweet.py D:/ios/run/payload.bin D:/ios/run/out-live   --secs 2700 --snap-every 300 --input tablet --display egl-headless --gpu   --disk D:/ios/rootfs/rootfs.img --kernel D:/ios/kernel/kernel.development.sweet   --dump-symbol sweet_log_ring:0x400000 --dump-symbol sweet_log_total:8
python tools/sweet-view.py --outdir D:/ios/run/out-live --fps 2 --scale 2
python tools/sweet-input.py --mon tcp:127.0.0.1:PORT tap 540 1200
```

**Next:** (a) unlock with a bottom-edge swipe and see the home screen;
(b) fix patch 0082 to drive several virtio-input devices at once;
(c) keep chasing why `BSSystemContainerForCurrentProcessPathProvider` gets
nil (the first-launch crash) - the relaunch masks it but it will bite every
SpringBoard launch.

### >>> UPDATE 2026-11-23 (later) - virtio-input kernel is live in the guest; the black screen is a DIRTY IMAGE, not a userland bug; fresh image downloading <<<

**Commits:** `f118dfc` (rootfs.yml + sweet-root-tweaks.py: clear SpringBoard
saved state, symbolicate this run's crash), `8247941` (sweet-image.py:
resumable artifact download).

- **Kernel CI `45096761764` (commit `8aa32ab`) is green** - the virtio-input
  driver built. `kernel.development.sweet` in `kernel-latest` is that build
  (17,223,512 B, sha256 `8f371f77...`), downloaded to `D:\ios\kernel\`,
  payload rebuilt at `D:\ios\run\payload.bin` (16,606,304 B).
- **The input path works end to end in QEMU.** In the guest log:
  `SWEET INPUT: virtio-input "QEMU Virtio Keyboard" at transport 29 ...
  abs 0..32767 x 0..32767`, then `SWEET HID: SweetHIDTouch open by
  IOHIDEventServiceUserClient -> 1` and the same for buttons: backboardd
  opened both HID services. `tools/sweet-view.py` click -> QMP
  input-send-event -> guest is confirmed (`touch down 592,178` on the host
  side). First real input this guest has ever had.
- **Observed on the OLD (dirty) local image `D:\ios\rootfs\rootfs.img`:**
  SpringBoard dies at startup - `NSInvalidArgumentException
  -[NSURL initFileURLWithPath:]: nil string parameter`, `CRASH
  SpringBoard[27] sig 6`, then relaunch - so the panel only ever shows
  kernel console text and `SWEET FB: swap 2`/`swap 3` are the last frames
  ever presented. That image also spams `hfs: BlockMarkFreeInternal() ...
  unallocated blocks` / `hfs_mark_inconsistent` - it was corrupted by
  repeated SIGKILLed boots (no hfsprogs on this host to repair it).
- **A freshly built image does NOT repro it in CI, but DOES repro it here.**
  rootfs run `45103312959` (`keep_image=true`, 2700 s smoke boot, cpus=1)
  ended with SpringBoard **alive** (pid 27, `SWEET PROC` dump), **0** hfs
  corruption lines, fsck "appears to be OK" before and after, only
  `driverkitd` crashed (sig 9). So the dirty local volume was ruled out: the
  clean image was downloaded (16,106,127,360 B, byte-exact), swapped in, and
  booted in `D:\ios\run\out-clean` - **SpringBoard died with the identical
  exception at ~300 s**. Do not trust "green on CI" for userland crashes: a
  4 MiB ring may not carry the crash, and the final `SWEET PROC` dump shows
  SpringBoard alive because launchd **relaunched** it (`exec SpringBoard`
  appears twice).
- **The crash is deterministic and slide-independent.** Unsliding both runs'
  throw stacks (slides 0x4da54000 and 0x3da8000) gives byte-identical
  addresses - same code path on every boot, on both images. Unslid frames:
  `0x186df140c 0x1800cdc28 0x18119af10 0x18119aca0 0x18ddace8c 0x1b0d44410
  0x1b0d4431c 0x1b0d573d4 0x1b0d571a8 ...`; `awdd` later dies with the same
  shape, so the nil URL comes from shared UIKit/Foundation code. Resolution:
  `.github/workflows/symbolicate.yml` (run `45215144772`) takes unslid
  addresses + a rootfs run id, mounts that run's image on ubuntu and calls
  `ipsw dyld a2s` - there is no HFS+ reader and no `ipsw` on this Windows
  host, so symbolication has to happen on CI.
- **The dirty local image** (`D:\ios\rootfs\rootfs-dirty.img`, kept aside)
  additionally spams `hfs: BlockMarkFreeInternal() ... unallocated blocks`;
  that part is real, it just is not the crash.
- **`sweet-image.py` could not finish a transfer on this host**: the first
  attempt wedged at exactly 340 MiB, socket open, zero bytes/s - the same
  failure that killed `gh run download`. Now: Range request from the bytes
  already on disk, 60 s read timeout, fresh SAS URL per retry, retry budget
  (`8247941`). Verified resuming from 340 MiB -> 1.7 GiB.
- **Running right now:** the clean image (`D:/ios/rootfs/rootfs.img`, 15 GiB,
  byte-exact from run 45103312959) boots in `D:/ios/run/out-clean` (QMP
  endpoint in `out-clean/mon.txt`, live viewer attached, framebuffer + 4 MiB
  log ring dumped every 300 s). It crashes SpringBoard the same way at ~300 s;
  that log is the reference for the fix.
- **Next concrete action:** read `resolved.txt` from symbolicate run
  `45215144772`, pick the frames inside UIKitCore / Foundation /
  FrontBoard, and find which `-initFileURLWithPath:` gets nil - i.e. the
  caller that reads a path out of a plist or the environment. Fix that
  path; the image is not the problem.


### >>> UPDATE 2026-11-23 - CI was blocked by retired runners, not by a queue; kernel rebuilding on macos-15-intel with patch 0091; rootfs image being rebuilt with keep_image for the Windows host <<<

**Commits:** `d4eca6f` (xnu.yml -> macos-15-intel + patch 0091), `5bc1786`
(rootfs.yml: `fsck -fy` the image before upload), `b2b1c98` (qemu-sweet.py runs
on a stock Windows host).

- **The queued kernel build could never have started.** Run `45085007083`
  (`4dd17d5`, `runs-on: macos-13`) sat queued for 15 min: GitHub-hosted
  `macos-13` **no longer exists**, and `macos-14` was retired **2026-11-02**
  (actions/runner-images README: only `macos-26`, `macos-15`, `macos-14` were
  listed, 14 marked deprecated/retired). The surviving x64 image is
  `macos-15-intel`. Its oldest Xcode is **16.0** - the version whose `iig`
  emits `IORPC.kernelContent`, which xnu-8796 lacks. Fix: **patch 0091**
  backports the field from xnu-11215 (`struct IORPC` gains
  `IORPCMessage *kernelContent;` under `#ifdef KERNEL`). The workflow also
  tees the build to `build.log` and prints unique `error:` lines, because
  `make -k` buries them in an ~8 min log.
- **Run `45086301027`** (push of `d4eca6f`) started on `macos-15-intel` within
  seconds - the runner label is real. **Result: the iig backport is enough.**
  The build got past I/O Kit generation and failed on exactly one line, in our
  own driver: `bsd/dev/sweet_virtio.c:751: sv.regs = NULL;` -
  `-Wint-conversion` is an error in clang 16 (Xcode 15 only warned). Fixed in
  0082 (`sv.regs = 0;`). No Apple source or SDK-15 error appeared at all.
- **Run `45089508155` (`765f025`) GREEN in 14m15s.** `kernel-latest` now
  carries `kernel.development.sweet` 17,223,392 B (2026-11-23T00:47:51Z) +
  `SHA256SUMS`; downloaded to `D:\ios\kernel\`, payload rebuilt
  (16,607,200 B) and verified booting without a disk (30 s,
  `no_panic_observed`, 0 unknown glyphs).
- **`gh run download` stalls on this host** (0 B/s for 40 min, no temp file,
  no socket traffic). `tools/sweet-image.py` now streams the artifact zip
  through the API 302 to the Azure blob URL and gunzips the single member in
  one pass, so the 15 GB image is never duplicated on disk.
- **The Oct runs are gone.** `gh api .../runs/39707027351/artifacts` =
  `total_count 0` (7-day retention), so the lock-screen image from the Oct 22
  success cannot be downloaded. The only surviving build product is the
  rolling release asset `kernel.development.sweet` (17,224,416 B, 2026-10-21,
  now at `D:\ios\kernel\`). Hence the image rebuild.
- **Run `45086442700`** (`rootfs.yml`, `keep_image=true`, `secs=600`,
  `snap_every=300`): rebuilds the 15G image on ubuntu-24.04 and uploads
  `rootfs.img.gz` (3-day retention). The staging step now runs
  `fsck.hfsplus -f -y` first, because the smoke boot is SIGKILLed and the
  host has no hfsprogs to repair the volume. Uploads are free for this public
  repo, so the old quota workaround (b64 in the job log) is no longer needed
  for a multi-GB image.
- **Windows host facts (2026-11-23):** repo = `albrans1bas-beep/ios-sweet`
  (public, `gh` authenticated). QEMU 11.1 at `C:\Program Files\QEMU` but
  **not on PATH**; no `llvm-nm`; WSL is **not installed**; `E:` is gone, so
  the Oct Linux-VM work under `E:\linuxvm` is lost. User rule: **all downloads
  and artifacts go to D:** - `D:\ios\{ipsw16,kernel,run,rootfs}`.
- **Local harness validated without a disk** (`b2b1c98`): payload from the
  release kernel + `mkadt.py --qemu` (16,607,200 B) boots in QEMU, snapshots
  and panic text decode with `unknown_glyphs 0`. `qemu-sweet.py` now reads
  defined symbols from the Mach-O `LC_SYMTAB` when `llvm-nm` is missing and
  probes the standard QEMU install dirs (`QEMU_SYSTEM_AARCH64` overrides).
  Without `--disk` the guest panics with a kernel data abort (far
  `0xfffffe1008b58000`) because `-nodefaults` leaves the virtio-mmio window
  unmapped - expected, not a regression.
- **Next:** rootfs run `45086442700` succeeded (24m55s) and its
  `ios-rootfs` artifact (6.22 GB) is being downloaded to
  `D:\ios\rootfs\rootfs.img` (15 GiB image); the CI smoke boot in that run
  mounted `vroot0`, ran `exec SpringBoard`/`exec backboardd` and the
  post-boot `fsck -fy` left "The volume iOSRoot appears to be OK". Then boot
  locally:
  `python tools/qemu-sweet.py D:\ios\run\payload.bin D:\ios\run\out --disk
  D:\ios\rootfs\rootfs.img --secs 3600 --snap-every 300 --kernel
  D:\ios\kernel\kernel.development.sweet --fail-on-panic`. Lock screen needs
  ~1800 s of guest time; this host is a 4-core i5-10300H under TCG, so budget
  3600 s and read `out/fb-NNNs.png`.


### >>> UPDATE 2026-10-22 (later 6) - TCC fix landed (0 SpringBoard crashes); lock screen confirmed again at 1800 s in a 2700 s run; local Ubuntu builder in progress <<<

**Commits:** `9a64e7b` (notes: lock screen reached), `c6c69a3`
(`NSMotionUsageDescription` for SpringBoard/PosterBoard + new crash-address
symbolication + stage every snapshot frame).

- **Run 39702138823 (`c6c69a3`, 1800 s): the TCC abort is gone.**
  `CRASH SpringBoard` count = **0**; the tweaks step logs
  `motion usage System/Library/CoreServices/SpringBoard.app/Info.plist` and
  `motion usage Applications/PosterBoard.app/Info.plist`; the DSC patch still
  applies. Fix = `tools/sweet-root-tweaks.py::motion_usage()` adds
  `NSMotionUsageDescription` to both Info.plists.
- **But that run never drew the lock screen**: 300/600 s black
  (`71a1fb6fd77d`), 900/1200 s kernel `SK[0]` text (`0c481b4798a7`), 1500/1800 s
  the boot spinner (`1e30f37fff93`). The `Unbalanced calls ...
  SBCoverSheetPrimarySlidingViewController` line is still there, so
  SpringBoard creates the lock-screen controller but never commits a frame.
  Reading: boot-duration variance, or a TCC prompt/wait path that stalls the
  first CoverSheet presentation.
- **Run 39707027351 (`c6c69a3`, secs=2700, snap_every=450): success, lock
  screen confirmed at 1800 s** (`fb-1800s.png`, 40,390 B: red `Wednesday,
  December 31` + red `4:29`, charging battery, camera button, home indicator).
  1350 s was still kernel text, 2250/2700 s are the same lock screen dimmed.
  => the lock screen needs roughly 20-30 min of guest time; a 1800 s budget is
  marginal, use secs=2700 for lock-screen runs.
- **Artifact size:** the staged `qemu.log` was 2.3-2.6 GB of raw console
  output and dominated every download. `c6c69a3`+now gzip it to
  `qemu.log.gz`; the local copies under `E:\ioslocal\run4*` were deleted after
  extracting the frames (E: has 68 GB free).
- **Local build path (Ubuntu noble cloud image) - status:**
  - Seed: hand-built FAT12 CIDATA image (`E:\linuxvm\makefatseed.py` ->
    `E:\linuxvm\seed_fat.img`). Builder bugs fixed: root volume-label entry
    must be 32 bytes, LFN terminator `0000` + `ff` padding, **LFN checksum over
    the 11-byte short name**, correct multi-chunk LFN order, and 8.3-only
    names need no LFN entry. Seed carries `user-data`, `meta-data`, `build.sh`,
    `tools.tgz` so the build needs no HTTP at all.
  - A vvfat seed as the first IDE disk made SeaBIOS hang on "Booting from Hard
    Disk..."; all disks are virtio now, cloud image first. QEMU 11 rejects
    `boot=on/off` on `-drive`.
  - `cloud-init` accepts the seed (`Datasource DataSourceNoCloud
    [seed=/dev/vdb]`) and applies the hostname/key. The guest sometimes lands
    in systemd emergency mode (`systemd-udevd.service` failure) - the serial
    console gives a root shell there; a serial reconnect works after killing
    only the driver, and SSH works via `hostfwd 127.0.0.1:2222 -> 22` with
    `E:\linuxvm\id_ed25519`.
  - **Transport:** the 7 GB of dmgs are attached read-only as virtio disks
    (`vde` OS.dmg 4,730,814,044 B, `vdf` SystemOS.dmg 2,743,074,816 B, `vdg`
    AppOS.dmg 10,485,760 B) and copied with `dd` into the work disk. The
    previous HTTP transfer died with `curl: (56) Recv failure: Connection
    reset by peer` on the 4.4 GB file; block-device `dd` reaches 8-58 MB/s.
  - `E:\linuxvm\build2.sh` is the resume-capable build (skips already-copied
    dmgs by exact size, then `mkiosroot.sh` -> `sweet-root-tweaks.py` ->
    `patch-ios-dsc.py` -> `fsck.hfsplus` -> `BUILD_OK`).
  - **Driver fix:** QEMU needs ~2-3 min to bind the serial socket on this
    host; the driver's connect window was 30 s, which killed the VM at
    startup. Now 900 tries.
- **Next:** get the guest through cloud-init to `BUILD_OK`, then boot the
  result locally with `tools/qemu-sweet.py --disk E:\ioslocal\rootfs.img`.

### >>> UPDATE 2026-10-21 (later 5) - LOCK SCREEN REACHED in QEMU (run 39668968848, `3f122eb`); next crash class: NSMotionUsageDescription TCC abort <<<

**Commits:** `3f122eb` (keep PosterBoard, sample SpringBoard, block-device
mkiosroot, local tools) is the run that reached the lock screen.

- **Run 39668968848 (`3f122eb`, secs=1800, snap 300): success.** Job green,
  artifact `rootfs-logs` uploaded (artifact quota freed). fsck-after:
  `The volume iOSRoot appears to be OK` (case-sensitive).
- **Screen (fb.png = final frame, md5 `71F7C663A86CD3BA3B720F16B4FE111E`): the
  iOS 16 lock screen.** Black wallpaper, red `Wednesday, December 31` and big
  red `4:29`, green charging battery top-right, camera button bottom-right,
  home indicator. No wallpaper image (PosterBoard present, none configured) and
  no "swipe up" hint - cosmetic, expected for an unconfigured device; the
  date/time are defaults (no RTC).
- **Progression:** 300 s fb-300s.png (Apple logo + `SK[0]` text), 600 s black,
  900 s fb-900s.png still shows kernel `SK[0]: __nexus_register
  identitieservices(53): nxprov_create: 1` lines; 1200/1500/1800 s frames exist
  only in `qemu-out/` (log b64 dump skips long lines); final fb.png = lock
  screen.
- **PosterBoard fix works:** `Missing executable` is gone from the log.
- **NEW crash class (unfixed): SpringBoard aborts twice, sig 6, same pc**
  `0x1ec8768c0` (unslid `0x1c2a5e6c0`), bt `0x1ec897b78 0x1cc938740 0x1cc938e2c
  0x1cc9340d4 0x1cc938a50 0x1b7df0780 0x1b7dd2a50 0x1c6c19b94 0x1cc9350b0
  0x1bbee2dc8`, reason `This app has crashed because it attempted to access
  privacy-sensitive data without a usage description. The app's Info.plist must
  contain an NSMotionUsageDescription key ...` plus `SWEET Sandbox: dasd
  privilege 10001 denied`. Pids 27 and 245; a later launch survived and drew
  the lock screen (450 s samples). Next fix: add NSMotionUsageDescription to
  `SpringBoard.app/Info.plist` in the rootfs tweaks, then verify stability with
  a longer run.
- **crash-newest.ips** = iPhoneRestore `bug_type 183`, `restore_error
  -536870160`, `splat_installed: 0`, `Could not get options entry from the
  device tree` - restore bookkeeping, not a userspace crash.
- **Local loop:** WSL still dead (CRC). QEMU-Alpine has no hfsplus. Pivoted to
  the **Ubuntu noble cloud image** (`E:\linuxvm\noble-server-cloudimg-amd64.img`,
  qcow2, 593 MiB) with a **CIDATA vvfat seed** (`E:\linuxvm\seed`; the drive
  needs `format=vvfat` or QEMU probes raw and rejects `label=`). cloud-init runs
  `E:\linuxvm\ubuntu-build.sh` (apt: hfsprogs, apfs-fuse,
  linux-modules-extra for hfsplus; builds `/dev/vdd` from `tools.tar.gz`).
  Driver `E:\linuxvm\ubuntu-driver.py` (serial 4557, monitor 4558, `shot.py`
  PPM->PNG screendump). State: VM not running; an earlier boot was serial-silent
  for 6 min (GRUB likely VGA-only), so the next test must screendump at 90 s and
  check cloud-init ran at all.

### >>> UPDATE 2026-10-21 (later 4) - DSC patch works, SpringBoard survives; boot spinner; PosterBoard kept; local loop on QEMU-Alpine <<<

**Commits:** `1bf353e` (raw byte gate), `a7dbef5` (header offsets),
`f7ca5bd` (scan all `dyld_shared_cache_arm64*` subcaches), `99ae527` (accept
any pre-index `stp` prologue), `3f122eb` (keep PosterBoard, sample
SpringBoard, add local image tools).

- **Run 39661619540 (`99ae527`, 1200 s): first boot with the patch applied.**
  The patcher found the hit in subcache `.03` (old bytes
  `f44fbea9 fd7b01a9` = `stp x20,x19,[sp,#-0x20]!` + `stp x29,x30,[sp,#0x10]`)
  and wrote `mov w0,#0; ret`. **No `CRASH SpringBoard`**; the only lock-screen
  line is UIKit's
  `Unbalanced calls to begin/end appearance transitions for
  <SBCoverSheetPrimarySlidingViewController>`, and SpringBoard is alive at the
  end (SWEET PROC dump + samples at 900 s).
- **Screen:** 300 s Apple logo + `SK[0]: __nexus_register / rapportd(84):
  nxprov_create: 1` text (md5 `11cd59c3f50a`); 600 s black
  (`71a1fb6fd77d`); 900 s and 1200 s identical centered spinner
  (`1e30f37fff93`). The crash is fixed, but the UI sits at iOS's boot spinner
  for the last 5+ min; the lock screen is not reached yet.
- **Missing daemon:** at user-session start (guest 16:12:03) launchd logs
  `user/501/com.apple.PosterBoard: Missing executable` - iOS 16's wallpaper
  daemon lives in `/Applications/PosterBoard.app`, which mkiosroot pruned with
  the rest of the app set. `3f122eb` adds `PosterBoard.app` to `keep_apps` and
  adds `SpringBoard` to the sample-symbolication list (its own frames were
  never resolved; only DSC libraries resolve).
- **In flight: run 39668968848 (`3f122eb`, secs=1800, snap_every=300)** -
  rebuilt image with PosterBoard, 30 min boot. Next evidence: fb-1500s/1800s
  and the symbolicated SpringBoard t0 sample. If it still spins, check whether
  the lock screen transition waits on PosterBoard/wallpaper or on first-boot
  data migration (lsd/containermanagerd were still busy at the end of run 46).
- **Local loop (user chose WSL custom kernel): WSL2 is still unusable.**
  `VirtualMachinePlatform` is Disabled and DISM `/RestoreHealth` now fails
  with a CRC error (corrupt component store) - needs a Windows repair/reboot
  path, not more enable attempts. Fallback on this host: **QEMU Alpine 3.20
  VM under TCG** boots `vmlinuz-virt` + `initramfs-virt` over serial; the
  guest build script fetches the dmgs over HTTP from the Windows host.
  **Blocker: Alpine's kernel has no HFS+ support** - no `hfsplus.ko` in the
  initramfs (165 modules) nor in the full modloop (924 modules), so the HFS+
  image cannot be mounted locally. Options: build `hfsplus.ko` against the
  Alpine kernel, use a distro whose kernel ships hfsplus (Ubuntu
  `linux-modules-extra`), or keep CI as the image builder.
- **Local artifacts:** IPSW `E:\ipsw16\iPhone10,3,iPhone10,6_16.7.16_20H392_Restore.ipsw`
  (5.75 GB); dmgs `E:\ipsw16\{OS,SystemOS,AppOS}.dmg` (4.41/2.55/0.01 GB);
  run-46 artifacts+`qemu.log` `E:\ioslocal\run46`; kernel
  `E:\ioslocal\kernel\kernel.development.sweet`; Alpine VM under
  `E:\linuxvm` (`vmlinuz-virt`, `initramfs-virt`, `modloop-virt`,
  `overlay.tar.gz`, `vm-driver.py`, `guest-build.sh`); host HTTP server:
  `python -m http.server 8000 --bind 127.0.0.1 --directory E:/`.

### >>> UPDATE 2026-10-21 (later 3) - crash stack fully symbolicated; DSC nil-patch applied; SpringBoard no longer aborts but CA commit stalled in that run; sampling backboardd now <<<

**Commits:** `9725020`/`8c0ee08`/`20229c7` (static symbolication fixed to unslide),
`3ae3400` (DSC patch step), `5047358` (sample backboardd).

- **Symbolication now works.** The run-35 stack addresses are slid runtime
  vmaddrs; the kernel SMP lines give the boot-wide DSC slide (35:
  `0x1dbec000`, 37c: `0x483d8000`, 39: `0x3b638000` — slide varies per boot,
  dynamic steps read it from the log). Corrected chain (run 39611366563):
  `_loadBitmapForScreen +804` (assert) ← `_UIScreenComplexBoundingPathUtilities
  initWithScreen: +128` ← `+boundingPathUtilitiesForScreen: +80` ←
  `-[UIScreen _boundingPathUtilities] +40` ← `-[UIWindow _boundingPath] +140`
  ← `-[UIView _effectiveBoundingPathAndBoundingPathView:] +168` ←
  `-[UIView _rectTuckedAgainstBoundingPathEdge:...] +228` ← UIScrollView
  indicator/safe-area layout ← `-[UIView layoutSublayersOfLayer:]` ←
  `-[SBCoverSheetSlidingViewController _beginTransitionFromAppeared:]` ←
  `-[SBLockScreenManager _activateLockScreenAnimated:...]` ←
  `-[SBStartupTransitionToLockOut performTransitionWithCompletionBlock:]` ←
  `-[SpringBoard _completeStartupAfterMainSceneConnect:] +4308` ←
  FBScene create/activate. I.e. the crash is exactly at the CoverSheet/lock
  screen presentation, triggered by the scrollview safe-area layout asking
  for the device corner-radius bitmap.
- **DSC patch (`3ae3400`):** new step "Patch UIKitCore complex bounding path
  in DSC" mounts the image, disassembles for the record
  (`_boundingPathUtilities` entry `0x189089614` unslid,
  `UIWindow _boundingPath` `0x188ed4cd8`, `_loadBitmapForScreen`
  `0x1890897c4`), then overwrites the method entry with
  `mov w0,#0; ret` (8 bytes, in-place, mapping-table vmaddr→file offset via
  the dyld cache header; patches only when the first insn looks like a
  prologue). Effect: no complex corner-radius bitmaps anywhere (pre-notch
  behavior). Patch step succeeded in run 39614664981 and the DSC is accepted
  at exec (no panic).
- **Run 39 (39618691088, `3ae3400`, 1200 s) — GREEN job, NO SpringBoard
  crash**, but also no UI: `exec SpringBoard` ring 705, display on 1266,
  backboardd configured IOMFB + created surfaces 2/3 identical to run 37c,
  **but never committed a single swap** (37c: swap 2 two lines after sel 55;
  39: nothing). SpringBoard never reached the scene (no SBRootSceneWindow/
  CoverSheet lines), main thread parked in the standard XPC drain (same
  shape as lsd t4); display off at 2066 (backboardd main loop alive, only
  the CA render thread stalled). Snapshots: 300/600 s identical
  `71a1fb6fd77d` (nothing), 900 s `7ac013d5f519`, 1200 s `e79b025ede56`
  (sizes match run 36's black/console-text frames).
- **backboardd does NOT link UIKitCore** (checked locally from 17.4.1 IPSW
  — no UIKit load command), so the nil-patch cannot directly stall the CA
  commit; the stall is a timing/interrupt variance in the CA/IOMFB commit
  path on our single-vCPU guest (three boots so far have three different
  slides: `0x1dbec000`, `0x483d8000`, `0x3b638000`).
- **In flight: run 39626430402 (`5047358`, 1200 s)** with
  `sweet_sample_names=...backboardd` added — backboardd thread samples will
  show where the CA render thread parks when it stalls. Then: if the stall
  reproduces, symbolicate its stack (dynamic sample step unslides
  automatically) and fix the kernel-side wait; if it doesn't, the patch run
  was variance and the same config needs a rerun to catch the
  CoverSheet-passing boot.
- Boot-variance note: run 37c (pre-patch, 1000 s) had IDENTICAL early boot
  to 39 (exec SpringBoard 705, backboardd 776, driverkitd crash at ~930
  with same backtrace) and swaps 2-6 — so the park is intermittent, not
  structural.
- SpringBoard crash-pre-patch (run 35) happened at the CoverSheet
  presentation ~917 s guest; 1200 s runs are needed.

### >>> UPDATE 2026-10-21 (later 2) - crash stack slides identified; static symbolication fixed to unslide; run 39608828120 in flight <<<

**Commits:** `9725020` + `8c0ee08` (unslide-before-a2s; heredoc→`python3 -c`).

- **Dispatch 422 mystery:** `9725020` broke the workflow YAML (python heredoc
  body at column 0 inside the block scalar) so GitHub saw no
  `workflow_dispatch` trigger → `HTTP 422: Workflow does not have
  'workflow_dispatch' trigger`. `8c0ee08` re-indents all three python blocks
  (YAML parses; `workflow_dispatch` intact). Lesson: in `run: |` blocks every
  line of embedded python needs the block indent; avoid heredocs entirely
  (`python3 -c "..."` with single-quoted python strings).
- **Root cause of the garbage symbolication (run 39605354391, `cd94535`,
  secs=10):** the static step fed run-35 stack addresses (slid runtime
  vmaddrs) straight to `ipsw dyld a2s` → hits on WeatherKit/
  PodcastsFoundation/PassKitUI etc. and `not within any mapping` for the
  0x1e3xxxxxx block. The kernel SMP lines give the boot-wide DSC slide:
  `SMP SpringBoard[27] slide 0x1dbec000` (identical for every process in
  that boot = shared-cache slide; `mh 0x102d28000` is SpringBoard's main
  binary load addr, its own slide ≈ 0x2d28000).
- **Fix (both symbolication steps):** parse `slide 0x...` from
  `sweetlog.txt` (fallback `0x1dbec000`), subtract from each address, then
  `ipsw dyld a2s` against the image DSC. Static step writes /tmp/unslid.txt
  via `python3 -c`, loops a2s.
- **Run 39605354391 (secs=10) QEMU step failure reason:** exit 1 from
  `grep -aq 'exec SpringBoard' sweetlog.txt` (SpringBoard has not exec'd at
  10 s); `result.json` said `no_panic_observed`. Harmless; the static steps
  ran via `if: always()`. No .ips crash reports in the image (SpringBoard
  never got that far in 10 s).
- **In flight: run 39608828120 (`8c0ee08`, secs=10)** — rebuilds the image
  and runs the corrected static symbolication (~20 min; job will still end
  "failure" because of the exec-SpringBoard grep, that is expected). Next:
  read the `slide=` + `== 0x...` outputs from the "Symbolicate known
  SpringBoard crash stack" step, identify the `_loadBitmapForScreen` caller
  chain, then implement the asset-manager fix (or the complex-bounding-path
  bypass) and dispatch a 1200 s validation run (1000 s is too short to reach
  the crash; run 37c).

### >>> UPDATE 2026-10-21 (night) - SpringBoard UI scene comes up with pruned apps + 0090, then aborts on missing UIKit bounding-path asset <<<

**Commits:** `8cfffdb` (run 34 workflow/notes), `87bd3a9` (0090 + prune),
`c269b12` (verify 0090), `38caf66` (probe UIKit assets + embed fb snapshots).

**Run 35 (39554311968, `87bd3a9`, 0090 kernel, pruned apps, 1200 s):**
- Early: `exec SpringBoard`, `exec backboardd`; backboardd presents five
  frames (swaps 2-6, surfaces 2/3 1125x2436 BGRA) in the first 450 s, then
  requests display off. Its render loop stops there; the fade-to-black path
  then owns the panel.
- SpringBoard builds its UI late: `SBRootSceneWindow - display ... 375x812@3x`,
  `SBWindowScene ... Window requested to become key`, and
  `<CoverSheet> ... activationState: ForegroundActive` after sample tick 2
  (~900 s).
- At guest 15:17 (~917 s) SpringBoard aborts:
  `*** Assertion failure in -[_UIScreenComplexBoundingPathUtilities
  _loadBitmapForScreen:type:] ... Failed to load bounding path bitmap data
  from the asset manager for asset name:
  BoundingPathBitmap-1125x2436-375x812-3.00x`, then
  `CRASH SpringBoard reason ns 2 code 0x6`, `SWEET EXIT ... sig 6`;
  launchd re-execs SpringBoard.
- The final fb is black with kernel console text (`SK[0]:
  __nexus_register identityservices(53): nxprov_create: 1`), not the UI.
  fb.txt OCR is a 23-byte gzip: the glyph matcher sees no text. The 900 s
  snapshot exists in `qemu-out/fb-900s.png` but run 35's workflow only
  embedded the final fb, and artifact upload was quota-blocked.
- Timeline from the ring log: `exec SpringBoard` 1169, display on 1728,
  swaps 1806-2090, tick 3 2178, display off 2523, tick 2 2655, CoverSheet
  2779+, crash ~917 s. Ticks are 450/900 s; run is 1200 s.
- UMD/persona still show no user session; SpringBoard's UI does not need
  one to start.

**Run 36 (39583748357, `38caf66`, success):** same 1200 s. Snapshots:
300 s 14,590 B; **600 s 12,744 B = Apple logo on black**; 900 s 7,629 B =
pure black; 1200 s 15,026 B = console text. So the panel/backboardd path
works (logo), the display is off by 900 s, and the CoverSheet UI is never
presented before the abort.

**Asset probe:** the asset is **present** in the image:
`UIKitCore.framework/BoundingPathData.bundle/Assets.car` (101,768 B)
contains the string `BoundingPathBitmap-1125x2436`; the bundle also has
`BoundingPathData` (34,912 B) and no Info.plist. `Artwork.bundle/Assets.car`
is 2,648,184 B. So the failure is a runtime `_UIAssetManager`/catalog load,
not a missing file from the rootfs.

**Run 37 (39588670702, `af7c0f0`) did not start:** GitHub Actions
annotation: "The job was not started because recent account payments have
failed or your spending limit needs to be increased." The workflow now
compares the IPSW original vs the HFS+ copy (md5/mode/size), embeds
`BoundingPathData.bundle/Assets.car` + `BoundingPathData` gzip+b64, and
symbolicates the SpringBoard crash stack (`ipsw dyld a2s`). **CI is blocked
until billing/spending limit is resolved.**

**Next:** once CI works, inspect the extracted `.car`/`BoundingPathData`
(md5 vs IPSW, Mach-O/BOM validity, modes) and the symbolized crash stack. If
the copy is intact, the failure is in the asset-catalog load (bundle path,
`.car` decode, sandbox / missing Info.plist); then either fix that path or
avoid the complex bounding path (corner radius / MG cache, or a screen size
whose asset load works).

**Run 37b (39595426934, `c1c1122`, transferred to naquon0):** the repo was
transferred to `naquon0` to move Actions billing; `naquon0` logged in and
the run started, reaching QEMU. At ~12:21Z GitHub suspended the `naquon0`
account; all API/log access now returns 403 and the run is inaccessible.
`super-xl` lost access after the transfer. The local clone/HEAD `c1c1122`
is intact. Need the suspension appealed/verified; if the account is not
restored, push the local clone to a new repo on a healthy account and rerun
(the `kernel-latest` release must be recreated/ rebuilt).

**Run 37c (39600603998, `3344f32`, `albrans1bas-beep`, 1000 s):**
completed. The image bundle is **byte-identical to the IPSW source**:
`Assets.car` md5 `7b4ca97e...` (101768, 644), `BoundingPathData` md5
`3f66269f...` (34912, 755, Mach-O arm64 MH_BUNDLE), `Info.plist` md5
`682944fa...` (790, bplist), `_CodeSignature/CodeResources` md5
`18c8afe9...` (2467). So the bounding-path asset is not missing/corrupt;
the failure is runtime asset-manager loading. QEMU: SpringBoard alive at
the 900 s sample, display on at ring line 1268, swaps 2-6, display off at
2053, no crash by 1000 s (the run ended just before the UI scene/crash);
all 300/600/900 s snapshots are the same image. 1000 s is too short for
the crash; use 1200 s. Added a step that symbolizes the known run-35
SpringBoard crash stack from the image's DSC without QEMU.

### >>> UPDATE 2026-10-21 (later) - 0089 commpage works; MobileGestalt resolves; seeding now progresses; still no user session <<<

**Commits:** `12468de` (notes), `780a52a` (MG diagnostics: sample the helper,
gestalt cache, launchd job walker keys), `a923c25` (try
`launchd_ios_sessions=1`; launchd/MG diagnostics; LaunchDaemons + global
session-key dump; sample SpringBoard; longer run).

**Runs:**
- **39540266408** (0089, 1200 s): `SWEET MULTIUSER: flags 0x1f5 host_priv 1`
  and UMD `Set Foreground ID + multiuser in commpage successfully`; UMD exits 0.
  But lsd t2 is deadlocked in libMobileGestalt
  `__GenerateBuiltInAppInstallSessionID` at all three ticks (240/480/720), and
  there is still no per-user cfprefsd.
- **39544946590** (600 s): sampled `MobileGestaltHel`, lsd, cfprefsd,
  containermanager, launchd. The helper (pid 100) is **idle in CFRunLoop at
  all ticks**; the gestalt cache directory is **absent**; the helper job is
  `com.apple.mobilegestalt.xpc` (`user=mobile`, no `LimitLoadToSessionType`),
  so it is a system-context LaunchDaemon. lsd t1 waits on the MG semaphore at
  90/180 s and on a sync NSXPC at 270 s.
- **39547690480** (`a923c25`, 900 s, `launchd_ios_sessions=1`): MG **resolves**
  between 180 and 270 s. lsd t1: 90 s = MG semaphore; 180 s =
  `container_replace` sync XPC to containermanager; 270 s = code-signing
  pread. Data containers grow to **61 at 900 s** (28 at 600 s, 102 at 1500 s
  without the fix), so the seed scan is progressing. Still: only the system
  cfprefsd, no `_loginwindow` in passwd, persona/usersession keybags still
  build-time mtime (`systembag.kb` updated), gestalt cache still absent.
  launchd logs only the bootstrapper/boot-args/UMD lines - no session logs.

**Launchd job facts (compiled plist):** `com.apple.cfprefsd.xpc.daemon`
(`sess=None`, `user=None`, `com.apple.cfprefsd.daemon`) and
`com.apple.containermanagerd` (`sess=None`, `user=None`) are the **per-user**
services; their `.system` variants are `LimitLoadToSessionType=System` and are
the only ones running. `MobileGestaltHelper` is **not** session-gated. The
missing **user session** (not the commpage) is therefore what keeps the
per-user cfprefsd / containermanagerd instances unlaunched.
`launchd_ios_sessions=1` alone did **not** create a loginwindow/user session.

**Next:** rootfs run with `secs=1800`, `sweet_sample=450`,
`names=SpringBoard,MobileGestaltHel,lsd,cfprefsd,containermanager,launchd`;
check whether seeding finishes and whether SpringBoard's own thread creates
the session, and dump `/sbin/launchd` session strings + the LaunchDaemons
loginwindow/windowserver/SpringBoard jobs. If seeding completes but the
session is still absent, investigate launchd's iOS-session enable path next.

**Run 34 (dispatched, `8cfffdb`):** 1800 s, sample=450, SpringBoard sampled;
also dumps launchd usersession strings and the full LaunchDaemons list.

**Seeding cost:** one data container per `/Applications` bundle at ~7 s
each under TCG (102 containers at 1500 s, 129 at 3000 s), so a full stock
`/Applications` needs hours. `tools/mkiosroot.sh` now keeps only
`Preferences.app`, `Setup.app` and `MobileSafari.app` and moves the rest to
`/Applications.disabled`; this should cut the lsd seed scan to a few
bundles. Move entries back from that directory to restore the full set.

**Patch 0090 (built immediately after commit):** presets the multiuser
commpage word to `0x1f5` (mobile uid 501) in `commpage_populate()` for
`ARM64_BOARD_CONFIG_SWEET`. Rationale: `launchd` imports
`host_get_multiuser_config_flags` and its session decision likely runs
before UMD's setter (~32 s vs UMD boot task). `0x1f5` is exactly what UMD
writes later, so this is a no-op once UMD runs. Kernel run 39553649929
succeeded; verified in the asset: `commpage_populate+0x608` is
`mov w10, #0x1f5; str w10, [x9, #0x108]`.



### >>> UPDATE 2026-10-21 - root cause found: the SWEET kernel is a macOS-target build, so host_set_multiuser_config_flags returns KERN_NOT_SUPPORTED and the foreground-user commpage is never set <<<

**Commits:** `02d189e` (0087 sync bypass; sample launchd/umd/lsd), `8481e37`
(0088: print host_priv decision for usermanagerd + multiuser setter args),
`e3d1424` (rootfs: dump passwd/keybags, entitlements/imports, cfprefsd jobs),
`38b09f1` (0089: enable the iOS multiuser branch for
`ARM64_BOARD_CONFIG_SWEET`).
Kernel runs 39529045897 (0087), 39538679051 (0088). Rootfs run
39530252145 (1500 s, `sweet_nosync=1`) decoded and symbolicated locally.

**Finding (the root cause):** `xnu/config/MASTER.arm64.sweet` is based on
`MASTER.arm64.MacOSX`, so the kernel is compiled with `XNU_TARGET_OS_OSX=1`.
`host_set_multiuser_config_flags()` is therefore compiled as the macOS stub:
disassembly of the 0088 kernel at `_host_set_multiuser_config_flags` is
`mov w0, #0x2e; ret` (0x2e = KERN_NOT_SUPPORTED). `commpage_update_multiuser_config()`
itself is fine (writes `_commpage_rw_addr + 0x108`). Result: the foreground
uid/multiuser word at `_COMM_PAGE_MULTIUSER_CONFIG` stays 0, launchd sees no
foreground user/console user, no per-user launchd session is created, the
per-user cfprefsd never starts, and `lsd` (a `UserName=mobile` job) blocks
forever in a CFPreferences sync XPC. This explains UMD's
`FAILED to Set Foreground ID + multiuser in commpage successfully` even
though UMD is euid 0 and has a host port. 0089 changes the guard to
`#if !defined(XNU_TARGET_OS_OSX) || defined(ARM64_BOARD_CONFIG_SWEET)`.

**Run 30 stacks (full local symbolication, slide 0x34dc0000):**
- lsd t1 is the **seed scan** (`MIFilesystemScanner` ->
  `MILaunchServicesDatabaseGatherer scanExecutableBundle:` ->
  `_dataContainerCreatingIfNeeded:` -> `MIContainer` ->
  `_container_query_execute` / `_container_replace` ->
  `_container_xpc_send_sync_message` -> mach reply wait). It advances one
  container per sync containermanager XPC, which is why seeding is so slow
  under TCG (102 containers at 1500 s, 129 at 3000 s).
- lsd t2/t3 wait on the "database seeding" dispatch group; t0
  (`performJournalRecovery`) does a `dispatch_sync` to the install-progress
  queue (t3), so `LSServerMain` does not finish and clients are not served.
- lsd t7 is a **CFPreferences sync XPC**
  (`_CFPREFERENCES_IS_WAITING_FOR_USER_CFPREFSD`) waiting for the missing
  per-user cfprefsd. Only the system cfprefsd (pid 92) exists.
- usermanagerd boot task (pid 13) creates the uid-501 session record and
  personas 99/199/1000/100/200, then exits 0; daemon pid 86 is idle.

**0089 result:** kernel run 39539762413 (setter now null check + `printf` +
`commpage_update_multiuser_config` + return 0). Rootfs **39540266408** (1200 s,
`snap_every=300`) confirmed `SWEET MULTIUSER: flags 0x1f5 host_priv 1` and UMD
success, but the per-user cfprefsd still did not start and lsd was still stuck
in MG `__GenerateBuiltInAppInstallSessionID`; see the newer section above.

### >>> UPDATE 2026-10-20 (later) - stdio redirect caused the "SpringBoard respawn loop"; SpringBoard is alive but parked; QEMU sampler runs; CI symbolication added <<<

**Commits:** `9772f48` (0083 exit trace; stdio_to_console reverted),
`9b96537` (print SWEET EXIT counts + fsck tail), `1cdec87` (0083 parse as
uint32 - PE_parse_boot_argn parses numbers, not strings), `2ed9575`
(embed gzip+b64 sweetlog/fb.txt in the job log; artifacts are quota-blocked),
`c6940c9` (QEMU SpringBoard sampler in 0082; drop fairplayd.H2/bluetoothd
launchd jobs; ignore xnu/src-tree and rootfs-logs*), `3956c8e` (sampler
delegates to `sweet_sample_task`), `587ac3b` (CI symbolication step).
Kernel runs 39435792994 / 39444370519 / 39451279311 green; rootfs runs
39436736803 / 39440290056 / 39445064425 / 39452551587 green; symbolication
run 39459395879.

**Findings:**
- The apparent SpringBoard/backboardd crash loop was the launchd
  StandardOut/ErrorPath=/dev/console redirect (NOTES 318). With it removed
  SpringBoard (pid 27) and backboardd (pid 57) are stable across all dumps.
- `SWEET EXIT` trace (0083, `sweet_exit_trace=1`) shows only clean exits:
  bluetoothd/fairplayd.H2 `exit(0)` relaunch loops (hardware absent; jobs now
  dropped), plus 1-2 watchdogd/mount/xpcroleaccountd. **SpringBoard never
  exits and never crashes**; it is alive and parked. FB stays on the Apple
  logo (hash 71a1fb6fd77d) from 120 s to 600 s.
- The 0054 process sampler never runs in QEMU: `sweet_sample_start()` is
  only called from the phone UFS driver. 0082's virtio driver now starts a
  timer (`sweet_sample=SECS`, 3 samples) and calls the existing
  `sweet_sample_task()` from exception.c, so each hit prints
  `SMP SpringBoard[pid] slide 0x.. mh 0x..` + per-thread pc/lr/sp/bt.
- Samples at ~180/360/540 s (run 39452551587): pid 27, slide 0x1dfdc000,
  mh 0x102e20000, only 4-5 threads; pc/lr/bt identical across samples, i.e.
  all threads are parked, not spinning in app code.
- Local symbolication attempt: `research/ipsw-d64` is iOS **18.2**
  (22C152, iPhone14,3), not the guest's 16.7.2/20H392 (iPhone10,3), so its
  image table is wrong for the guest (HealthPlatform/MusicKit soup).
  7-Zip 24.07/25.01 can read the APFS DMG and extract the .NN subcaches,
  but not `dyld_shared_cache_arm64e.symbols`, `.34.dyldlinkedit`,
  `.64.dyldlinkedit` (APFS clones; 0 bytes). Windows ipsw needs those, so
  no local symbolication.
- CI symbolication (587ac3b): the rootfs job keeps ipswbin, mounts
  `rootfs.img` after QEMU (fsck -fy first), parses `SMP SpringBoard` lines,
  subtracts the slide, and runs `ipsw dyld a2s <mounted cache> <addr>
  --cache $BIG/dsc.a2s -d` for up to 64 unique frames. The smoke-test log
  now also prints the SMP lines directly (`SMP (SpringBoard|backboardd)`).
- The b64 sweetlog embed works: run 39452551587 decoded to 168 KB /
  2459 lines; exit trace and console were much quieter after dropping the
  two looping jobs. The artifact quota is still in effect - keep using the
  b64/printed-log path.
- Git: `.gitignore` now has `xnu/src-tree/` and `rootfs-logs*/`; a stray
  `git add -A` once staged the whole src-tree and timed out (index.lock
  had to be removed). Never use `git add -A` in this repo.

**Next:** read the symbolicated frames from run 39459395879. If the names
still look impossible, add the sampled thread state (`th->state`) and/or
sample backboardd to validate the slide; otherwise follow the blocking
function (expect a mach_msg/dispatch wait on a service that never answers).

### >>> UPDATE 2026-10-20 (evening) - symbolication works; SpringBoard waits on lsd's first-boot app scan; lsd starts after SpringBoard <<<

**Commits:** `37a006c` (verbose a2s + 16-address cap; drop `--cache` and
stderr suppression), `ae2c3b9` (sampler takes `sweet_sample_names` list;
sample SpringBoard+lsd+backboardd), `bb66cb5` (per-daemon lsd plist
RunAtLoad + drop launchd.db), `6aec496` (compiled launchd cache edit),
`68761d6` (30-min run input, SpringBoard-first symbolication, LS state dump).
Kernel run 39473867944 green; rootfs runs 39469844287 / 39474956223 /
39480843892 / 39486532750 green; long run 39490835644.

**Findings (verified with real symbols, run 39469844287):**
- The slide was right and `ipsw dyld a2s` needed no `--cache`; the empty
  output was only the suppressed stderr. Guest cache is arm64, `.symbols`
  subcache (592 MB) is present.
- SpringBoard t0 at 180 s: `LSContextInitCommon` -> `_LSContextInitWithOptions`
  -> `LaunchServices::Database::Context::_get` -> `-[LSApplicationRecord
  initWithBundleIdentifier:...]` -> `ControlCenterServices`
  `-[CCSModuleRepository _queue_filterModuleMetadataByAssociatedBundleAvailability:]`
  -> `mach_msg2_trap`: it is waiting for lsd to answer a LaunchServices
  database query. Not a crash, not a UI thread - it is early LS init.
- lsd t0: `_LSServerMain` -> `+[_LSInstallProgressService beginListening]`
  -> `performJournalRecovery` -> `dispatch_sync` ->
  `_DISPATCH_WAIT_FOR_QUEUE_` -> `_kevent_id` (waiting for a queue).
  lsd t1/t3: `__ulock_wait` -> `_dispatch_group_wait_slow` ->
  `_LAUNCH_SERVICES_CLIENTS_ARE_WAITING_FOR_THE_DATABASE_TO_FINISH_SEEDING_`
  -> `LSDatabaseBlockingFetchClient getServerStoreBlocking...` (the client
  request SpringBoard is waiting on).
- lsd's seed thread (run 39486532750) is alive and progressing:
  `MIFilesystemScanner _scanAppsDirectory` -> `MILaunchServicesDatabaseGatherer
  scanExecutableBundle` -> `MIExecutableBundle _dataContainerCreatingIfNeeded`
  -> `MIContainer makeContainerLiveReplacingContainer` ->
  `container_xpc_send_sync_message` -> sync XPC to containermanagerd (pid 66,
  alive, servicing AKS sel 17 container calls). So the first boot scans
  /Applications and creates a data container per bundle over synchronous XPC;
  under TCG this is the visible delay, not a hard deadlock (thread PCs change
  between samples).
- **lsd starts late by design of this boot**: `exec SpringBoard` line 704,
  `exec lsd` line 813. lsd is demand-started by the first LaunchServices
  client. The compiled launchd job cache has 532 jobs and
  `com.apple.lsd` with MachServices only; adding `RunAtLoad` to the daemon
  plist AND to `/System/Library/xpc/launchd.plist` did not change the order
  (launchd logs "(system) entering ondemand mode"; RunAtLoad is not applied
  to lazily loaded jobs). Removing `/private/var/db/com.apple.xpc.launchd`
  did not change it either.
- **Hypothesis under test (run 39490835644):** the boot is merely slow.
  SpringBoard should proceed once the LS seed scan finishes. The 30-min run
  samples at 10/20/30 min (sweet_sample=600), snapshots every 120 s, and
  prints `/private/var/db/lsd` + LS prefs from the image afterwards.

**Next:** if SpringBoard still waits at 30 min, run longer once or instrument
the seed (count `container_replace` calls / print LS DB size per sample).
If SpringBoard proceeds, make the default smoke run long enough or pre-seed
the LS database so later runs are fast.

### >>> UPDATE 2026-10-21 - first boot is a real deadlock: lsd waits on the foreground user session, runningboardd/SpringBoard wait on lsd <<<

**Commits:** `68761d6` (secs/snap inputs, SpringBoard-first symbolication),
`d865cdb` (sample containermanagerd, cap 72, container counts), `e4e46ac`
(50-min run, embed final fb.png b64, app count, depth-5 find), `c59ba26`
(sample runningboardd/launchd, dump LaunchServices files), `37f69d8`
(launchd only), `6dc8906` (usermanagerd only + its strings).
Runs: 39490835644 (30 min), 39498588743 (900 s), 39503374616 (3000 s),
39511522598 (900 s, runningboardd), 39518002758 (900 s, launchd),
39521354834 (900 s, usermanagerd, in flight).

**Findings:**
- Seeding is real work and it progresses, but it does not finish the boot.
  At 900 s: 66 app data containers; at 3000 s: 129 containers of 143
  `/Applications` bundles. lsd's scan thread was seen in
  `MIFilesystemScanner` -> `MILaunchServicesDatabaseGatherer` ->
  `MIExecutableBundle needsDataContainer` -> code-sign validation
  (`MISValidateSignatureAndCopyInfoWithProgress` -> SecStaticCode ->
  DiskRep::bestGuess -> CFBundleCreate -> open) and later in
  MIContainer/containermanagerd sync XPC. It is slow (TCG hashing), not hung.
- lsd's *startup queue* is separately blocked in
  `-[_LSInstallProgressService restoreInactiveInstalls]` ->
  `MIInstalledInfoGatherer _populateBundleRecordValues` ->
  `MIContainer groupContainerURLsForBundleIdentifier:persona:` ->
  `GetEligiblePersonaForBundle` -> `xpc_user_sessions_get_foreground_uid`
  -> `xpc_pipe_routine` -> `mach_msg2_trap` (no reply).
  The main thread's `performJournalRecovery` `dispatch_sync` waits on that
  same serial queue, so `LSServerMain` never finishes and no client is served.
- Clients: runningboardd worker in `-[RBBundlePropertiesLSProvider init]` ->
  `+[LSApplicationProxy applicationProxyForBundleType:identifier:...]`
  -> `_LSContextInit` -> `LSCopyServerStore` ->
  `___LAUNCH_SERVICES_IS_RESEEDING_ITS_DATABASE_AND_MAY_BLOCK__` -> sync
  NSXPC (waiting on lsd). SpringBoard's LSContextInit wait is the same.
- After ~30 min of LS wait SpringBoard aborts: `SWEET EXIT: pid 26 ...
  SpringBoard rv 0x6 code 0 sig 6` + `CRASH SpringBoard ... reason ns 2
  code 0x6`, then launchd relaunches it (pid 228, sampled at 2700 s, again
  in LSContextInit). The framebuffer goes black around then (logo window
  gone) and only kernel kprintf text remains (embedded fb.png confirms).
- launchd is *not* blocking the user-session query: its sampled threads are
  an idle dispatch mach workloop, a sigsuspend thread and a `sync` call.
  usermanagerd is the usersession backend; its early boot task printed
  `UMD_INIT: Unable to Obtained foreground, curFG:502, nextID:-1`,
  `Regular mode Setup for user:501 ... CurrentsessionID:-1`,
  `UMD_INIT: FAILED to Set Foreground ID + multiuser in commpage successfully`.
  The daemon instance (pid 86) is sampled in run 39521354834.
- Workflow now embeds `fb.png` base64 (artifacts still quota-blocked; the
  b64 is the only way to see the screen) and counts `/Applications` +
  app/plugin/daemon/group containers after the run.

**Hypothesis:** a boot-order cycle. lsd's first-boot database work needs the
foreground user session; the foreground session is established by the UI
path (usermanagerd/runningboardd/SpringBoard); runningboardd and SpringBoard
cannot get past LaunchServices init because lsd is still reseeding. On a real
device the foreground session exists before lsd asks; here the early
usermanagerd setup failed to set it, so nobody can progress.

**Next:** read usermanagerd's sampled stack from run 39521354834. If it is
stuck in its own init/XPC, find what it waits for; if it is idle/healthy,
then the `xpc_user_sessions` request is being dropped and the fix is to
establish the foreground session before lsd's `restoreInactiveInstalls`
(e.g. make the early `Set Foreground ID` succeed, or start the foreground
session setup earlier). Long-run smoke inputs are now `secs`/`snap_every`.

### >>> UPDATE 2026-10-20 - SPRINGBOARD DRAWS THE APPLE BOOT SCREEN; virtio self-test clean; no HFS corruption in run 39399391323 <<<

**Commits:** `4d13023` (0082: data-desc direction flags per request - WRITE
only on device-readable-in data descriptors; `sweetvio_test` boot-arg
self-test; smoke cmdline adds `sweetvio_test=1 sweetfb_noconsole=1`),
`70d6050` (harness: qemu-sweet no longer fails on undecodable GUI frames;
workflow gates on `status != panic` + sweetlog milestones instead of fb.txt
text). Kernel build 39398799696 green; rootfs run 39399391323 (commit
4d13023), rerun 39404258481 (commit 70d6050).

**Run 39399391323 findings (sweetlog.txt 1989 lines, rootfs-logs11/):**
- `SWEET VIO TEST: level 1: 20 checks, 0 failures` - 5 offsets (1 MiB,
  32 MiB, 2 GiB, capacity/2, capacity-256 sectors) x 4 chunk sizes
  (512/4096/8192/16384 B), whole-vs-pieces reads identical. Block-read
  path clean at init.
- **No `hfs_swap_BTNode` / `BlockMarkFreeInternal` lines at all.** Every
  journaled run and the earlier unjournaled run had catalog corruption;
  the write-desc direction fix is the prime suspect (data desc had
  `VRING_DESC_F_WRITE` on write requests - spec violation). Not "fixed"
  until 1-2 more clean runs.
- Boot reached full 300 s: hfs mounted, launchd stages, SpringBoard exec
  (line 682), daemons incl. fairplayd.H2/bluetoothd/medialibraryd exec.
- **fb.png = the real iOS boot screen (white Apple logo on black,
  1125x2436)** - first user-visible Apple UI pixels from real userland.
  `sweetfb_noconsole=1` works: console stops drawing once the GUI
  presents; all boot text comes from the sweetlog ring now.
- Exit 3 in that run was only the fb-text decoder counting GUI pixels as
  unknown glyphs (`incomplete_decode`); boot was fine. Fixed in 70d6050.

**fsck-after on that run reports metadata inconsistency** (hard link
count, volume bitmap orphaned/under-allocated blocks, file/dir/free-block
counts, volume header). Expected after SIGKILLing QEMU on an **unjournaled**
volume - boot writes are not flushed. Decide: re-enable the journal
(`-j` in mkiosroot) now that the corruption suspect changed, and/or add a
graceful QMP shutdown + sync before kill. fsck-after is informational
(not a gate).

**Next moves:** (1) confirm run 39404258481 passes the new gates;
(2) 1-2 more runs to confirm corruption is gone; if yes re-enable the HFS
journal and re-verify; (3) sweetvio_test=2 on a scratch disk for write
path; (4) screenshots of SpringBoard past the logo (lock screen depends on
remaining daemons); (5) PHASES P1: 0084 ramfb/AppleCLCD, 0085 virtio-input,
0086 virtio-net.

### >>> UPDATE 2026-10-19 (night 2) - QEMU iOS USERLAND BOOTS: daemons run, CI green gate fixed <<<


**CI run 39338180589 (commit e6148c0): 300 s smoke with `no_panic_observed`,
real iOS daemons executing.** Two bugs fixed on the way:

1. **virtio chain-wrap deadlock (patch 0082, commit d5be4e8).** The timeout
   dump `avail 86 used 85 ... desc .../1/256` showed the exact cause:
   `base = (req_count*3) % 256` reached **255** on request 85, so the chain
   needed `desc[256]` - outside the ring. QEMU fails that chain and moves
   the device to needs-reset; every later request (even valid) times out
   and `used` stays frozen. Fix: only whole 3-desc chains fit (256%3 != 0)
   - `base = (req_count % (VRING_SIZE/3)) * 3`. The retry/re-notify +
   ring-state dump added in e4ab446 stays (prints only on real failure).
   The init fixture loop is bounded to full chains too (it used to write
   desc[256] into the avail ring page).
2. **launchd_cache_loader AMFI wall (commit e6148c0).** After ignition
   fixed, `launchd_cache_loader` aborted with `Unable to find AMFI`
   (namespace 7 subcode 1) - it IOServiceMatches AppleMobileFileIntegrity
   and trusts the launchd.plist cdhash through it. Our kernel has no AMFI
   IOService (open-source xnu only). The boot-arg **`launchd_unsecure_cache=1`**
   (parsed with strtoul base 10 - must be a plain number, a path parses as
   0 = off; documented in the phone bring-up section line ~264) skips it.

**Verified boot state (fb.txt/fb.png, run 39338180589):** ignition stage 1
dylib_cache discovery finds the shared cache ("dyld_cache" loaded), launchd
runs its boot tasks (auearlyboot, tzinit, prng_seedctl,
launchd_cache_loader OK with unsecure cache), then **execs real daemons:
securityd, installcoordinationd, softwareupdated, fairplayd.H2,
magicswitchd, ManagedSettingsAgent, coresymbolicationd; SWEET AKS answers
securityd**; no panic for the full 300 s. The CI "failure" was the stale
pass gate (`grep 'hfs: mounted'` - the persistent-console ring buffer only
keeps the log tail); gate now: `grep '"no_panic_observed"' result.json`.

Boot cmdline now: `rd=vroot0 debug=0xc serial=3 cpus=1 keepsyms=1
unentitled_ios_sim_launch ignition_level=1 launchd_unsecure_cache=1
-enable_kprintf_spam -noprogress wdt=-1`.

**Next walls (visible in the log):**
- `hfs_swap_BTNode: offset #0 invalid (0x0000) (blockSize 0x2000 numRecords 0)`
  on catalog nodes 19715-19726 (fileID=4), repeated, then
  `hfs_mark_inconsistent` -> fsck forced next mount. Node content reads as
  all-zero. Suspect: some 8 KB node reads return zeros (driver read path?
  mkiosroot wrote sparse/zero B-tree nodes?). Driver reads >512 B now work
  (dyld cache/16 KB reads fine), so check the image content first (hfsplus
  fsck on the Linux side) before blaming 0082.
- `installcoordinat` SIGABRT: `Failed to fetch system container URL:
  IXErrorDomain Code=1` - likely /private/var/containers or
  MobileContainerManager data missing in the single-volume image; "Too
  many corpses being created" (launchd throttling) follows.
- `SWEET AKS: securityd sel 10 ... -> 0xe00002c7` - stub AppleKeyStore
  doesn't implement that selector yet (was fine for launchd; may matter for
  install/SpringBoard).

After those: SpringBoard pixels (PHASES.md), then the window/touch bridge.

### UPDATE 2026-10-19 (late night) - CI `rootfs` workflow: Apple launchd EXECUTES in QEMU <<<

**Patch 0082 + the new `rootfs` workflow (CI run 39326701759) boots the
REAL iOS 16.7.2 userland under QEMU up to Apple launchd running as PID 1.**
Workflow `.github/workflows/rootfs.yml` (workflow_dispatch): free the root
disk (Android SDK/dotnet/GHC recipe), apt hfsprogs+qemu+llvm, build
**sgan81/apfs-fuse pinned 66b86bd** (Alpine's pin), `modprobe hfsplus`
(the azure kernel ships it in `linux-modules-extra-$(uname -r)`), download
the iPhone10,3 / 20H392 IPSW with blacktop `ipsw`, pick the dmgs from
BuildManifest by printing manifest keys first (in practice: `OS`,
`Cryptex1,SystemOS`, `Cryptex1,AppOS` - never assume the key names),
`mkiosroot.sh` 15G, `sweet-root-tweaks.py`, fetch the latest `xnu-kernel`
artifact (gh run download), smoke-boot 300 s with `--disk`. Big files
live on /mnt/heavy when /mnt has >= 20 GB (runner images vary; /home is
tiny - the job crashed twice on it).

**Boot result:** `SWEET VIO` -> `hfs: mounted iOSRoot on device b(1, 0)`
-> launchd's own libignition ran (stage count 7, "hello from launchd.1"),
"mounting preboot" -> `ignite() returned 25`, PID 1 exits, kernel panics
(initproc died). Execution works: no exec-time CS kill after adding
`unentitled_ios_sim_launch` to the boot cmdline (macOS-kernel
`kern_exec.c:7394` blocks iOS binaries with EXEC_EXIT_REASON_WRONG_PLATFORM
unless that boot-arg or the no-sandbox entitlement; patch 0035 does not
cover it - keep the arg in every mkpayload cmdline from now on).

Remaining two failures:
1. **libignition preboot mount fails (errno 25)**: "failed to lookup
   preboot: 25" -> "ignition boot failed: 25". The mkiosroot image has
   /private/preboot/Cryptexes/{OS,App} INSIDE the single volume; libignition
   wants a separate preboot volume. Either put the cryptex contents at
   /System/Cryptexes directly as well, or make the QEMU disk partitioned
   with preboot as its own HFS+ volume - investigate against libignition
   in the SystemOS cryptex dyld cache.
2. **Sporadic `SWEET VIO: request timeout`** under load (16 KB read,
   sector 18672856) -> "dyld cache '(null)' not loaded" ->
   vm_shared_region_start_address() failed. The driver poll timeout is
   500 ms (recovered driver vio_request). QEMU handles 512 B reads fine;
   the timeouts appear with 16 KB reads. Weak leads: used-elem wrap, or
   QEMU still disabled the device once earlier in that boot. Next:
   bump/freeze the poll handling; if reproducible, leave the guest QMP
   open and dump the virtio state at the timeout.

Artifacts (7-day retention): `ios-rootfs` 6.1 GB (run 39326701759) and
`stage-logs` (fb.txt/png, qemu.log, payload.bin, sweet-qemu.adt). The CI
runner pulls/provisions all image tooling itself: the WSL route is no
longer needed for image work (Windows WSL install stayed broken: DISM
enables fail with CBS 1465; both features remain Disabled, no pending
state - safe to walk away and reuse CI instead).

### UPDATE 2026-10-19 (evening) - Phase 1 kernel driver DONE: virtio-blk root on QEMU <<<

**Patch 0082 = working virtio-blk root disk on QEMU, completely wired into
the pipeline.** CI run 39308734548 (success). Boot with `rd=vroot0`:
the driver reads the `/sweet-virtio` ADT node (whole virtio-mmio window at
0x0a000000/0x20000 - mkadt --qemu emits it), scans all 32 transports for
magic/version2/deviceId=2 and finds QEMU's `virtio-blk-device` at
**transport 31 (0x0a003e00; QEMU places cmdline devices on the LAST free
bus - never assume slot 0)**, negotiates VIRTIO_F_VERSION_1, runs a split
vring in one 0x404000 contiguous DMA allocation (kmem_alloc_contig,
KMA_ZERO|KMA_PERMANENT, pmap_find_phys/ptoa for the bus addresses), and
issues one-at-a-time 3-descriptor blk requests (16 B header, 512 B/granule
bounce data, 1 B status - all three descriptors fully written per request:
the status desc used to inherit len 0 from the zeroed page, which QEMU
rejects with "zero sized buffers are not allowed" and then disables the
device - that was the one real bug). Polls the used ring with a timeout,
bounce-copies, CleanPoC_/FlushPoC_DcacheRegion around DMA (VA-based; no
invalidate_dcache64 on arm64). Boot log shows `BSD root: vroot0, major 1,
minor 0` and hfs_mountfs reading real sectors off the disk (test disk was
empty -> "unknown Volume Signature: 0" and the mount loop keeps retrying;
no panic). **Block reads + the complete root-device plumbing are proven.**

Next action: a real HFS+ root image. Build `mkiosroot.sh` output on CI
(the workflow already runs on macOS; mkiosroot needs the 16.7 IPSW which
stays out of git) or WSL2 hfsprogs (below), then boot the QEMU disk and
get to the mount prompt. After that, the pivot to iOS 18.2 userland
continues (see the 2026-10-19 afternoon note).

**Hard-won CI/process facts (do not relearn):**
- blacktop build.sh applies patches with `cd ${WORK_DIR}/xnu` + `git apply`
  from INSIDE the xnu tree: patch paths must be `a/bsd/...` without the
  `xnu/` prefix (every existing patch follows this).
- The per-file diff for large added files triggers whitespace warnings on
  `git apply`; harmless.
- IOFindBSDRoot SWEET branches panic on driver error (0028 convention);
  see fb.txt on failures.
- QEMU `-nodefaults` required for the disk run (default NIC would take
  transport 0; irrelevant now that the driver scans, but keep it).

**Windows pending reboot:** WSL2 install (`wsl --install -d Ubuntu
--no-launch --web-download`) started; VirtualMachinePlatform enable needs a
machine reboot to finish (`wsl -l -v` prints usage until then). After the
reboot: apfs-fuse + hfsprogs for the iOS 18.2 image assembly - the decrypted
APFS OS volume sits at `research/ipsw-d64/aea/092-08971-209.dmg` (4.19 GB),
the cryptex `092-10052-200.dmg.aea` is still encrypted (get the key with
`ipsw fw aea -k <AEA>`, decrypt with `--key-val`).

### UPDATE 2026-10-19 (read first) - Windows pivot fork <<<

**New goal: iOS dev environment on Windows** (QEMU-run XNU+userland, Windows build
toolchain, `simctl`-like bridge). Full phase plan in `PHASES.md` (fork root).
Non-goals permanent: SEP/Face ID, Apple-server activation, Apple App Store
purchases. Substitute later: local "Sweet App Store" catalog.

- Fork: `super-xl/ios-sweet` (Actions enabled via `PUT /actions/permissions`
  after workflow_dispatch 404'd on the fresh fork; workflows list was empty
  until that enable). Local clone `C:\mm\ios-sweet`: upstream=dipa-studio,
  origin=fork.
- **Baseline kernel build dispatched: run 39274838234** (workflow_dispatch on
  main; purpose: verify fork CI + first artifact + build log for
  `tools/xnu-cc.py` single-file checks).
- Local Windows loop ready: gh 2.102.0, Python 3.11.3, QEMU 11.1 at
  `C:\Program Files\QEMU` (qemu-system-aarch64.exe). qemu-sweet.py uses AF_UNIX
  QMP sockets -> may need a TCP fallback on Windows (test with the first
  artifact).
- **FULL LOCAL WINDOWS QEMU LOOP WORKS (2026-10-19):** fork CI baseline
  `kernel.development.sweet` (run 39274838234, 7m43s, artifact `xnu-kernel`)
  downloaded to `xnu/out-0081/`; `mkadt --qemu` + `mkpayload` +
  `qemu-sweet.py` (Windows QMP-TCP adaptation) boot it panic-free:
  `qemu-0081/result.json` = `no_panic_observed`, `fb.txt` shows the full
  boot through `SWEET FB: AppleCLCD ... presented as 1125x2436` + zone_init +
  ATM. Note: `kernel.development.sweet.link` is a directory (dSYM skeleton
  without DWARF); `--kernel` must point at `kernel.development.sweet`
  (its symbol table has `_iso_font`). QEMU 11.1 + LLVM 22 installed on
  Windows; use `$env:Path` prepend. Next action: Phase 1 patch 0082
  (virtio-mmio transport) — see `PHASES.md`.

### UPDATE 2026-10-18 (phone state summary)

**STATE at end of 2026-10-18 (evening):**
- On the phone: userdata = **image v15** (`/run/media/dipa/android/ios-sweet-ipsw/ios16-root-20H392-v15.img/.simg`; = v14 + `/private/var/preferences/SystemConfiguration/preferences.plist` with one network service "USB Ethernet": Interface DeviceName ue0 Type Ethernet, IPv4 Manual 192.168.7.2/24 router 192.168.7.1, DNS 1.1.1.1 8.8.8.8, set "Automatic" as CurrentSet). Fallback image v14 (v12/v13 deleted).
- Kernels: **0078** = all 8 cores (`cpus=8`, cpu6/7 = A76, homogeneous SMP; mkadt now emits 8 CPU nodes; ADT `shim/out/sweet-0078hi.adt`); **0079** = display off/on via IOMFB selector 12 kern_RequestPowerChange(state) (fade over 6 vsyncs, then black; verified: power button gives "SWEET FB: display off/on"); **0080** = `SWEET NET: <proc> route add/delete/change ...` and `... add/delete address ...` trace (built, `shim/out/shim-boot-0080s.img`, NOT booted yet).
- **Internet over USB: not working yet.** Host side is ready (temporary iptables: FORWARD accept for 192.168.7.0/24 + MASQUERADE, comment "ios-sweet"; lost on host reboot). With v15 the phone sent no DNS and no outbound traffic (only mDNS/ARP) -> configd probably did not apply the service (or did, without default route/DNS). Next: boot 0080s on v15, watch `SWEET NET` lines (does configd add 192.168.7.2 / default route on ue0?). If configd ignores ue0 (not an IOKit IONetworkInterface; configd 1241.140.6 source in `research/configd-1241`, SCNetworkInterface createInterface needs IONetworkInterface -> controller (IOMACAddress, SelfNamed) -> bus), add IOKit stand-ins and/or rename the ifnet to en*.
- Live log listener (`nc -ukl 5140`) may still be running, writing `logs/live-0078s.txt`.

**LIVE LOG over USB (0077, boot 0077s): no more recovery round-trips.** Boot an image with `sweetusb=2`, run `tools/sweet-usbnet.sh logs/live-NAME.txt` on the PC: it waits for the phone's CDC-ECM interface, sets 192.168.7.1/24 (sudo) and prints/saves the kernel console the phone streams every 100 ms as UDP to 192.168.7.1:5140 (starts with the last 64 KiB). `ping 192.168.7.2` checks the link. Current image: `shim/out/shim-boot-0077s.img` (kernel 0077, ADT sweet-0069hi, cpus=6, sweetfb_noconsole=1, sweetfb_hz=30, sweetusb=2). The recovery pull (`tools/sweet-log-pull.sh`) is still the way after a panic/hang before USB comes up.

**🎉 USB networking works (boot 0076s, 18:24 local): `ping 192.168.7.2` from the PC answers in ~1 ms, 0 % loss (200-packet burst, 1500-byte frames, 512/1024-byte frames).** 0075: CDC-ECM function (bulk 0x81/0x01, interrupt 0x82 NETWORK_CONNECTION; host MAC 02:00:5e:77:ee:01) + kernel ethernet ifnet `ue0` (legacy output, header strip like if_fake) with 192.168.7.2/24 set from the kernel (proto_plumb + SIOCAIFADDR on an in-kernel socket). 0076: received frames into one cluster mbuf (mbuf_allocpacket gave a first mbuf of length 0 -> panic "Failed mbuf validity check: len -14"). Host side (Linux cdc_ether, interface `enp0s20f0u3u1`): `nmcli dev set IF managed no; sudo ip addr add 192.168.7.1/24 dev IF; sudo ip link set IF up`. Boot image `shim/out/shim-boot-0076s.img` (`sweetusb=2`). iOS itself does not see ue0 yet (configd needs an IONetworkInterface in IOKit).

**USB device mode works (boot 0074s, 17:45 local): the host enumerates the phone at high speed as `1209:0001 ios-sweet "Sweet iOS (USB bring-up)"`.** 0072 read-only probe: ABL leaves the USB30_PRIM GDSC and all 7 USB clocks on, DWC3 v3.20a (GSNPSID 0x5533320a) in device mode (GCTL 0x00112000), halted (DCTL RUN_STOP 0, DSTS 0x00d3de04), event buffer still at ABL's 0xfdfc8000, QUSB2 PHY alive. 0073 (`sweetusb=2`): DCTL soft reset, own event buffer (polled, interrupt masked), ep0 DEPSTARTCFG/SETEPCONFIG/SETTRANSFRESOURCE, setup TRB, RUN_STOP; control-transfer state machine as Linux ep0.c; descriptors: vendor class, no data endpoints. It ran but no event came: **0074** forces the VBUS session in the Qualcomm wrapper (QSCRATCH 0xa6f8800: HS_PHY_CTRL |= UTMI_OTG_VBUS_VALID(20)|SW_SESSVLD_SEL(28), SS_PHY_CTRL |= LANE0_PWR_PRESENT(24), as Linux dwc3_qcom_vbus_override_enable) -> connect + enumeration. Image `shim/out/shim-boot-0074s.img`. Black Phone app: main thread waits in -[VMVoicemailManager fetchAccounts] (sync XPC; voicemail needs the modem).

**Navigation works (boot 0071s on v14, log `logs/boot-0071s.txt`):** swipe up from the bottom edge returns to the home screen; app switcher works. Two fixes: **0070** pid_hibernate (syscall 435 was nosys on the macOS config -> SIGSYS killed SpringBoard in -[SBToAppsWorkspaceTransaction _didComplete] when an app left the foreground; the only CONFIG_EMBEDDED-only entry in syscalls.master); **0071** touches starting within 48 px of an edge carry kIOHIDDigitizerEventFromEdgeTip (UIKit `_UIEventHIDTouchEdgeTypeForHIDEvent` reads the digitizer EventMask 0xb0007 bits 0x800/0x1000/0x2000/0x40000). Diagnosed, not fixed: Settings (Preferences) SIGTRAP in PodcastsUI func_1cdc47c58: force-unwrap of `URL.volumeTotalCapacity` (nil on our HFS+ root). Phone/Photos/Messages show black (MobilePhone launches, no crash) - next: stack samples via boot-arg `sweetsample=MobilePhone,MobileSlideShow,MobileSMS,SpringBoard` (image `shim/out/shim-boot-0071s.img`).

**🎉🎉 MILESTONE 2026-10-18 ~15:30 local: iOS 16.7 SPRINGBOARD HOME SCREEN ON THE PHONE** (boot `shim/out/shim-boot-0069s.img` = kernel 0069 + ADT `shim/out/sweet-0069hi.adt`, image **v14**; log `logs/boot-0069s-v14-HOMESCREEN.txt`). Home screen with a few apps, Settings opens, Control Center / lock screen / notification center work, touch + buttons work, 6 A55 cores (`cpus=6`), `sweetfb_noconsole=1 sweetfb_hz=30`. Known issue: cannot leave Settings (home gesture / AssistiveTouch home do nothing) - to investigate.
What it took today (in order): 0058 HID services (Apple IOHIDFamily-1915 user client), 0059 iPhone X identity (hw.product etc.), 0060 SPMI keys + GENI touch, 0061 1125x2436 presented display, 0062 RPMh L11C touch power + IOPMPowerSource battery, 0063 GENI FIFO packing (Goodix GT9896), 0064 PRIV_WORK_INTERVAL grant (SpringBoard "Failed to create work interval"), 0065 SMP via PSCI (6 A55), 0066 crash map regions, 0067 console mute without cons_ops write, 0068 IOSurface lookup of an already-mapped surface returns base -1 (backboardd snapshot crash), 0069 UFS log flush 10 s. Image v13: CommCenter removed from launchd.plist, BKNoWatchdogs. **Image v14** = v13 + Setup skipped (`/var/mobile/Library/Preferences/com.apple.purplebuddy.plist` SetupDone/SetupFinishedAllSteps true, SetupVersion 11, daemonizeNeedsToRun false; purplebuddy.notbackedup mini-buddy flags false; managedconfiguration.notbackedup LockdownActivationIndicatesCloudConfigurationAvailable false; springboard MCForceShowCloudConfigurationUI false) + mobileactivationd data ark seeded (`/private/var/containers/Data/System/D90C94C4-F94E-4FCF-8A28-A93BE3846D8E/Library/internal/data_ark.plist`, -ActivationState Activated etc.) + MediaToolbox D22/D221/Default SubServerConfiguration StartRecorderServer=false (mediaserverd crash loop: portrait-filter prewarm called NULL GL). **Activation:** ADT /chosen certificate-production-status 0, effective-production-status-ap 0, certificate-security-mode 1, effective-security-mode-sep 1 -> mobileactivationd's native Hactivation branch (Codex `codex/activation/report.md`; alternative 4-byte daemon patch documented there). Fallback image v13; v12 deleted.

**🎉 TOUCH WORKS (boot 0063u on image v13, 2026-10-18 ~13:15 local):** tapping (i) on Setup's Hello opens the device-info sheet; swipe-up is recognised (spinner, then back to Hello - under investigation). Chain: RPMh L11C vote (0062, `bsd/dev/sweet_rpmh.c`) -> GT9896 @0x5d on GENI SE7 (0063 fixed FIFO packing: register address went out byte-swapped) -> sweet_hid_touch -> SweetHIDTouch -> backboardd. Battery icon OK (0062 SweetBattery IOPMPowerSource, static 100 %). **Image v13** (= v12 + CommCenter jobs removed from launchd.plist + `BKNoWatchdogs`=true and `FBLaunchWatchdogExceptions{com.apple.purplebuddy:100}` in /var/mobile/Library/Preferences/com.apple.springboard.plist): Setup no longer killed by the scene-create watchdog (it blocked in CoreTelephony getSubscriptionInfo -> CommCenter, Codex `codex/setup/report.md`; that report also lists how to skip Setup: SetupDone/SetupFinishedAllSteps/SetupVersion=11 in com.apple.purplebuddy.plist + activation check). v9 deleted, fallback = v12. Input latency ~1 min with 1 CPU -> Codex task 11 = SMP via PSCI (`codex/smp/`).

**INPUT WORKS (boot 0060u on a freshly flashed v12, log `logs/boot-0060u.txt`):** power, volume up, volume down reach iOS (PMIC -> sweet_keys.c -> SweetHIDButtons -> backboardd). Power locks/unlocks (screen "off" shows the kernel console because the panel never really turns off). **Device identity fixed: iPhone X** (home indicator, Face-ID-style Setup). Earlier test (0059u, `sweethidtest=15` fake Home presses) advanced Setup from Hello to the language list.
- **0058** HID: `iokit/Kernel/arm/hid/`: IOHIDEventServiceUserClient + IOHIDEventServiceQueue + IOHIDEvent compiled UNCHANGED from Apple IOHIDFamily-1915.140.3 (= exact version of the iOS 16.7 IOHIDLib, clone in `research/iohid-1915`) over our minimal IOHIDEventService (SweetHID.cpp: SweetHIDButtons consumer page 0x0C power 0x30 / vol 0xE9/0xEA / menu 0x40; SweetHIDTouch digitizer collections). C hooks `sweet_hid_key(key, down)` (0 power, 1 vol+, 2 vol-, 3 home) and `sweet_hid_touch(finger, down, x, y)`. HID logs go to IOLog. Boot-arg `sweethidtest=N` = fake Home press every N s.
- **0059** identity: hw.machine/hw.model/hw.target/hw.product from the ADT (macOS-config kernel used to answer "iPad8,6"/"Redmi Note 10 Pro"). mkadt: root compatible `D22AP|iPhone10,3|xiaomi,sweet|...`, model iPhone10,3, target-type D22, `/product` copied from the real D22AP device tree (`research/ipsw-x/d22ap.adt`, extracted from the IPSW, NOT in git), `/buttons home-button-type 2`. Codex report `codex/mg/report.md`: MG ProductType = sysctl **hw.product** (unrecognized -> iPod), HWModelStr = hw.target, HomeButtonType = `/buttons/home-button-type`; disk cache `/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist` (keyed by build + UUID only -> stale iPod answers survived; reflashed clean v12 to clear it).
- **0060** drivers by Codex (`codex/input/hw-report.md`): `bsd/dev/sweet_keys.c` (SPMI arbiter v5 observer reads, PON 0x810 bits KPDPWR/RESIN SID0, PM6150L GPIO2 SID4 0xc110; works), `bsd/dev/sweet_touch.c` (GENI SE7 I2C @0xa84000, starts 45 s after boot). Touch result: SE7 fw ok (proto 3) but **0x5d and 0x38 both time out -> touch IC unpowered** (L11C LDO needs an RPMh vote). Codex task 8 = RPMh client (`codex/rpmh/`), task 7 = battery (`codex/battery/`).
- **0061** (CI 39117078444): red status bar "rdar:45025538" = UIKit "No status bar visual provider for screen" (360x800 pt is no real iPhone). AppleCLCD now presents **1125x2436** (iPhone X) and shows the centered 1080x2400; touch mapped the same; ADT canvas 1125x2436. `sweetfb_native=1` reverts.
- Images: `shim/out/shim-boot-0060b.img` (0060 + /buttons ADT `sweet-0060hi.adt`). Next: 0061 image with ADT from current mkadt.

### >>> HANDOFF 2026-10-17 late (read this first) <<<

**STATE: iOS 16.7 Setup.app "Hello" screen is ON THE PHONE** (boot `shim/out/shim-boot-0057u.img` on image v12). Photo `/run/media/dipa/android/ios-sweet-work/MILESTONE-setup-hello-2026-10-17.jpg`. SpringBoard + backboardd + Setup run; nothing crashes in the GUI path. Remaining crash/relaunch loops: installcoordinationd (should be fixed by 0057, unverified), mediaserverd (VirtualAudio removed in v12, unverified), mobileactivationd (~100/boot, not analysed), bluetoothd + fairplayd.H2 relaunch constantly (no hardware).

**What is on the phone now:** userdata = image **v12** (`/run/media/dipa/android/ios-sweet-ipsw/ios16-root-20H392-v12.img` + `.simg` + `.sha256`; v9 kept as fallback, v8/v10/v11 deleted or superseded). Kernel **0057** (`xnu/out-0057`, CI `39067532732`). ADT **`shim/out/sweet-0057hi.adt`** (QEMU twin `research/q0057-hi.adt`). Boot image **`shim/out/shim-boot-0057u.img`**. Boot args: `debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam -noprogress rd=ufsroot0 unentitled_ios_sim_launch=1 ignition_level=1 wdt_test=no_user_checkin ufsrw=1 rootrw=1 launchd_unsecure_cache=1 wdt=-1`.

**Build a phone image** (kernel K, ADT A): `python3 tools/mkpayload.py $K $A shim/out/payload-X.bin --cmdline "$B" && (cd shim && ./build.sh ../shim/out/payload-X.bin && cp out/shim-boot.img out/shim-boot-X.img)` then check `python3 tools/unpack_bootv2.py shim/out/shim-boot-X.img shim/out/check-X && cmp shim/out/check-X/ramdisk shim/out/payload-X.bin`. QEMU smoke test: `python3 tools/mkpayload.py $K research/q0057-hi.adt $S/csq/payloadX.bin --ramdisk $S/csq/root-fork.img --cmdline "debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam -noprogress rd=md0"` + `PATH=~/swift/usr/bin:$PATH python3 tools/qemu-sweet.py ... --secs 40 --kernel $K --fail-on-panic` (S = scratchpad; root-fork.img lives in the session scratchpad csq/ dir and may be gone in a new session).

**Kernel workflow:** edit `research/bt28/xnu/...` (keep the pre-edit copy in `research/preNNNN/`), syntax check `python3 tools/xnu-cc.py research/run28.log research/bt28 <file>`, make `xnu/patches/NNNN-*.patch` with `diff -u pre bt28 | sed` path rewrite, add new/changed files to `research/check-patch-order.py` list, run it (must say applied + MATCH), commit + push -> GitHub Actions `xnu` builds (~8 min) -> `gh run download <id> -R dipa-studio/ios-sweet -n xnu-kernel -D xnu/out-NNNN`. **Repo is PUBLIC since 2026-10-17** (private macOS runner minutes ran out: "recent account payments have failed"); public = free runners. Commit trailer: only `Co-Authored-By: dipa-studio <183933817+dipa-studio@users.noreply.github.com>`.

**Phone workflow (user does buttons, Claude runs commands):**
- Boot test kernel: phone in fastboot -> `fastboot boot shim/out/shim-boot-X.img`. NEVER `fastboot getvar`.
- **Read logs WITHOUT filming:** after a test the user holds Power+VolDown -> fastboot -> `fastboot boot recovery/recovery.img` (OrangeFox, temp) -> wait for `adb shell true` -> `tools/sweet-log-pull.sh /run/media/dipa/android/ios-sweet-work/logs/<name>.txt` (reads the 4 MiB console ring the kernel keeps in the last 1025 blocks of userdata; patch 0047). Then `adb reboot bootloader` brings the phone back to fastboot without the user.
- **Flash a root image:** `fastboot flash -S 512M userdata <img>.simg` (7 min, 25 chunks). After a big flash the Xiaomi ABL fastboot hangs: next `fastboot boot` stalls at "Sending" -> the USER must re-enter fastboot by hand (Power+VolDown). Do not retry commands against the hung ABL. A flash right after `adb reboot bootloader` once failed on chunk 1 (USB protocol error): just retry. User must NOT unplug during flash (once interrupted at 25/25 -> reflash).
- **Edit the phone root without reflashing (same-length only):** find the file's raw offset in the local image (it is one extent; search the image for its first 4 KiB), compare with `adb exec-out dd if=/dev/block/sda34 ...`, then `adb push` changed 4 KiB blocks and `dd of=/dev/block/sda34 seek=... conv=notrunc,fsync`, read back. Recovery kernel has no hfsplus.
- **Pull the whole phone root** (12 min): `adb exec-out "dd if=/dev/block/sda34 bs=1048576 count=16384" > img`; mount ro with udisksctl or `sudo mount -t hfsplus -o loop,ro`. To write into a pulled image: `sudo fsck.hfsplus -fy` first (volume is never cleanly unmounted -> Linux mounts ro even with -o force), then `sudo mount -t hfsplus -o loop,force`.
- Making images: copy latest img with `cp --sparse=always`, mount rw with force, change, `sync; umount`, `sha256sum`, `img2simg`. Keep only the latest image + one fallback on the SSD (/home is ~98% full; big work files live in `/run/media/dipa/android/ios-sweet-work/`, old kernels/images archived in `.../ios-sweet-work/archive/`).

**Diagnostics built into the kernel (all SWEET-only):** persistent console log (0047, boot-arg sweetlog=0 off; flush every ~1 s); `|name| text` copies of /dev/null writes for processes in `sweetnull` (default backboardd,SpringBoard; 0048); `IOK name:` IOKit lookup/open trace for `sweetiolog` (default backboardd,SpringBoard; 0049/0054, 400 lines max); `SWEET Sandbox: proc op N` (0050); `STR ...` heap text dump on SIGABRT/SIGTRAP for `sweetscan` (default backboardd,SpringBoard; 0051/0053) - this is how NSException/BSAssert reasons were found; `SMP name tN pc .. bt ..` user stack sampler for `sweetsample` (default SpringBoard,backboardd; first at 90 s then every 120 s, 40 samples, 16 frames; 0054/0055); `SWEET FB: N swaps` every 1000 swaps; `CRASH name ...` crash reports (0043/0044). Symbolicate cache addresses with `ipsw dyld a2s research/dsc/dyld_shared_cache_arm64 <addr - slide>`; main-binary addresses: addr - mh + 0x100000000.

**Patches added today (0046-0057, all CI-built):** 0046 IOSurface (IOCoreSurfaceRoot) + IOMobileFramebuffer (AppleCLCD on /arm-io/disp0) + arm-io nubs; 0047 persistent log; 0048 /dev/null tee; 0049 IOKit trace; 0050 permissive "Sandbox" MAC policy; 0051/0053 heap text on crash; 0052 RENAME_SWAP via exchangedata on HFS; 0054/0055 sampler, swap counter, AKS selectors 35 (extended device state = 17) and 101; 0056 panel copy from the vsync timer at 10 Hz (sweetfb_hz) instead of every swap; 0057 no config_ext_resolver (ACL group entries resolve without memberd). ADT (tools/mkadt.py): /arm-io/disp0, /chosen/display-scale 3, /chosen/unique-chip-id (synthetic 0x5357454554000001) + chip-id 0x8015 -> IOPlatformUUID A9683613-3704-53F2-95D0-98A8FB574E78. Image v9-v12: /private/var/containers/{Bundle,Data/System,Shared/SystemGroup,Temp}; launchd.plist StandardOut/ErrorPath renamed to ...PatX (pointing jobs at /dev/console stops them launching: EACCES); v12: LastSystemVersion=20H392 in plain /var/mobile/Library/Preferences/com.apple.migration.plist (stops the 1-hour data migration that ran every boot), VirtualAudio.plugin moved to /Library/Audio/Plug-Ins/HAL.disabled/.

**Codex helper** (`codex exec --skip-git-repo-check -m gpt-6.1-sol -c model_reasoning_effort=high -s workspace-write -C /run/media/dipa/android/ios-sweet-work/codex -o OUT "$(cat task.md)" < /dev/null`, run detached with setsid nohup; config already defaults to gpt-6.1-sol high). Reports in `/run/media/dipa/android/ios-sweet-work/codex/`: mediaserverd-report.md, installcoordinationd-report.md (-> 0057), ufs-performance.md (ranked UFS speed plan), **ufs/0058-sweet-ufs-faster.patch** (READY, not yet applied: ufslogsecs default 10 s log flush batching, optional ufscache=1 directional cache ops, optional ufswait=1 spin-then-sleep; syntax-checked, host-stub verified; see ufs/README.md). Apply it as patch 0058 after review.

**Claude safety-classifier note:** several messages about QuartzCore renderer selection / writing an HFS reader tool were cut off by an automatic classifier (false positives, user agrees). Keep those topics short or let them be; they are not blockers now (rendering already works).

**NEXT STEPS (in order):**
1. **Input** (Setup stuck on Hello): touch + power + volume as IOHIDEventService/IOHIDDevice services backboardd matches (log shows backboardd matching IOHIDDevice with DeviceUsagePairs and IOService with HIDServiceSupport=true). Phone hardware: Goodix/Focaltech touch over I2C/SPI (check live DT `dtb/`), buttons via PMIC (pon) and GPIO keys. Start with a fake HID service (e.g. power button via a timer or boot-arg) to learn the ABI, then real drivers.
2. **Device identity**: MobileGestalt reports iPod + Home button. Add /product node / product-type (iPhone10,3, D22AP), device class iPhone, home-button-less (Face ID) properties in mkadt; find exact MG keys (MGIOMFBSupport.c, `IODeviceTree:/product` lookups seen in backboardd trace).
3. **Battery**: AppleSmartBattery/IOPMPowerSource style service (status bar shows empty red battery).
4. Apply Codex 0058 (UFS speed), consider cpus>1, check whether installcoordinationd/mediaserverd loops are gone, analyse mobileactivationd.
5. Hide kernel console over the GUI when not debugging: boot-arg sweetfb_noconsole=1 (but then panics are not on screen).

- **🎉 MILESTONE: iOS GUI ON THE PHONE - Setup.app "Hello" screen (2026-10-17 ~21:30 UTC, boot 0057u on image v12).** Photo: `/run/media/dipa/android/ios-sweet-work/MILESTONE-setup-hello-2026-10-17.jpg` (animated "dobar d(an)" hello lettering, status bar "iPod" + battery icon, bottom "Pritisnite Home za otvaranje" = "Press Home to open" (locale hr), (i) button). Rendered by iOS 16.7 SpringBoard/Setup through CoreAnimation -> backboardd -> kernel IOSurface (IOCoreSurfaceRoot) -> kernel AppleCLCD swaps -> ABL panel memory. What made it: data migration finally skipped (v12: `LastSystemVersion` 20H392 in the plain `/var/mobile/Library/Preferences/com.apple.migration.plist`; ADT `/chosen/unique-chip-id` + `chip-id` for IOPlatformUUID), 0057 (no ext resolver -> ACL containers work), plus everything before (0046 display/IOSurface, 0050 Sandbox policy, display-scale 3, containers dirs, RENAME_SWAP, AKS 35/101, 10 Hz present).
  **Missing (next work, in rough order):**
  - **Input: no touch, no power button, no volume buttons** (no HID drivers; backboardd looks for IOHIDDevice / HIDServiceSupport services). Setup is stuck on "Hello".
  - **Device identity: it thinks it is an iPod with a Home button** (status bar "iPod", "Press Home to open"): MobileGestalt has no product/model identity (no /product node, product-type, etc.) - give it iPhone10,3 / home-button-less (Face ID class) identity.
  - **No battery detection** (no battery/charger/PMIC service; status bar battery shows empty/red).
  - Locale came up Croatian (hr) - harmless.
  - Performance: cpus=1, polled UFS (Codex UFS patch in progress: `codex/ufs/`), backboardd presents at 60 Hz.
- **README refreshed (2026-10-17):** read the full notes and updated the public overview through patch 0045, v7 hardware observations and prepared v8 diagnostics. Documents real Apple userspace, the missing display/IOSurface GUI work, limited security services, highmem, persistent userdata root, current tooling and build examples. Documentation only; no kernel build, tests, flashing or phone boot performed.

- **v11 still migrated (boot 0056u, 20:32 UTC, `logs/boot-0056u-v11.txt`).** On iOS kCFPreferencesCurrentHost lands in the plain plist: all DMEnvironment setters (setLastBuildVersionPref, setUserDataDispositionPref, ...) use CurrentHost and the phone's `/var/mobile/Library/Preferences/com.apple.migration.plist` holds DMUserDataDisposition; datamigrator's XPC service runs with `_RoleAccount: mobile`. **Image v12** = v11 + `LastSystemVersion` = 20H392 added to that plain `com.apple.migration.plist` (keeps DMUserDataDisposition, 501:501 0600) + `/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin` moved to `/Library/Audio/Plug-Ins/HAL.disabled/` (Codex: stops the mediaserverd SIGSEGV loop; untested). **installcoordinationd loop explained (Codex `codex/installcoordinationd-report.md`):** os_crash "Failed to create data directory" EACCES for `/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.installcoordinationd/Library/InstallCoordination`: `Library`/`Library/Caches` in the container are ACL-only (uid/gid 0xfffffffe, mode 0000, ACE for group GUID ...012B = gid 299 systemusers); with `config_ext_resolver` the kernel asks an identity resolver (memberd/opendirectoryd) that iOS does not run -> EWOULDBLOCK -> ACE skipped -> EACCES. **Patch 0057**: drop config_ext_resolver from FILESYS_BASE (compatibility UID/GID<->GUID mapping is used instead), likely fixes other ACL-protected containers too. Codex task 3: UFS driver performance design (`codex/ufs-performance.md`).
- **mediaserverd SIGSEGV loop explained (Codex report `/run/media/dipa/android/ios-sweet-work/codex/mediaserverd-report.md`):** the fault (FAR 0x390) is in the HAL plug-in `/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio` (ApplyBeamFormerPreference <- VirtualAudio_PlugIn::SetPropertyData <- HALS_AHPPlugIn::ObjectSetPropertyData <- AudioObjectSetPropertyData <- MediaExperience vaemVADSerializationListener): the default virtual audio device ('vdef', VirtualAudioDevice_Default) does not exist (no audio hardware/driver, no /product/audio). Proposed workaround for GUI bring-up: move VirtualAudio.plugin out of /Library/Audio/Plug-Ins/HAL/ in the next root image (untested). v11 reflashed OK after an interrupted flash (USB unplugged at chunk 25/25). Codex task 2: installcoordinationd crash loop.
- **ROOT CAUSE of the endless migration: no IOPlatformUUID (2026-10-17).** datamigrator's `-[DMMigrator isMigrationNeededWithBuildVersion:lastBuildVersion:clientPID:]` gets lastBuildVersion from `-[DMEnvironment lastBuildVersionPref]` = `CFPreferencesCopyValue("LastSystemVersion", "com.apple.migration", kCFPreferencesCurrentUser, kCFPreferencesCurrentHost)` -> a ByHost file. The phone had `/var/mobile/Library/Preferences/com.apple.migration.plist` (only DMUserDataDisposition) and NO `Preferences/ByHost` directory at all. On arm XNU publishes IOPlatformUUID (gethostuuid) only from `/chosen/unique-chip-id` (8 bytes) + `/chosen/chip-id` (4 bytes) (IOPlatformExpertDevice::generatePlatformUUID, called from IOPlatformExpert::start); the SWEET ADT had neither, so every CurrentHost preference write failed. Fix: mkadt adds `unique-chip-id` = 0x5357454554000001 (synthetic) and `chip-id` = 0x8015 -> UUID `A9683613-3704-53F2-95D0-98A8FB574E78` (same SHA1 namespace computation as the kernel). ADT `shim/out/sweet-0057hi.adt`, boot image `shim/out/shim-boot-0056u.img` (0056 kernel + 0057hi ADT, QEMU OK). **Image v11** = v10 + `Preferences/ByHost/com.apple.migration.<UUID upper and lower>.plist` {LastSystemVersion: 20H392} (501:501, dir 0755 files 0600). Flashing v11 2026-10-17 ~20:10 UTC. Codex (gpt-6.1-sol high) analysing the mediaserverd SIGSEGV loop in `/run/media/dipa/android/ios-sweet-work/codex/` (report `mediaserverd-report.md`).
- **v10 did NOT stop the migration (boot 0056n on v10, 19:18 UTC, `logs/boot-0056n-v10.txt`):** datamigrator + migrationpluginwrapper ran again, backboardd drew the progress UI (13000+ swaps in ~5 min). So `com.apple.DataMigration.plist`/LastSystemVersion is not the deciding input. What is known about the decision (datamigrator XPC service `DataMigration.framework/XPCServices/com.apple.datamigrator.xpc/com.apple.datamigrator`, strings): `Migration sentinel present. Migration necessary.` (sentinel `/private/var/datamigrator/migrate`, created and removed by datamigrator itself; absent in v10), `System build version changed from %@ to %@. Migration necessary.` / `...unchanged... not necessary`, `Disposition dictionary with build version %@ is out of date relative to current build version %@`, `SyntheticDidUpgrade`, DMUserDataDispositionManager; previous build source not found yet (not in the binary's plain strings; likely in DataMigration.framework's DMUserDataDispositionManager / preferences domain `com.apple.migration`). backboardd calls `DMPerformMigrationIfNeeded` and holds SpringBoard in `checkInAndWaitForDataMigration` until it returns. NEXT: find where the previous build version / disposition dictionary is stored (disassemble DataMigration.framework DMUserDataDispositionManager + datamigrator's isMigrationNeeded path), write it into the image; or get datamigrator's os_log out (OS_ACTIVITY_DT_MODE needs a launchd env change).
- **Data migration never records completion -> skip it (image v10, 2026-10-17).** Boot 0056n (18:16 UTC, `logs/boot-0056n.txt`, 30 min): 10 Hz panel copies, backboardd still presents at ~60 Hz (107k swaps), SpringBoard still in `BKSSystemShellService _checkIn` at sample 14. Every migration run takes 1+ hour on cpus=1 and repeats each boot. DataMigration decides from `/var/mobile/Library/Preferences/com.apple.DataMigration.plist` key `LastSystemVersion` (vs ProductBuildVersion 20H392); the pulled phone root (21:01 local) had NO such file. **v10** = that pulled phone state + fsck.hfsplus -fy (volume was marked not cleanly unmounted -> Linux mounts it read-only even with -o force; fsck found only hard-link counts + minor volume header, repaired) + `com.apple.DataMigration.plist` {LastSystemVersion: 20H392} (501:501 0600). `/run/media/dipa/android/ios-sweet-ipsw/ios16-root-20H392-v10.img` (+ .sha256, .simg); v8 files deleted, v9 kept as fallback.
- **Repo made PUBLIC (2026-10-17, user request) so GitHub-hosted macOS runners are free:** the 0056 CI run was refused ("recent account payments have failed or your spending limit needs to be increased"). Checked before: no device dumps, serials, IMEI or Apple binaries in the history (.gitignore keeps backup/, dtb/, recovery/, research/ out); commit author emails are public now. 0056 rerun `39056660104` passed -> `xnu/out-0056`, QEMU OK, image `shim/out/shim-boot-0056n.img` booted 18:16 UTC.
- **Boot 0055n (17:16 UTC, ~65 min, `logs/boot-0055n.txt`): migration bar reached 99% in ~30 min (was ~60), then crawled.** Root cause of the slowness: backboardd presents the progress UI at ~58 Hz (**167,000 swaps in ~48 min**) and AppleCLCD copied the full 10 MB frame into the panel on every swap -> ~600 MB/s memcpy on the single CPU (cpus=1), starving everything (polled UFS I/O too). Sampler (16 frames): **SpringBoard waits in `-[BKSSystemShellService _checkIn]`** (synchronous BSXPC call to backboardd, from FBSystemShellInitialize <- SBSystemAppMain) - backboardd holds the system shell check-in until the data migration ends, so the migration is the gate to SpringBoard UI. **Patch 0056**: swap only records the latest swap record; the vsync timer copies it to the panel every 60/sweetfb_hz ticks (default 10 Hz); `SWEET FB: N swaps` every 1000.
- **Boot 0054n (16:53 UTC, ~12 min, `logs/boot-0054n.txt`, patch 0054 sampler):** the data migration runs AGAIN on every boot (it completed once in the 0053s run) - completion is not being recorded. backboardd keeps swapping the progress UI (3700+ swaps in ~10 min, `SWEET FB: N swaps`). Sample during migration: SpringBoard main thread blocked in a synchronous XPC call (`mach_msg2_trap <- dispatch_mach_send_and_wait_for_reply <- xpc_connection_send_message_with_reply_sync <- -[BSXPCServiceConnectionMessage _sendSynchronously:] <- BSXPCServiceConnectionProxy ...`). Unsupported AKS selectors seen: 101 `aks_assert_consume`, 93 `aks_get_internal_info`, 34 `_aks_stash_load` (datamigrator), **35 `aks_get_extended_device_state`** (SpringBoard, chronod, remindd, searchd, symptomsd...). **Patch 0055**: AKS 35 answered like 17 (same DER device state), 101 succeeds; sampler backtraces 16 frames, 40 samples (~80 min).
- **MILESTONE: FIRST iOS PIXELS ON THE PANEL (boot 0053s long run, 15:33 UTC, ~60 min; photos IMG_20261017_183029/183222/183419; log `/run/media/dipa/android/ios-sweet-work/logs/boot-0053s-long.txt`, 407 KB, 1428 flushes).** The iOS data-migration boot screen (Apple logo + progress bar) was shown and the bar advanced to full in ~60 minutes. It is drawn by **backboardd through our kernel display path**: `SWEET SURF: backboardd create id 2/3 1080x2400 fmt 0x42475241 (BGRA) bpe 4 bpr 4352 size 10452992 keys 11`, IOSurface sels 9, 27, 5, 34 and traps 2/3 (lock/unlock), IOMFB SwapBegin (4) / SwapEnd (5, 1132-byte struct) / GetLayerDefaultSurface (3) / 68 / 55, then `SWEET FB: swap N layer 0 surface 2|3 1080x2400 ... a 0,0 1080x2400 b 0,0 1080x2400` alternating (double buffering; only the first 16 swaps are logged). Triggered by `com.apple.datamigrator` (AKS sels 101/93/34 return unsupported) and `com.apple.migrationpluginwrapper`. Probably ProgressUI-style CoreGraphics drawing into IOSurfaces (no GPU used). After the migration: SpringBoard and backboardd stay up (exec once each, no crash), nothing new drawn; crash loops only for mediaserverd, installcoordinationd, mobileactivationd (~108 each in the hour); bluetoothd and fairplayd.H2 relaunch constantly (no hardware). Kernel console text overlays the image (sweetfb_noconsole=1 would hide it).
- **MILESTONE: SpringBoard and backboardd both stay up (boot 0053s on v9, 15:29 UTC, `logs/boot-0053s.txt`).** With /chosen/display-scale = 3: `exec SpringBoard` once, `exec backboardd` once, no CRASH for either; MobileGestaltHelper reads IOMFB size/dot pitch; backboardd opens AppleCLCD (sels 57,15,22,29,33,79,74 as before). No IOSurface creates and no swaps: backboardd keeps polling `IOProviderClass IOAcceleratorES` (-> 0 found) and AGXAccelerator/IOAcceleratorESLegacy - no GPU, so no CoreAnimation renderer yet. Log goes quiet after ~47 s (only 47 flushes): the system idles. NEXT WALL: CoreAnimation rendering without a GPU (CPU path) so the window server produces frames.
- **SpringBoard's invalid mode = scale 0 (boot 0053n, 15:19 UTC, `logs/boot-0053n.txt`, heap scan):** `FBSDisplayMode cannot be configured as requested : <FBSDisplayMode: ...; infxinf@0x (1080x2400/0) 60Hz sRGB SDR>` - pixel size and 60 Hz are fine, scale is 0. libMobileGestalt (MGIOMFBSupport.c, sub_19c560a54) reads `display-scale` (u32, default 0) and `display-rotation` from **IODeviceTree:/chosen**, pixel size via IOMobileFramebufferGetDisplaySize (MobileGestaltHelper sel 8/28 in the log). mkadt now adds `/chosen/display-scale` = 3 (1080x2400 @3x = 360x800 pt). ADT `shim/out/sweet-0054hi.adt` (QEMU `research/q0054-hi.adt`), image `shim/out/shim-boot-0053s.img` = 0053 kernel + 0054hi ADT. Possible catch: MobileGestalt may have cached scale 0 in `/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/...`.
- **MILESTONE: backboardd survives and opens the display (boot 0052n on v9, 15:07 UTC, `logs/boot-0052n.txt`).** No `CRASH backboardd`. It walks `IODeviceTree:/arm-io` children, matches IOMobileFramebuffer, `open AppleCLCD type 0 -> 0x0`, calls IOMFB selectors 57, 15, 22, 29, 33, 79 (GetBlock, out 1580/40), 74 (SupportedFrameInfo), 12, 6, 27, 17, 84, 50; opens IOCoreSurfaceRoot (sel 13); looks for AGXAccelerator / IOAcceleratorES / IOAcceleratorESLegacy (none, repeatedly), `IODeviceTree:/product` (none, repeatedly), `/buttons`, aop-smart-cover, IOPMrootDomain. No swaps yet. **SpringBoard now gets past display discovery** and dies (sig 5) in `-[FBSDisplayMode _initWithWidth:height:preferredScale:scaleOverride:refreshRate:gamut:hdr:rotation:virtual:validityCheck:]+580` <- `_initWithCADisplayMode:scale:rotation:` <- `FBSDisplayConfiguration _initWithImmutableDisplay:` <- `FBSDisplaySource initWithDisplay:` <- `FBSDisplayMonitor` (slide 0x14504000): "FBSDisplayMode cannot be configured as requested". Checks: width/height >= 2, preferredScale > 0, scaleOverride >= 0, refreshRate non-zero, valid gamut/HDR/rotation. Suspects: refresh rate 0 (IOMFB timing blocks answered with zeros) and/or scale 0 (MobileGestalt main-screen-scale; no /product node in the ADT). **Patch 0053**: heap text scan also on SIGTRAP and for SpringBoard (default sweetscan list backboardd,SpringBoard) to read the exact mode description.
- **Image v9 (2026-10-17) = v8 + `/private/var/containers/{Bundle,Data/System,Shared/SystemGroup,Temp}` (root:wheel 0755; on iOS these live on the data volume, absent from the rootfs) + launchd.plist with StandardOutPath/StandardErrorPath renamed to ...PatX (the in-place phone fix; daemons' stdout reaches the log via the 0048 /dev/null tee).** `/run/media/dipa/android/ios-sweet-ipsw/ios16-root-20H392-v9.img` SHA256 aa9f9139...6e67, `.simg` 12,145,303,864 bytes; written through `sudo mount -t hfsplus -o loop,force`. **Patch 0052** (`xnu/patches/0052-sweet-hfs-rename-swap.patch`, CI `39042761826` -> `xnu/out-0052`, QEMU OK, image `shim/out/shim-boot-0052n.img`): vn_rename falls back to VNOP_EXCHANGE when VNOP_RENAMEX(RENAME_SWAP) returns ENOTSUP for two regular files on one volume (HFS exchange swaps data and cnode descriptors = swap semantics). Flashing v9 started 2026-10-17 ~15:00 UTC.
- **backboardd EXCEPTION FOUND (boot 0051n, 14:41 UTC, `logs/boot-0051n.txt`, patch 0051 heap scan):** `*** Terminating app due to uncaught exception 'NSInvalidArgumentException', reason: '*** -[NSURL initFileURLWithPath:]: nil string parameter'`. First-throw stack (slide 0x337f0000): `+[NSURL fileURLWithPath:]` <- `-[BSSystemContainerForCurrentProcessPathProvider libraryPath]` <- `cachesPath` <- backboardd main+0x1d858 (StartWindowServer, shader cache path). BaseBoard: libraryPath = `BSSystemSharedResourcesDirectoryForIdentifier` = `BSSystemSharedDirectoryForIdentifier(id)` + "/Library"; that calls `container_system_path_for_identifier` (libsystem_containermanager -> `_container_legacy_lookup` -> containermanagerd XPC), which returned NULL (BaseBoard logs "Error getting shared system container ..."). With 0050 the sandbox denials are gone. containermanagerd.log.0 in the pulled (pre-0050) image: "Did not receive any persona attributes", "Expected to find at least one persona", notify_register_dispatch failed 9; `/private/var/containers` does NOT exist in the root image (on iOS it lives on the data volume). usermanagerd does create kernel personas 99/199/1000, but fails to save `/private/var/keybags/usersession.kb` and `persona.kb`: "Failed to atomically swap writing file: Operation not supported (45)" (HFS has no RENAME_SWAP). NEXT: create `/private/var/containers` (and check what containermanagerd needs for system group containers), fix or emulate RENAME_SWAP on HFS, then re-check backboardd.
- **Disk housekeeping (2026-10-17):** /home was at 4 GiB free. Moved (not deleted) `xnu/out-0010..0044` and old `shim/out/*.img`/`payload-*.bin` (everything before 0046) to `/run/media/dipa/android/ios-sweet-work/archive/{xnu,shim-out}` (6.3 GiB); /home now 8.7 GiB free. Large work files (phone-root.img 16 GiB, logs, tracev3 dumps) live in `/run/media/dipa/android/ios-sweet-work/`. **Patch 0051** (`xnu/patches/0051-sweet-crash-heap-strings.patch`, CI `39041440935`): on SIGABRT of a process in boot-arg `sweetscan` (default backboardd) the crash log prints heap text runs as `STR ...` (to find the NSException reason). Boot 0051n 14:41 UTC.
- **Boot 0049n (14:11 UTC, `logs/boot-0049n.txt`, patch 0049 trace): backboardd's IOKit lookups before it dies** (each run): `IODeviceTree:/arm-io/pearl-sep` -> none, matching ApplePearlSEPDriver -> none, `IOService:/IOResources/AppleKeyStore` open OK, matching IOHIDDevice (DeviceUsagePairs) / `HIDServiceSupport` notifications, `usb-drd,t8027` notification; **never any IOMobileFramebuffer / display lookup** - the exception happens before display detection. launchd (tracev3) shows backboardd's mach lookups denied with `error = 159: Sandbox restriction`: com.apple.mobilegestalt.xpc, com.apple.iohideventsystem, com.apple.system.notification_center, com.apple.logd, containermanagerd, ACCHWComponentAuthService, oscard. libsystem_sandbox uses `__mac_syscall("Sandbox", op, arg)` (ops: 1 init, 2 check, 3 note, 4 container path, 5/6/7/8 extensions, 0x15 check_bulk, ...); with no policy named "Sandbox" every call gets ENOPOLICY. **Patch 0050** (`xnu/patches/0050-sweet-sandbox-policy.patch`): built-in permissive MAC policy "Sandbox" in sweet_amfi.c (mpo_policy_syscall returns 0, container/extension ops ENOENT; logs first use of each op as `SWEET Sandbox: proc op N`).
- **Phone root pulled (16 GiB, 12 min, `adb exec-out dd if=/dev/block/sda34`) to `/run/media/dipa/android/ios-sweet-work/phone-root.img` (loop-mounted ro at /run/media/dipa/iOSRoot).** No .ips crash reports. logd tracev3 (Persist, LZ4 `bv41` blocks, decompressed strings in `ios-sweet-work/tracev3/all.txt`): /private/var/db/uuidtext is EMPTY so only launchd's own messages are readable. Findings: v8 launch failure = `Service could not initialize: posix_spawn(/usr/libexec/backboardd), error 0xd - Permission denied` (xpcproxy exit 78) - /dev/console not openable for the mobile user; backboardd[98] spawned `com.apple.MTLCompilerService` before SIGABRT; **launchd denies many mach lookups with `error = 159: Sandbox restriction`** (mediaserverd -> com.apple.backboard.display.services, remoted, mobiletimerd -> sleepd, identityservicesd -> apsd) and **tccd exits OS_REASON_SANDBOX "profile not found"** - no Sandbox kext/profiles on SWEET; likely cause of many daemon crash loops (next wall after the display). CF's uncaught-exception text never reaches stderr for daemons (no CF handler; libc++abi prints only the type). **Patch 0049** (`xnu/patches/0049-sweet-iokit-trace.patch`): `IOK name: ...` console lines for registry path lookups, child iterators, matching (with result count/class), matching notifications and IOServiceOpen of the processes in boot-arg `sweetiolog` (default backboardd), max 400 lines.
- **CONFIRMED: launchd StandardOut/ErrorPath=/dev/console stops backboardd from launching.** After the in-place rename (boot 0047n-b, log `logs/boot-0047n-b.txt`) backboardd launches again and dies as on v7: sig 6, `___pthread_kill <- abort <- demangling_terminate_handler <- _objc_terminate <- std::terminate <- _dispatch_client_callout <- _dispatch_once_callout <- main+0x9334` (window-server dispatch_once). It never opened AppleCLCD or IOCoreSurfaceRoot (no `SWEET FB/SURF: backboardd` lines) -> throws before/at display detection. **Patch 0048** (`xnu/patches/0048-sweet-devnull-tee.patch`, CI `39037749668` -> `xnu/out-0048`, image `shim/out/shim-boot-0048n.img`): writes to /dev/null by processes named in boot-arg `sweetnull` (default `backboardd,SpringBoard`) are printed as `|name| text`. Boot 0048n (13:48 UTC, log `logs/boot-0048n.txt`): only `|backboardd| libc++abi: terminating due to uncaught exception of type NSException` (CF's reason line goes to os_log, not stderr, despite CFLOG_FORCE_STDERR/OS_ACTIVITY_DT_MODE). Next: pull the whole 16 GiB root from recovery (`adb exec-out dd if=/dev/block/sda34`) to `/run/media/dipa/android/ios-sweet-work/phone-root.img` and read ReportCrash .ips files / logd tracev3 for the exception reason.
- **Persistent log WORKS (boot 0047n on v8, 13:31 UTC; pulled from OrangeFox: 70 KB, 111 flushes, `/run/media/dipa/android/ios-sweet-work/logs/boot-0047n.txt`).** In 3 min **backboardd was never exec'd** (v7 ran it), ~70 bare `exec xpcproxy`, SpringBoard loops on FBSDisplayMonitor (no display), mediaserverd sig 11 loop, locationd, lockdownd sig 5. Suspect the v8 plist (StandardOut/ErrorPath=/dev/console on backboardd). **In-place plist edit from recovery (no reflash):** launchd.plist is one extent at image/partition byte offset 0x1e025f000 (195 blocks; verified bytes identical on phone vs local v8 mount); renamed StandardOutPath->StandardOutPatX and StandardErrorPath->StandardErrorPatX (same length, both jobs) in blocks 68 and 105 via `adb push` + `dd of=/dev/block/sda34 seek=... conv=notrunc,fsync`, read back VERIFIED. Phone now differs from local v8 image in those 2 blocks (files in `/run/media/dipa/android/ios-sweet-work/`). Test boot 0047n 13:38:42 UTC. Recovery kernel has no hfsplus (raw block edits only).
- **Patch 0047: persistent console log (CI `39036478663` -> `xnu/out-0047`, QEMU no panic; phone image `shim/out/shim-boot-0047n.img` = 0047 + sweet-0046hi.adt + 0045n cmdline).** `_cnputs` (all console output: kernel printf + daemons' /dev/console) also appends to a 4 MiB ring in sweet_ufs.c; after the UFS partition is ready and writable (ufsrw=1) a thread writes new ring blocks + header to the LAST 1025 blocks (4 KiB) of userdata every ~1 s and SYNCHRONIZE CACHE (prints `SWEET LOG: console log to the last 4100 KiB ...`). Read: phone to fastboot -> `fastboot boot recovery/recovery.img` (OrangeFox) -> `tools/sweet-log-pull.sh OUT.txt` (adb dd of that area + `tools/sweet-log.py`). Not yet verified on the phone. Panics after the last flush are not in it (screen still shows them). 2x font attempt reverted: XNU's v_scale only scales the progress icon.
- **Boot 0046n on v8 (13:05 UTC, VID_20261017_150522_HSR_120):** phone prints `SWEET SURF: IOCoreSurfaceRoot registered` and `SWEET FB: AppleCLCD 1080x2400 stride 4320 at 0x9c000000, default surface 1` (nubs + match work on hardware). Visible userspace: early boot tasks, launchd_cache_loader, `exec SpringBoard`; no `exec backboardd` / `SWEET FB: backboardd` line seen in the readable frames (video blurry). Frame 00:47: lower half of the screen shows OLDER console text (16:01:12) below newer lines -> unconfirmed hint that a swap copied an old snapshot of the panel (CA reads the default/displayed surface = panel memory). SpringBoard still dies in `-[FBSDisplayMonitor _initWithBookendObserver:transformer:]+1160` (sig 5, slide 0x30960000). **Shim: 2x console font** (`shim/loader.c` Video.v_depth scale field = 1) so phone videos are readable; image `shim/out/shim-boot-0046b.img` = 0046n + 2x font.
- **Patch 0046: built-in IOSurface + IOMobileFramebuffer (2026-10-17, offline, NOT phone-tested).** `xnu/patches/0046-sweet-iosurface-iomfb.patch`: new `iokit/Kernel/arm/SweetSurface.{h,cpp}` (IOCoreSurfaceRoot + IOSurfaceRootUserClient: sel 13/0/4/34/35, traps 0-5, wired buffers mapped into the caller, per-client refs) and `SweetFramebuffer.cpp` (AppleCLCD : IOMobileFramebuffer on /arm-io/disp0: sizes, swap = CPU copy of enabled layers into the ABL panel memory, 60 Hz vsync via sendAsyncResult64WithOptions(CanDrop), panel memory published as the default IOSurface, kernel text console paused on the first swap only with `sweetfb_noconsole=1` (default keeps the console: pausing switches it to serial and would hide panics)); SweetPlatformExpert creates nubs for /arm-io children (not gic) attached to the platform expert (IOPlatformDevice::compareName casts its provider to IOPlatformExpert, so nubs under the arm-io nub never matched - first CI build showed that in QEMU). mkadt: /arm-io/disp0 {device_type display-subsystem, compatible sweet,display, canvas-width 1080, canvas-height 2400}. CI `39021572169` -> `xnu/out-0046`. **QEMU** (`research/q0046-hi.adt`, RAM disk init, msgbuf): `SWEET SURF: IOCoreSurfaceRoot registered`, `SWEET FB: AppleCLCD 1080x2400 stride 4320 at 0x9c000000, default surface 1`, init alive, no panic. Phone image **`shim/out/shim-boot-0046n.img`** (SHA256 9c4d2fe9..., CI `39024108588` with the review fixes: swap bounds check, zeroed 64-bit async ref, port release, 1.5 GiB wired budget, ref leak/race fixes; QEMU re-checked) = 0046 kernel + `shim/out/sweet-0046hi.adt` + the 0045n cmdline; boot it on image v8 (backboardd/SpringBoard log to console) and film. Expected new console lines: `SWEET SURF: <proc> create id ...`, `SWEET FB: backboardd sel N ...`, `SWEET FB: swap ...`. Open question for the next wall: QuartzCore's IOMFB server builds its renderer from Metal first (`CAMetalContextCreate`), GLES only when enabled; how the CPU renderer gets selected on a device without a GPU is not yet established.
- **IOSurface values ABI (offline RE, `/run/media/dipa/android/ios-sweet-work/iosurface-values.md`) - TODO in SweetSurface (0046 only accepts and drops values, so IOSurfaceCopyValue always returns NULL):** sel 9 SetValue in = {u32 id, u32 pad, IOCFSerialize([value, key]) or ([dict] = merge)}, sel 0xb RemoveValue in = {u32 id, u32 pad, key\0} (empty key = remove all); both out 4 bytes = new generation, client accepts only (gen+2)|1. Kernel after each change: gen = (gen+2)|1 (odd, never 0) -> state+0x20, serialized size (>=1) -> state+0x28. sel 0xa in {u32 id, u32 0, u8 0}, out {u32 ?, u32 gen, serialized non-bulk dict}; too small -> 0xe00002db + needed size (client retries x16). sel 0x1b in 0x88: bulk struct 0x70 @0, u64 valid size @0x70, u64 changed mask @0x78, u32 id @0x80 -> copy masked fields into state+0x30 (bit0 32B @0, bit1 16B @0x20, bit2 8B @0x30, bits3-10 1B @0x38..0x3f, bits11-14 24B @0x40/4B @0x58/8B @0x5c/1B @0x64).
- **IOMFB display matching confirmed (offline RE, `/run/media/dipa/android/ios-sweet-work/iomfb-match.md`):** the framework never matches on "AppleCLCD"; any registered IOMobileFramebuffer subclass works. `iomfb_match_callback` reads only `dfr`/`AppleTV`/`external` (CFBoolean, service itself, no parents); internal main display = all absent/false (type 0, name "primary"). Display count = /arm-io children whose device_type starts with "display-subsystem" (count 0 -> CreateDisplayList returns NULL; more nodes than services -> 30 s wait). IOMobileFramebufferOpen fails only on IOServiceOpen failure; canvas-width/height read as 4-byte CFData from the IOService-plane parent (optional). CopyProperty = IORegistryEntrySearchCFProperty on the service only. Patch 0046 (disp0 node, `external`=false, AppleCLCD : IOMobileFramebuffer) fits all of this.
- **IOMobileFramebuffer swap + notification ABI (2026-10-17, offline).** Swap record = fb+0x18, **0x46c bytes**, zeroed by SwapBegin and sent whole by `kern_SwapEnd` = IOConnectCallStructMethod(sel 5, rec, 0x46c, no output). **SwapBegin** = sel 4, no input, 1 scalar out = swap id (stored at rec+0x50). `kern_SwapSetLayer(fb, layer<4, IOSurfaceRef, CGRect a, CGRect b, flags)`: rec+0x54+4*layer = **IOSurface id**; rec+0x104 bit layer = layer enabled (rec+0x108 bit cleared); rect a (int x,y,w,h, scaled) at rec+0x64+16*layer, rect b at rec+0xc4+16*layer; rec+0x114+4*layer = transform from flags&0xf; flag bits 5/31/6/7/8/9 set bytes rec+0x2ca/0x2cc/0x2e3/0x2e5/0x2e6/0x467+layer. A NULL surface only sets the enable bit with zero id. SwapWait = sel 6 scalars [swap id, timeout, 0].
  - **Notifications**: `IOMobileFramebufferScheduleWithDispatchQueue`/`GetRunLoopSource` create an IONotificationPort and `IOConnectSetNotificationPort(conn, type, port, 0)` (kernel `registerNotificationPort`). `kern_EnableNotifications(fb, type, cb, ctx)` = **sel 72 scalars [NotifyCallbackFuncs[type], fb, type, 0]** -> the kernel keeps an async reference {port, func, refcon=fb} per type and fires it with `sendAsyncResult64`. Types: 0 HotPlug, 1 Power, 3 FrameInfo (args[0] = mask of 31-bit keys, args[1] u32, then values), 4 CRC, **5 Vsync**: 6 args, each a 32-bit half in a u64 slot: (ts lo, ts hi), (t2 lo, hi) passed through the time-ingest helper, (t3 lo, hi); the framework then calls the client's vsync callback(fb, ts, t2', t3, ctx). Vsync callbacks are dropped while the notification port has queued messages.

- **IOSurface.framework user-client ABI reversed (2026-10-17, offline, step 2 of the GUI plan).** `ipsw dyld disass research/dsc/dyld_shared_cache_arm64 --image IOSurface` (selector scan script: scratchpad `selscan.py`).
  - Connect (`_iosConnectInitalize`, pthread_once): `IOServiceGetMatchingService(IOServiceNameMatching("IOCoreSurfaceRoot"))`, retried with sleep(1) up to 241 times (a missing service stalls every client ~4 min, no crash); `IOServiceOpen(type 0)`; then **sel 13** (no inputs, struct out 0x18 bytes = `_ioSurfaceLimits`) and requires u16 at out+0x16 == 1 (ABI version); out+0 = offset/plane-base alignment mask, out+4 = bytes-per-row alignment mask (used as (x+m)&~m), +0..+0x14 also copied into IOSurface remote-method init, otherwise logs and closes the connection.
  - **Create = sel 0**: scalar in [parent id or 0], struct in = `IOCFSerialize(props, kIOCFSerializeToBinary)` (OSUnserializeBinary format; keys IOSurfaceWidth/Height/BytesPerRow/BytesPerElement/PixelFormat/AllocSize/PlaneInfo/CacheMode/IsGlobal/...), struct out **0xa68 bytes** ("lock result"). **Lookup = sel 4**: scalar in [id], same struct out. LookupFromMachPort = sel 0x22 (scalar in [port name]); CreateMachPort = sel 0x23 (scalar in [id, options], scalar out [port name]).
  - Lock result (copied to client+0x68, size 0x68 + planes*0x80, min 0xe8): 0x00 u64 base address **mapped in the caller's task**; 0x08 u64 task VA of a per-surface shared state page (+0 u64 registry id, +8/+0xa u16 bound accel ids, +0xc u32 seed, +0x14 u8 tiled, +0x20 u32 value generation, +0x24 YCbCr matrix, +0x28 u32 non-bulk values size, +0x2d u8 displayable, +0x2e u8 sysmem-only, +0x30 0x70 bytes bulk attachments); 0x10 u64 task VA of timestamp page (4 u64 indexed timestamps, +0x20 detach code); 0x18 u32 surface id; 0x1c u32 alloc size; 0x20 width; 0x24 height; 0x28 bytes per row; 0x2c buffer offset; 0x30 pixel format; 0x34 u32 (dcache flush length); 0x38 plane count; 0x40 u16 bytes/element; 0x42 u8 element width; 0x43 u8 element height; 0x44 cache mode; 0x4c u8 subsampling; 0x4d u8 prohibit-use count; 0x50 parent id; 0x54 slice count; 0x58 u64 trace id; 0x60 u64 protection options; planes[n] at 0x68+n*0x80 (+0 width, +4 height, +8 bytes/row, +0xc offset, +0x14 size, +0x18 u16 bpe, +0x1a/+0x1b u8 element w/h, +0x1c u8 component count, +0x1d address format, +0x54 u8 compression type (non-zero -> no CPU base address)).
  - **Traps** (IOConnectTrapN -> `IOUserClient::getTargetAndTrapForIndex`): 0 IncrementUseCount(id, category), 1 DecrementUseCount(id, category), 2 **Lock**(id, options, &seed_out), 3 **Unlock**(id, options, &seed_out), 4 Release(id), 5 Release after a failed create/lookup setup (id).
  - Other selectors: 5 SetYCbCrMatrix, 6 WrapClientImage, 7 WrapClientMemory, 9 SetValue (serialized), 0xa UpdateNonBulkValueCache (struct in 9), 0xb RemoveValue, 0xc BindAccel, 0x11 SetSurfaceNotify (async), 0x12 RemoveSurfaceNotify, 0x13 Log, 0x14 SetPurgeable, 0x15 SetOwnership, 0x16 SetTiled, 0x18 SetTimestamp, 0x19 GetTileFormat, 0x1a CopyDataValueBytes, 0x1b SetBulkAttachments (struct 0x88), 0x1e/0x2e-0x31 (via outlined helpers), 0x1f SetCompressedTileDataRegionMemoryUsed, 0x20 GetGraphicsCommPageAddress, 0x21 SetIndexedTimestamp, 0x24-0x26/0x2d IOSurfaceAccelerator, 0x27-0x29 shared events, 0x2a SignalEvent, 0x2b Set/InitDetachModeCode, 0x2c SetOwnershipIdentity, 0x32-0x34 data properties.
  - => SWEET kernel service: class/name **IOCoreSurfaceRoot** + IOSurfaceRootUserClient; minimum = sel 13, 0, 4, 9/0xa/0xb (values), traps 0-5, 0x22/0x23 later for cross-process surfaces (CA sends surfaces to backboardd by mach port). Memory: IOBufferMemoryDescriptor per surface, mapped into each task with createMappingInTask; ids from a global table.

- **Image v8: daemon logs on the console.** `tools/patch-launchd-plist.py IN OUT LABEL...` rewrites launchd.plist (binary, plistlib): renames every `_PanicOnCrash` to `_PanicOnCrasX` and gives the listed jobs `StandardOutPath`/`StandardErrorPath` `/dev/console` (devfs console is 0622, writable by mobile) plus `OS_ACTIVITY_DT_MODE=YES` (os_log mirrored to stderr) and `CFLOG_FORCE_STDERR=1`. v8 = v7 + that plist for com.apple.backboardd and com.apple.SpringBoard, written through the mount (796310 bytes, root:80 0644), SHA256 in `ios16-root-20H392-v8.img.sha256`, `.simg` ready; boot with `shim/out/shim-boot-0045n.img`. Goal: see backboardd's uncaught exception text and the window server's display probing. ODDITY (unresolved): the v5 raw-image rename at offset 0x1e025f000 is present in the v5-v7 image bytes, but the plist read through a Linux mount of v7 still had the original `_PanicOnCrash` keys; filefrag shows the file as one extent. Never patch file contents through raw offsets again; write through the mount.
- **IOMobileFramebuffer.framework reversed (step 1 of the GUI plan).** `ipsw dyld disass research/dsc/dyld_shared_cache_arm64 --image IOMobileFramebuffer`.
  - Display discovery (`IOMobileFramebufferCreateDisplayList` -> `getDisplayListNumber`): iterates children of `IODeviceTree:/arm-io`, counts nodes whose `device_type` is "display-subsystem" or "ext-display-subsystem" (or `compatible` "paravirtualizedgraphics,gpu"); then `iomfb_populate_display_infos` adds an IOServiceAddMatchingNotification(IOServiceFirstMatch, **IOServiceMatching("IOMobileFramebuffer")**) and runs the run loop up to 30 s until that many services matched. `iomfb_match_callback` reads service properties `dfr`, `AppleTV`, `external` (CFBoolean) and names displays (external ones "%s-%d").
  - `IOMobileFramebufferOpen(service, task, type, &fb)`: `__ioMobileFramebufferAlloc` (CFPreferences com.apple.iokit.IOMobileGraphicsFamily: canvas_width/height, override_display_width/height, override_panel_width/height, benchmark, enable_ktrace), `IOServiceOpen(service, task, type)` (GetMainDisplay passes type 0), `getEDTProperty` reads `canvas-width`/`canvas-height` from the service's IODeviceTree parent, then fills a table of `kern_*` function pointers.
  - User client selectors (`kern_*` -> IOConnectCall*): 3 _kern_GetLayerDefaultSurface[ScalarMethod_stub]; 4 _kern_SwapBegin[ScalarMethod_stub]; 5 _kern_SwapEnd[StructMethod_stub]; 6 _kern_SwapWaitWithTimeout[ScalarMethod_stub] _kern_SwapWait[ScalarMethod_stub]; 7 _kern_GetID[ScalarMethod_stub]; 8 _kern_GetDisplaySize[ScalarMethod_stub]; 10 _kern_SetTVOutMode[ScalarMethod_stub]; 11 _kern_SetWSSInfo[ScalarMethod_stub]; 12 _kern_RequestPowerChange[ScalarMethod_stub]; 13 _kern_EnableStatistics[ScalarMethod_stub]; 14 _kern_SetFlags[ScalarMethod_stub]; 15 _kern_SetDebugFlags[ScalarMethod_stub]; 16 _kern_SetTVOutSignalType[ScalarMethod_stub]; 17 _kern_SetGammaTable[StructMethod_stub]; 18 _IOMobileFramebufferIsMainDisplay[ScalarMethod_stub]; 19 _kern_SetWhiteOnBlackMode[ScalarMethod_stub]; 20 _kern_SwapSignal[ScalarMethod_stub]; 22 _kern_SetDisplayDevice[ScalarMethod_stub]; 23 _kern_SetDigitalOutMode[ScalarMethod_stub]; 24 _kern_GetHDCPDownstreamState[StructMethod_stub]; 25 _kern_GetDigitalOutState[ScalarMethod_stub]; 26 _kern_printDisplayRegs[ScalarMethod_stub]; 27 _kern_GetGammaTable[StructMethod_stub]; 28 _kern_GetDotPitch[ScalarMethod_stub]; 29 _kern_GetDisplayArea[StructMethod_stub]; 30 _kern_EnableDisableDithering[ScalarMethod_stub]; 31 _kern_SetUnderrunColor[ScalarMethod_stub]; 33 _kern_EnableDisableVideoPowerSavings[ScalarMethod_stub]; 34 _kern_SetVideoDACGain[ScalarMethod_stub]; 35 _kern_SetLine21Data[ScalarMethod_stub]; 41 _IOMobileFramebufferEnableMirroring[ScalarMethod_stub]; 42 _IOMobileFrameBufferGetMirroringCapability[StructMethod_stub]; 43 _IOMobileFramebufferSetRenderingAngle[StructMethod_stub]; 44 _IOMobileFramebufferSetMirrorContentRegion[StructMethod_stub]; 47 _kern_HDCPSendRequest[ScalarMethod_stub]; 48 _kern_HDCPGetReply[ScalarMethod_stub]; 49 _kern_SurfaceIsReplaceable[ScalarMethod_stub]; 50 _kern_SetBrightnessCorrection[ScalarMethod_stub]; 51 _kern_SetColorRemapMode[ScalarMethod_stub]; 52 _kern_SwapCancel[ScalarMethod_stub]; 53 _IOMobileFramebufferSetCanvasSize[ScalarMethod_stub]; 54 _IOMobileFramebufferGetMatrix[Method_stub]; 55 _IOMobileFramebufferSetMatrix[Method_stub]; 56 _IOMobileFramebufferKernelTests[StructMethod_stub]; 57 _kern_GetColorRemapMode[ScalarMethod_stub]; 66 _kern_SPLCSetBrightness[ScalarMethod_stub]; 67 _kern_SPLCGetBrightness[ScalarMethod_stub]; 68 _kern_SetParameter[Method_stub]; 69 _kern_SwapSetColorMatrix[StructMethod_stub]; 72 _kern_DisableNotifications[ScalarMethod_stub] _kern_EnableNotifications[ScalarMethod_stub]; 73 _kern_ChangeFrameInfo[ScalarMethod_stub]; 74 _kern_SupportedFrameInfo[Method_stub]; 75 _kern_FactoryPortal[StructMethod_stub]; 77 _kern_GetCurrentAbsoluteTime[ScalarMethod_stub]; 78 _kern_SetBlock[Method_stub]; 79 _kern_GetBlock[Method_stub]; 80 _kern_GetLinkQuality[ScalarMethod_stub]; 81 _kern_SwapCancelAll[ScalarMethod_stub]; 82 _kern_GetProtectionOptions[ScalarMethod_stub]; 83 _kern_CopyLayerDisplayedSurface[ScalarMethod_stub]; 84 _kern_SetContrast[StructMethod_stub]; 85 _kern_GetBufBlock[Method_stub]; 86 _IOMFBGainEncoderFinishEncoding[Method_stub]; UNKNOWN {}
  - => Kernel needs: an `/arm-io` child node with device_type "display-subsystem" (+ canvas-width/height) and an IOService of class **IOMobileFramebuffer** (subclass name match) attached under it, opened with type 0, implementing at least GetDisplaySize(8), IsMainDisplay(18), GetID(7), GetLayerDefaultSurface(3), SwapBegin(4)/SwapEnd(5 struct)/SwapWait(6), Enable/DisableNotifications(72), frame info(73/74), CopyLayerDisplayedSurface(83), plus IOSurface for the swapped buffers. NEXT: CoreAnimation's AppleDisplay/IOMFBDisplay usage of these (constructor, first swap, vsync), then IOSurface.framework's IOSurfaceRoot selectors.
- **GUI PLAN (decided 2026-10-16): CPU rendering + kernel IOMobileFramebuffer.** User: CPU rendering is fine for now (goal = prove the GUI runs), may later research an Apple-style GPU driver for the Adreno 618 -> keep display output and renderer separable. QuartzCore findings (symbols from the cache's .symbols subcache: `ipsw dyld symaddr research/dsc/dyld_shared_cache_arm64 --image QuartzCore`; strings: `ipsw dyld macho ... QuartzCore --strings`):
  - Renderers: `sw_new_context` (CA::OGL::SWContext, full CPU renderer incl. blur, images, IOSurface-backed surfaces, make_buffer_current(WindowServer::Surface)), `gles_new_context`, `metal_new_context`, `new_null_context`. Env knobs include CA_ENABLE_OGL, CA_DISPLAY_TYPE, CA_FORCE_LOCAL_SERVER, CA_FORCE_TIMER, CA_CANVAS_WIDTH/HEIGHT, CA_MAIN_DISPLAY_SCALE/ORIENTATION, CA_DISABLE_RENDER, CA_ALWAYS_RENDER (selection logic not traced yet).
  - `-[CAWindowServer _detectDisplays]` (0x1884e3150) iterates static tables `open_funcs`/`count_funcs` = AppleCLCDDisplay, AppleRGBOutDisplay, AppleWirelessDisplay only; each `count()` = `display_count_of_type(IOMFBDisplayType)` over **`IOMobileFramebufferCreateDisplayList()`**, `open(i)` = `create_display_of_type` -> `CA::WindowServer::AppleDisplay(CFString name, ..., IOMFBDisplayType)` (an IOMFBDisplay driven by IOMFBServer: vsync_callback, frame_info_callback, swaps). `CA::WindowServer::VirtualDisplay` exists but is never auto-detected (explicit API only). => the main display MUST come from an IOMobileFramebuffer kernel service.
  - NEXT: reverse IOMobileFramebuffer.framework: IOMobileFramebufferCreateDisplayList / IOMobileFramebufferOpen (service matching, display type property), the user-client selectors used by IOMFBServer (display size/modes, swap begin/set-layer/end with IOSurface ids, vsync notifications), then the IOSurface kernel side (IOSurfaceRoot user client: create/lookup/lock, memory mapping) that both IOMFB swaps and CA surfaces need. Kernel: SWEET IOMobileFramebuffer service that copies the swapped IOSurface to the 1080x2400 framebuffer at 0x9c000000.
- **logd fixed; backboardd = DISPLAY WALL (boot 0045n on v7, 21:08:57 UTC, frames VID_20261016_230850 00:55-01:28, slide 0x4c3ec000, `research/crash-0045n-v7.txt`).** No `CRASH logd` any more; new daemons run (runningboardd, WirelessRadioManagerd, networkserviceproxy, dasd, cloudpaird, magicswitchd, atc, askpermissiond, ManagedSettingsAgent, containermanagerd uses AKS 0/17). New: locationd sig 11 at CFRunLoopAddSource+132 (NULL source) from its main+0x2af138 in a dispatch_once. **backboardd** sig 6: abort <- std::terminate <- _objc_terminate <- dispatch_once <- main+0x9334 = the "start %{public}@..." wrapper (0x100009264) for **"window server"** (block 0x10000a770 -> dispatch_once body 0x10001d7f0 = StartWindowServer): MTLSetShaderCachePath, `[CAWindowServer serverWithOptions:@{kCAWindowServerDisableUpdatesOnMainDisplay: @YES}]`, `setRendererFlags:`, **`mainDisplay`** -> `displayId` -> `[CADisplay displayWithDisplayId:]`, setWindowServerDisplay:, bounds, pointScale, currentMode, preferredScale, nativeOrientation, touchScales... With no display, mainDisplay is nil and it throws. (HID system and GS start fine before it.) SpringBoard dies on the same missing display (FBSDisplayMonitor). QuartzCore display backends (from the cache's .symbols subcache, `ipsw dyld str`): `CA::WindowServer::AppleCLCDDisplay` (IOMobileFramebuffer hardware) and **`CA::WindowServer::VirtualDisplay`** (open(), new_server, clone_update). `CA_DISPLAY_TYPE` and `CA_FORCE_LOCAL_SERVER` strings exist in QuartzCore but have no direct xref (likely read via a table of CA_* env names). NEXT: find how CA::WindowServer::Server enumerates displays (IOMobileFramebuffer services vs VirtualDisplay / CA_DISPLAY_TYPE) and choose: (a) kernel IOMobileFramebuffer service + IOSurface, or (b) a VirtualDisplay rendered by CA's CPU path (CA::OGL::SW) and copied to the framebuffer.
- **watchdogd + CommCenter + identityservicesd fixed (boot 0045n on v6, 20:41:30 UTC, frames VID_20261016_224133 00:39-01:13, slide 0x20fec000).** `SWEET WDT: watchdogd sel 0 in 0/0 out 1/0 -> ok`, no watchdogd/CommCenter/identityservicesd crashes (CommCenter/identityservicesd now call AKS 0/17/7). usermanagerd boot task runs (UMD_INIT creates primary session uid 501 "mobile", personas 99 System and 199 Default registered with the kernel); `Failed to atomically swap writing file /private/var//keybags/usersession.kb: Operation not supported (45)` (HFS lacks the atomic swap rename; non-fatal so far). Remaining: SpringBoard (FBSDisplayMonitor, no display), backboardd (uncaught exception), mediaserverd, lockdownd (crash inside obfuscated code, main+0x4c1b4?), logd. **logd**: main+0x18160 = `BUG IN LIBTRACE: Failed to migrate directory` from 0x10001801c(dir 0): 0x100016538 requires the dir to exist with uid/gid/mode from the table at 0x10002df14 (0: /private/var/db/diagnostics 272:272 0751, 1: /private/var/db/uuidtext 272:272 0755, 2: /private/var/db/diagnostics/timesync 272:272 0755) plus a `.migrated` file, else XPC "operation 6" to a helper and crash. **Image v7** = v6 + those dirs/markers (also in mkiosroot.sh), SHA256 in `ios16-root-20H392-v7.img.sha256`, `.simg` ready. Boot with `shim/out/shim-boot-0045n.img`.
- **Exit-reason text works (boot 0044n, frames VID_20261016_221726 00:32-00:53, slide 0x22d5c000).** CommCenter/identityservicesd: `couldn't dlopen libobjc-trampolines.dylib: dlopen(/usr/lib/libobjc-trampolines.dylib, 0x0106): tried: '/usr/lib/libobjc-trampolines.dylib' (no such file, not in dyld cache)`: the file only exists in the OS cryptex and dyld does not search cryptexes at ignition_level=1. 19 cryptex files have no root counterpart (OS: DriverKit dyld cache + .symbols, VisualTestKit, libffi-trampolines, libobjc-trampolines, libstdc++ 6.0.9 + 2 symlinks; App: SafariSupport.bundle, AuthenticationServicesAgent, com.apple.Safari.History, passwordbreachd, safarifetcherd, webbookmarksd, webinspectord, webpushd) -> hard-linked (symlinks copied: Linux hfsplus cannot hard-link symlinks); `tools/mkiosroot.sh` does it generically. watchdogd still crashed: the `-wdt_no_pmu` / `/arm-io/wdt no-pmu` check (0x10000a01c) only runs when os_variant_has_internal_diagnostics; otherwise 0x100009b18 looks up IOServiceMatching("IOService") + IOPropertyMatch {IOPMUPrimary: 1} (NSConstantDictionary) and crashes if absent, then IORegistryEntrySetCFProperty(boot stage 0xff) (failure only logged). Patch **0045**: IOWatchdog sets IOPMUPrimary = 1 and accepts setProperties; CI `38961814194` -> `xnu/out-0045`. **Image v6** = v5 + the 19 cryptex links, SHA256 7c610c6a...297a, `ios16-root-20H392-v6.simg` (full flash needed). Boot image `shim/out/shim-boot-0045n.img` (0045 + sweet-0044hi.adt). Still open: SpringBoard (no display), backboardd (uncaught exception, reason none), mediaserverd (Fig NULL dict), logd (main+0x18160), lockdownd (main+0x4c1b4).
- **System survives daemon crashes (boot 0043p, video frames VID_20261016_215006 00:25/00:42/00:54).** With the v5 plist patch no panic: launchd keeps launching (runningboardd, powerd, tccd, healthd, peopled, cryptexd, routined, aksd, mediaremoted, familynotificationd, nanoprefsyncd, navd, cloudpaird, passd, amsaccountsd, accessoryupdaterd, wcd ...). Shared cache slide that boot 0x406b4000 (`research/crash-0043p.txt`). watchdogd still crashed at main+0xb82c from the PMU step: `-wdt_no_pmu` is only honored when os_variant_has_internal_diagnostics; customer builds read `no-pmu` from IODeviceTree:/arm-io/wdt (IORegistryEntrySearchCFProperty) -> mkadt adds /arm-io/wdt {no-pmu}. **cryptexd** sig 6: abort_with_payload <- os_crash_fmt <- `__darwin_arm_secure_boot_chip.cold.7` ("panic: failed to get crypto algorithm") <- `_img4_chip_select_personalized_ap`: reads /chosen use-ddi-secure-boot, allow-ecid-mismatch, crypto-hash-method ("sha1" | "sha2-384"), /chosen/asmb lp-smb0/1 -> mkadt adds crypto-hash-method "sha2-384". **identityservicesd** sig 6 = same `_objc_fatal` in imp_implementationWithBlock as CommCenter (block trampolines; message needed). lockdownd sig 5 at main+0x4c1b4. Patch **0044**: crash report adds `CRASH name reason ns N code X: text` (exit reason description = abort_with_payload text). CI `38959096811` -> `xnu/out-0044`, QEMU OK. Image `shim/out/shim-boot-0044n.img` = 0044 + `shim/out/sweet-0044hi.adt` (wdt no-pmu, crypto-hash-method) + cmdline (wdt=-1, no -wdt_no_pmu).
- **First symbolicated daemon crashes (boot 0043u on journaled v4, 19:38:53 UTC; video frame chat image 36; transcribed in `research/crash-0043u.txt`; shared cache slide 0x40d60000 for every process).** (Gemini's video transcription invented values, use frames only.) `tools/sweet-crash.py research/dsc/dyld_shared_cache_arm64 x research/crash-0043u.txt`:
  - **watchdogd** pc main+0xb82c (`_os_crash` trap helper) from 0x100009bb0 = set PMU boot stage via IORegistry (no PMU) -> fix: boot-args `wdt=-1 -wdt_no_pmu` (Apple's own test mode writes "%s wdt=-1 -wdt_no_pmu"; watchdogd logs "skipping setting PMU boot stage because -wdt_no_pmu found in boot-args or no-pmu found in EDT"). Kernel effect of wdt=-1: sched hygiene debug off, zone_exhausted_timeout -1 (harmless).
  - **SpringBoard** sig 5 in `-[FBSDisplayMonitor _initWithBookendObserver:transformer:]+1160` <- `+[FBDisplayManager sharedInstance]` <- `FBSystemShellInitialize` <- `SBSystemAppMain`: no main display. GUI WALL: display service (IOMobileFramebuffer / CoreAnimation display).
  - **backboardd** sig 6: abort <- std::terminate <- _objc_terminate (uncaught exception; message not shown).
  - **CommCenter** sig 6: `_objc_fatal` in `imp_implementationWithBlock` (from `+[_PFRoutines initialize]`, CoreData): objc block trampolines cannot be allocated -> likely kernel gap (trampoline page remap); will hit many processes.
  - **mediaserverd** sig 11: CFDictionaryGetValue(NULL) in FigNotificationListenerStartNotifications (routing session manager).
  - **logd** sig 5 at its main+0x18160 (bt main+0x9dfc); lockdownd sig 5 (not yet symbolicated).
  - Image v5 = v4 + launchd.plist (`/System/Library/xpc/launchd.plist`, contiguous at image offset 0x1e025f000, 1456980 bytes) with the 7 `_PanicOnCrash` keys renamed `_PanicOnCrasX` in place (raw image patch, no metadata change) -> `diff-v4-v5.simg` = 7 blocks; v5 SHA256 78f96974...185a. Boot image `shim/out/shim-boot-0043p.img` = 0043 + `wdt=-1 -wdt_no_pmu`.
- **0043 console crash reports (QEMU verified); image `shim/out/shim-boot-0043u.img`; NEXT: flash v4 + boot 0043u.** Boot 0042u (video photo IMG_20261016_211646): short exec lines work; watchdogd crashes with NO `SWEET WDT:` line (fails before its first IOWatchdog call: lookup or IOServiceOpen, or elsewhere); lockdownd, SpringBoard, mediaserverd, CommCenter, identityservicesd, backboardd, watchdogd all crash repeatedly ("Too many corpses being created" = corpse limit, no crash reports). AKS callers: lockdownd (0, 7), imagent/sleepd (0, 17, 7), backboardd (0, 17), UserEventAgent (0, 7, 102, 103 -> unsupported). Patch **0043**: `sweet_crash_log` (osfmk/kern/exception.c, called from proc_prepareexit for crash exits on the current proc) prints `CRASH name[pid] sig S code (exc<<32|code) sub X slide SR mh MH`, `CRASH name pc lr sp fp far`, `CRASH name bt` (10 fp frames); AKS sel 103 notify_state_is_set -> 0. CI `38954520419` -> `xnu/out-0043`. QEMU test: init forks, child `brk #1`: `CRASH launchd[2] sig 5 code 0x600000001 sub 0x1000004f0 slide 0x0`, pc correct, parent keeps running (pid 1 crashes panic before proc_prepareexit, so test with a child). `tools/sweet-crash.py CACHE ROOT [report]` symbolicates typed-in CRASH lines (`ipsw dyld a2s` with addr - slide; main binary offsets = addr - mh + 0x100000000).
- **v3 reflashed 18:50-18:55 UTC (`research/flash-userdata-v3b.log`, 24/24 OKAY); 0042u booted 19:01:17 UTC on the clean disk (`research/boot0042u-2.log`), SLOW MO VID pending (watchdogd failure reason).** ABL hangs on the first `fastboot boot` after every big flash; user re-enters fastboot. User gave standing approval to reflash/boot without asking (memory standing-flash-approval). Commits now end with `Co-Authored-By: dipa-studio <183933817+dipa-studio@users.noreply.github.com>` (user request; never a Claude trailer).
  - watchdogd flow: connect_to_kext (0x100005408): IOServiceGetMatchingService("IOWatchdog") fails -> "failed to discover" + _os_crash; IOServiceOpen(type 1) fails -> "IOServiceOpen failed with error : 0x%x" + _os_crash. Then sel 0 (out 1 scalar): 0 -> "userspace monitoring disabled", 0x100009bb0, sleep 2, exit(0); nonzero -> "userspace monitoring enabled", normal operation.
  - **Image v4 (JOURNALED):** `tools/mkiosroot.sh` now does `mkfs.hfsplus -J`, mounts with `-o loop,force`, adds the /System/Library/Caches/com.apple.dyld hard links (44) and /private/var/keybags/systembag.kb (0700/0600 root). Built from the IPSW dmgs (OS 087-86698-044, SystemOS 087-86593-047, AppOS 087-86715-047) -> `/run/media/dipa/android/ios-sweet-ipsw/ios16-root-20H392-v4.img` SHA256 fba4aeae...ec0f9 + `.simg`. Header: attr 0x80002100 (unmounted, journaled), journal info block 129, journal 8 MiB at 532480 flagged need-init. Linux `fsck.hfsplus -n` reports "Volume header needs minor repair" on any fresh journaled volume even after -y (quirk). QEMU: 64 MB journaled test root (`rd=md0 rootrw=1`, 0042 kernel): `hfs: Initializing the journal (joffset 0x3000 sz 0x80000)` -> mounted -> init runs, no panic. NEXT: flash v4 (full), boot 0042u.
- **SPRINGBOARD STARTS (boot 0041u 18:39:53 UTC, photo IMG_20261016_204142).** backboardd, bluetoothd, fairplayd.H2, SpringBoard (pid 111, crashed: "Too many corpses"), xpcproxy run; `SWEET AKS: backboardd sel 0 -> 0`, `sel 17 in 1/0 out 0/4096 -> 0`. Panic: watchdogd[113] exited, namespace 2 subcode 5 (SIGTRAP = its _os_crash): watchdogd crashes on purpose when IOServiceGetMatchingService("IOWatchdog") fails ("connect_to_kext() unexpectedly failed") or IOServiceOpen(type 1) fails ("IOServiceOpen failed with error"); IOWatchdog DOES register (QEMU msgbuf: `SWEET WDT: IOWatchdog registered`), cause not on screen yet -> need video. Note `wdt_test=no_user_checkin` makes watchdogd log "detected testing boot-args to not run, exiting" (path not reached here?). **HFS CORRUPTION:** `hfs_swap_BTNode: offset #0 invalid (0xBC1D) (blockSize 0x2000 numRecords 81)`, `node=19677 fileID=4` (catalog), `hfs_mark_inconsistent` repeated. Likely cause: non-journaled HFS + unclean panics while writing (0038e wrote a 2.7 GB core then panicked; every boot since ends in panic). Plan: reflash v3 (clean), longer term HFS journaling. Patch **0042**: one short `exec NAME` console line instead of the 3-line "Allowing spawn of iOS binary" notice; CI `38949451276` -> `xnu/out-0042`; image `shim/out/shim-boot-0042u.img` (same cmdline as 0041u).
- **LAUNCHD DAEMONS RUN (boot 0039u, 18:29:13 UTC, photo IMG_20261016_203052).** With `launchd_unsecure_cache=1` all boot tasks pass and launchd starts LaunchDaemons (pids > 100: identityservicesd 114 and lockdownd 106 crash, "Too many corpses being created"). Fatal: `watchdogd: ERROR: failed to discover watchdog KEXT service` -> exit (namespace 2 = signal, subcode 5) -> `_PanicOnCrash` panic. watchdogd: IOServiceMatching("IOWatchdog"), IOServiceOpen type 1, IOConnectCallScalarMethod sel 0/1 (check in)/3/4 (disable/enable userspace monitoring)/5, IOConnectCallStructMethod sel 2 (1 KiB in) and 9 (small out); VM path ("detected virtual machine environment and no watchdog KEXT found, exiting...") only when it detects a VM. Console also flooded with `hfs: set hardlink bit on vol=iOSRoot cnid=321318` (Linux-made hard links lack kHFSHasLinkChainBit; repaired only in memory on each lookup). Patches **0040** (`iokit/Kernel/arm/SweetWatchdog.cpp`: IOWatchdog + IOWatchdogUserClient, all selectors succeed with zeroed outputs, each logged once as `SWEET WDT: ...`) and **0041** (sweet_hfs hfs_catalog.c: the three link-repair printfs limited to 8 per boot); CI `38948245372` PASSED -> `xnu/out-0041` (QEMU regression OK). Image `shim/out/shim-boot-0041u.img` (0041 + sweet-0038hi.adt + ufsrw rootrw + launchd_unsecure_cache=1) booted 18:39:53 UTC (`research/boot0041u.log`), photo pending.
- **v3 FLASHED + keybag passes; next wall AMFI (launchd_cache_loader).** User said "flash, nothing to lose": `fastboot -S 512M flash userdata ios16-root-20H392-v3.simg` 17:51:52-17:57:01 UTC, 24/24 chunks OKAY (`research/flash-userdata-v3.log`). userdata = v3 (SHA256 fa84274c...22df) until the next rw boot. ABL fastboot then hung ("Sending" forever, `reboot bootloader` timed out) until the user re-entered fastboot by hand (common Xiaomi ABL crash). Boot 0038e 18:06:15 UTC (`research/boot0038e-3.log`), photos IMG_20261016_200812/200838: keybag OK, then boot tasks tzinit (`Bad zoneinfo link`, resets to system partition, OK), finish-restore, finish-demo-restore, sysstatuscheck, prng_seedctl (`failed to load kernel prng seed`, `failed to load virtual random (-147)`, AllowCrash), auearlyboot, then **launchd_cache_loader: `abort: Unable to find AMFI`** -> 2.7 GB core written to /cores in 91 s -> launchd panic `launchd_cache_loader[22] exited -- exit reason namespace 7 subcode 0x1`. launchd_cache_loader: SecStaticCodeCheckValidity of /System/Library/xpc/launchd.plist with detached .sig, then IOServiceMatching("AppleMobileFileIntegrity") + IOServiceOpen type 0 + IOConnectCallMethod sel 6 (1 scalar = 1, struct in = cdhash) = trust the cdhash, then sends the cache to launchd. Boot-arg `launchd_unsecure_cache=1` skips signature + AMFI ("Using unsecure cache"); the value is parsed with strtoul base 10 (helper 0x100002da8), so a path = 0 = off: boot 0039w (18:17:13 UTC, `=/System/Library/xpc/launchd.plist`, photo IMG_20261016_202008) still aborted `Unable to find AMFI` (core dump now skipped: `Failed to generate core file ... error 14`, so 0039 works). Image `shim/out/shim-boot-0039u.img` uses `launchd_unsecure_cache=1`. Patch **0039**: do_coredump = 0 on SWEET (kern.coredump sysctl still works); CI `38945267341` -> `xnu/out-0039` (_do_coredump now in __common). Image `shim/out/shim-boot-0039w.img` = 0039 + sweet-0038hi.adt + ufsrw rootrw + `launchd_unsecure_cache=/System/Library/xpc/launchd.plist`. TODO later: real AppleMobileFileIntegrity IOService (sel 6 trust cdhash etc.).
- **Image v3 ready, awaiting user "flash".** Boot 0038w 17:38:10 UTC, photo (chat image 30): `SWEET AKS: keybagd sel 0 -> 0x0`, `sel 14 out 1/0 -> 0x0` (x2), `MKB_INIT: mount is with NO CPROTECT ... does not support Data Protection`, `System Keybag loaded`; then keybagd still opens /private/var/keybags/systembag.kb (0x100012d3c, for BackupKeyBagKeys) -> ENOENT, `no-effaceable-storage` not set -> `Can't load the keybag. tears in rain... Time to die` -> `FATAL KEYBAG ERROR: kb_load` -> reboot -> Halt/Restart Timed Out panic. Fix: ADT `/defaults/no-effaceable-storage` (mkadt.py; `shim/out/sweet-0038hi.adt`, `research/q0038-hi.adt`, QEMU OK) + file `/private/var/keybags/systembag.kb` (0600 root, dir 0700; XML plist {KeyBagKeys: data}). **v3 image** `/run/media/dipa/android/ios-sweet-ipsw/ios16-root-20H392-v3.img` = v2 + that file, fsck OK, SHA256 fa84274c...22df; `ios16-root-20H392-v3.simg` (img2simg: zero blocks become FILL chunks, so a full flash overwrites every block the rw boots changed). Flash: `fastboot -S 512M flash userdata ios16-root-20H392-v3.simg`, then boot `shim/out/shim-boot-0038e.img` (0038 + sweet-0038hi.adt + ufsrw=1 rootrw=1).
- **0038 AppleKeyStore (CI 38938744130 PASSED -> `xnu/out-0038`; QEMU msgbuf: `SWEET AKS: AppleKeyStore registered (no passcode, unlocked)`; phone image `shim/out/shim-boot-0038w.img` booted 17:38:10 UTC, `research/boot0038w.log`, photo pending).** QEMU full kernel log trick (fb.txt is only the last screen): `llvm-nm KERNEL | grep _msgbufp` -> `--hmp "x /1gx ADDR"` gives struct msgbuf address (static, 0xfffffe0007b56678 on 0038) -> `--hmp "x /3gx STRUCT"` gives bufc (3rd quad) -> `--hmp "memsave BUFC 0x20000 \"FILE\""` (quote the file name), `tr -d "\0" < FILE`. Same inputs give the same addresses. Boot 0037w 17:08:35 UTC, photo IMG_20261016_191052: bindfs fixed mount; mount-phase-1/2 pass; `cc_fips_test` boot task: all corecrypto FIPS POST tests PASSED in userspace; then keybag boot task `keybagd --init`: `MKB_INIT: FATAL KEYBAG ERROR: failed to load system bag`, `Could not get options entry from the device tree` (x2, IODeviceTree:/options = NVRAM, non-fatal), `REBOOTING INTO RECOVERY MODE` -> reboot -> panic `Halt/Restart Timed Out @IOPlatformExpert.cpp:884` (no restart path on SWEET).
  - keybagd (static libaks): load_devicebag (0x100012c30) calls aks_get_system (sel 14, 0-1 scalar in, 1 out) and loads /private/var/keybags/systembag.kb only if the result is 0xe00002f0 (NotFound); any other error -> fatal; SUCCESS -> skip the file (userspace-reboot path). systembag.kb is a plist {KeyBagKeys}; decrypted with effaceable storage unless IODeviceTree:/defaults has `no-effaceable-storage`. Image has no /private/var/keybags. has_data_protection: statfs of /private/var; no cprotect on our HFS -> device-bag volume mapping skipped.
  - libaks connection: IORegistryEntryFromPath / IOServiceMatching("AppleKeyStore"), IOServiceOpen type 0, then selector 0 (no args) must succeed.
  - **AppleKeyStore selector map (iOS 16.7 AppleKeyStore.framework, via `ipsw dyld disass`):** 0 open, 2 create_bag, 3 save_bag, 4 unload_bag, 5 set_system_with_passcode, 6 load_bag, 7 get_lock_state (1 in, 1 out; bit 2 = unlocked since boot), 9 unlock_device, 10 wrap_key, 11 unwrap_key, 12 unlock_bag/test_stashed_kek, 13 lock_bag, 14 get_system, 15 change_secret_se, 16 internal_state, 17 get_device_state (1 in, struct out <=4K: DER SET of SEQUENCE{UTF8 key, INTEGER}: ss state, sls lock_state (MKBGetDeviceLockState returns it), sb backoff, sbo, sfa failed attempts, sfao, sgs generation, sas assertions, sgpe grace, srcd countdown, sr reserved), 18 recover_with_escrow_bag, 19 obliterate_class_d, 20 drain_backup_keys, 21/22 set/clear_backup_bag, 23 get_bag_uuid, 24 rewrap_key_for_backup, 26/27 assert_hold/drop, 30/31 set/get_configuration, 33-37 stash, 38 auth_token_create, 40 generation, 41 fdr_hmac_data, 42 verify_password, 43 _aks_operation, 44 remote_session, 49/50 signing keys, 51/53/54 stash enable/persist/escrow, 55 unload_session_bags, 57/58 remote peer, 59-62 smartcard, 63 migrate_s_key, 65 set_keybag_for_volume_with_cookie_persona, 66/67 sync bags, 68 copy_volume_cookie_persona, 69-73 se_*, 74-79/84/85/99 fv_* (FileVault/VEK), 80/81 absinthe, 82 make_public_backup_bag, 83 drop_auxiliary_auth, 86 kext get/set options, 87 invalidate_bag, 88-91/94/95/106/107 se_*, 92 lower_iteration_count, 93 get_internal_info, 96-98/117 keybag_persona create/list/delete, 100/101 assert promote/consume, 102/103 notify_state set/is_set, 104 fairplay, 105 change_secret_epilogue, 108 delete_xart_leak, 110-113 backup volume, 114 sealed_hashes_set, 115 prewarm_sps, 118-128 AKSIdentity*/AKSGetLastUser.
  - Patch **0038**: `iokit/Kernel/arm/SweetKeyStore.cpp` (class AppleKeyStore on IOResources, IOUserClientClass AppleKeyStoreUserClient; personality in KernelConfigTables.cpp): 0/4/5/9/12/13/26/27/55/102 success, 14 -> handle 0, 7 -> 0x4, 17 -> DER state (ss 4, sls 0), others kIOReturnUnsupported; logs `SWEET AKS: <proc> sel N arg0 in a/b out c/d -> ret` for every call.
  - Tools: shared cache copied to `research/dsc/` (git-ignored; ipsw needs a writable dir for its .a2s symbol cache); `ipsw dyld disass research/dsc/dyld_shared_cache_arm64 --image AppleKeyStore|MobileKeyBag`; scratchpad `annot2.py BIN DIS FIXUPS` annotates llvm-objdump output with strings and import names (`ipsw macho info --fixups`).
- **0037 bindfs (phone boot 0037w pending photo).** Boot 0036mw 16:57:47 UTC, photo IMG_20261016_190102: WRITABLE ROOT WORKS: `/dev/ufsroot0 on / (hfs, local, noatime)` after mount_hfs update (GetMasterBlock EBUSY harmless), coredump of mount written to /cores (rw). Then `mount: failed to mount /private/preboot/5CBE3601.../usr/standalone/firmware -> ...: Operation not supported by device (19)` -> exit 74 -> launchd panic `mount[2] exited`. Cause: the macOS-derived config had nullfs but no bindfs (ENODEV = unknown fs type). Caller passes env 0 -> bind not required, ENOENT (missing source dir) tolerated. Patch **0037** adds `bindfs` to FILESYS_BASE in MASTER.arm64.sweet; CI `38936550483` -> `xnu/out-0037` (bindfs_vfsops present; QEMU probe regression OK). Image `shim/out/shim-boot-0037w.img` (0037 + sweet-0036hi.adt + ufsrw=1 rootrw=1) booted 17:08:35 UTC (`research/boot0037w.log`). NOTE: userdata has now been modified by rw boots; it no longer equals the v2 image, so sparsediff with v2 as OLD is not safe any more (full reflash or a new baseline needed).
- **0036 phone: launchd boot tasks run; mount -P 1 needs /chosen/boot-manifest-hash.** Boot 0036hr 16:15:32 UTC, photo IMG_20261016_185236: platform check passes; fsck boot task runs (`fsck: not booting main or diagnostic OS. Skipping fsck on OS container`); mount-phase-1: `failed to get filesystem info` x2 (no IODeviceTree:/filesystems/fstab, non-fatal), `mount: data volume missing, but not required in env: 0`, mount_hfs update of /: `GetMasterBlock: Error 16 opening /dev/ufsroot0` (EBUSY, mounted block dev, non-fatal) then mount() EROFS (read-only boot) -> `mount: / failed with 1`; then `failed to get boot-manifest-hash` -> errx exit 66 -> launchd panic `mount[3] exited`. /sbin/mount: fn 0x100005f90 reads IODeviceTree:/chosen boot-manifest-hash (hex), bindfs-mounts /private/preboot/<HEX>/usr/standalone/firmware (ENOENT tolerated unless required). `tools/mkadt.py` now adds `boot-manifest-hash` = SHA-384("sweet boot manifest") (5CBE3601...5205). ADTs `shim/out/sweet-0036hi.adt`, `research/q0036-hi.adt` (QEMU probe OK, csops 0x26000001). Image `shim/out/shim-boot-0036mw.img` (0036 + new ADT + ufsrw=1 rootrw=1), booted 16:57:47 UTC (`research/boot0036mw.log`): FIRST WRITABLE BOOT of userdata (restore source: v2 image on SSD).
- **0036 CS_SIGNED (phone boot 0036hr pending photo).** Phone boot 0035hr 2026-10-16 15:57:02 UTC (`research/boot0035hr.log`, photo IMG_20261016_180249): highmem works on hardware; shared cache maps (trust-cache warnings only), Apple launchd runs (`Darwin Bootstrapper Version 7.0.0`, `entering ondemand mode`), starts boot task fsck, then userspace panic `boot task is not a platform binary (fsck, /sbin/fsck)`. launchd+0x3fea0: `csops(pid, CS_OPS_STATUS)` must have bit 0x04000000. Cause: nothing set CS_SIGNED (AMFI does it in vnode_check_signature), so csproc_get_blob() returns NULL for every process and csops never reports CS_PLATFORM_BINARY (also breaks per-process cdhash/entitlement queries). QEMU probe init (`csops` status printer, scratchpad csq/) on 0035: `0x02000001`; patch **0036** (`*cs_flags |= CS_SIGNED` in the SWEET AMFI hook), CI `38929635791` -> `xnu/out-0036`: `0x26000001`. Images `shim/out/shim-boot-0036hr.img` / `-0036hw.img` (same cmdlines as 0035). 0036hr booted 16:15:32 UTC (`research/boot0036hr.log`). Next launchd boot tasks (embedded __config plist): fsck -qL and mount -P 1/2 (RequireSuccess); no /etc/fstab on the image.
- **0035 ENTITLEMENTS + PLATFORM BINARIES (QEMU verified).** `xnu/patches/0035-sweet-amfi-entitlements-platform-binaries.patch`: new `iokit/Kernel/arm/SweetEntitlements.cpp` (OSObject subclass: OSDictionary from OSUnserializeXML of the signature's XML entitlements + original XML for CS_OPS_ENTITLEMENTS_BLOB); `bsd/kern/sweet_amfi.c` answers queryEntitlementBoolean/String(+WithProc, string also matches array members), copyEntitlementAsOSObject(+WithProc, retained), asdict (retained), get_xml (kalloc_data copy); built-in MAC policy "SWEET AMFI" (registered from bsd_init before vfs/exec) with mpo_vnode_check_signature: every signed binary on the MNT_ROOTFS mount gets CS_PLATFORM_BINARY (stand-in for AMFI's static trust cache: iOS system binaries are ad-hoc, cd_flags 0x2, platform byte 0), and attaches entitlements ONLY for the writable copy (cs_blob != csb_ro_addr; revalidation passes the RO blob). LESSON: first version attached in adjustContextWithoutMonitor -> QEMU `unable to adjust OSEntitlements context without monitor: 53` because ubc_cs_convert_to_multilevel_hash (4K-page signatures on 16K kernel) sets csb_entitlements_blob = NULL; ALL iOS 16 binaries (launchd, backboardd, SpringBoard) use 4K code pages, so this would have broken launchd on the phone. Boot-arg `sweet_amfi_debug=1` logs `SWEET AMFI: <ident>: N entitlements (test: ...)`. `tools/mkinit.py OBJ OUT [ENTS.plist]` adds an XML entitlements blob (special slot -5; default output byte-identical). QEMU `research/q0035-ent` (RAM disk `research/root-hfs-ent.img`, init with 3 test entitlements, highmem): `org.sweet.init: 3 entitlements (test: bool 1 string 1 array 1)` then init PID 1. MAC policies loaded: 0034 = 1, 0035 = 2 (QMP `mac_policy_list`). CI `38909807230` -> `xnu/out-0035`. Phone images: `shim/out/shim-boot-0035hr.img` (highmem, ro), `-0035hw.img` (highmem, +ufsrw=1 rootrw=1), `-0035r.img` (low mem fallback).
- **PHONE TEST ORDER (updated):** 0035hr -> if instant reset, 0035r -> then 0035hw.

- **HIGHMEM: XNU in the upper DDR bank, ~3.95 GiB (was 1.2 GiB).** Live FDT memory = <0x80000000 2G> + <0x1_00000000 0xfcc00000>; all fixed reserved-memory carve-outs are in the low bank (highest: ramdump_fb 0xaf000000, rmtfs ~0xfde01000), dynamic pools have alloc-ranges <= 0xffffffff, UFS node has no `iommus` (Linux DMAs anywhere). `tools/mkadt.py --highmem` sets /chosen dram-base 0x100000000 dram-size 0xfcc00000; `tools/mkpayload.py` now takes phys_base/mem_size from the ADT (default payloads byte-identical, verified); `tools/qemu-sweet.py` sizes -m from the payload (8G for highmem). Patch **0034** (`0034-sweet-ufs-dma-above-4g.patch`): UFS refuses DMA memory above 4G without UFSHCI CAP.64AS (bit 24), logs `DMA at 0x...`. CI `38905889883` success -> `xnu/out-0034`. **QEMU verified** (`research/q0034-hi`, ADT `research/q0034-hi.adt` --qemu --highmem, HFS RAM disk): phys_base 0x100000000, init PID 1 heartbeat, no panic; `max_mem` = `mem_size` = 0xfcc00000 read via QMP (`research/q0034-hi-mem`). Phone images: `shim/out/shim-boot-0034hr.img` (read-only) / `-0034hw.img` (+ufsrw=1 rootrw=1), ADT `shim/out/sweet-0034hi.adt` (asmb SIP + sweet-ufs + highmem). PHONE RISK: unknown runtime TZ/XPU protection in the upper bank would show as an instant reset; fall back to 0033r/w. Watchdog ruled out for the overnight reset: msm-watchdog bark is 20 s (qcom,bark-time 0x4e20) yet panic screens stay up for many minutes.

- **Offline research 2026-10-16 (user away, phone unavailable). Images rebuilt** `shim/out/shim-boot-0033r.img` / `-0033w.img` now also carry `wdt_test=no_user_checkin`. NEXT ON PHONE: boot 0033r (expect past in6_nigroup), then 0033w (first writes: rw root fixes HFS link-chain bits itself and gives /var for launchd sockets /var/run/syslog, /var/run/lockdown.sock).
- **launchd.plist** (`/System/Library/xpc/launchd.plist`, compiled; 532 daemons, 66 RunAtLoad/KeepAlive, list in scratchpad `early-daemons.txt`). `_PanicOnCrash` daemons: containermanagerd/usermanagerd (InternalOnly), lockdownd/remoted/trustd/remotepairingdeviced (AutomationOnly), **watchdogd unconditional** (KeepAlive SuccessfulExit=false). watchdogd needs IOKit `IOWatchdog` kext service; if absent it exits only when `kern.hv_vmm_present` (ADT `/defaults/vmm-present`, hvg_sysctl.c) or with boot-arg `wdt_test=no_user_checkin` ("detected testing boot-args to not run, exiting"; reads kern.bootargs). Using the boot-arg (vmm-present would change many daemons; keep as an option).
- **GUI path research (QuartzCore in the shared cache, `ipsw dyld str CACHE STR`, ~10 s/search):** CA::WindowServer has IOMFBServer/IOMFBDisplay (Apple DCP/IOMobileFramebuffer), AppleCLCDDisplay, AppleRGBOutDisplay, **VirtualServer/VirtualDisplay** and **MemorySurface**, EAGLServer. Renderers: CA::OGL::MetalContext, GLContext and a **CPU software rasterizer CA::OGL::SW** (samplers/blend modes; "image is too large for software renderer"). Env knobs: `CA_ENABLE_OGL`, `CA_DISPLAY_TYPE`, `CA_FORCE_LOCAL_SERVER` (249 CA_* vars). Hypothesis (unverified): backboardd's render server could run a VirtualServer/MemorySurface with the SW renderer and we copy the surface to the ABL framebuffer -> needs disassembly of CA::WindowServer server creation. Expected other GUI walls: IOSurface (closed-source kext; needs a reimplementation), IOMobileFramebuffer user client, IOHID touch events, AppleKeyStore/keybag (SEP) for lock state, MobileGestalt answers (AppleCLCD etc.).

- **0032r RESULT (boot 05:07:50 UTC, `research/boot0032r.log`, photo IMG_20261016_071200): SHARED CACHE MAPPED, LAUNCHD RUNS.** With SIP relaxed (ADT asmb) the `not in trust cache` lines are only warnings for every subcache (.31 ... .42.dyldlinkedit); no SIP rejection; libSystem loads; launchd configures networking (`skip attaching fsw to lo0 using legacy TX model`) -> kernel data abort far 0x28 in `SHA1Init` (symbolized as sha1_init) from `in6_nigroup` (IPv6 on lo0): g_crypto_funcs NULL. Kernel addresses are unslid: `~/swift/usr/bin/llvm-symbolizer --obj=KERNEL ADDR` works directly.
- **0032** BearSSL SHA-1 (`0032-sweet-bearssl-sha1.patch`), **0033** BearSSL SHA-384/512 (`0033-sweet-bearssl-sha384-sha512.patch`, BearSSL ctx stored in SHA512_CTX, static-asserted to fit; ubc_subr.c uses SHA-384 for code directories). `0020-stage-bearssl.sh` now also stages hash/sha1.c, hash/sha2big.c, codec/{dec,enc}{32,64}be.c. CI `38854909053` success (0032-only run `38854802073` superseded). Kernel `xnu/out-0033` (SHA1Init -> _br_sha1_init verified by disassembly; nm symbols have a leading underscore). Images (ADT sweet-0032): `shim/out/shim-boot-0033r.img` (read-only), `shim-boot-0033w.img` (+ufsrw=1 rootrw=1). Still NULL g_crypto_funcs users: des, chacha20poly1305, rsa, aesxts, rand, flow_divert.
- `research/check-patch-order.py` now skips patches touching CI-staged sweet_hfs sources (0031) instead of stopping.

- **0031r RESULT (boot 05:03:52 UTC 2026-10-16, `research/boot0031r.log`, photo IMG_20261016_070508): SHARED CACHE FOUND.** dyld now opens `dyld_shared_cache_arm64` (v2 image hard links), kernel refuses to map it: `shared_region: ... map(...'dyld_shared_cache_arm64'): not in trust cache` -> `vnode is not SIP-protected` (vm_unix.c: macOS arm64 path needs trust cache, else root-owned + SF_RESTRICTED unless CSR_ALLOW_UNRESTRICTED_FS) -> `dyld cache '(null)' not loaded: syscall to map cache into shared region failed` -> libSystem not loaded -> coredump to /cores fails error 30 (EROFS) -> panic initproc failed -> "MACH Reboot" (spins; screen kept). Lots of `hfs: set hardlink bit on vol=iOSRoot cnid=... linkid=...` spam (Linux-made hard links lack the link-chain bit; read-only mount cannot persist the fix). FIX: ADT `/chosen/asmb` with `lp-sip0`=0x6f (u64; incl. CSR_ALLOW_UNRESTRICTED_FS) and `lp-sip1`=1 (unauthenticated root), `tools/mkadt.py` -> `shim/out/sweet-0032.adt`. Images with kernel 0031: `shim/out/shim-boot-0032r.img` (read-only) and `shim-boot-0032w.img` (+ufsrw=1 rootrw=1).

- **2026-10-16 morning:** userdata now = **v2** image (`diff-v1-v2.simg` flashed 21:06:50 UTC 2026-10-15, OKAY, `research/flash-userdata-diff-v2.log`); future diffs use `ios16-root-20H392-v2.img` as OLD. Booted `shim-boot-0029k.img` (ignition_level=1) right after (`research/boot0029k-v2.log`); **no photo** (user asleep). Next morning the phone was in PixelOS recovery = some hardware reset (ABL then booted Android, which cannot use userdata). OBSERVATION: our kernel cannot reset the SoC itself (`PE_halt_restart` is never set; reboot/halt print "MACH Reboot"/"CPU halted" and spin), so the reset came from outside XNU: Qualcomm watchdog or a TZ/XPU violation. Unknown which; re-boot 0029k and watch/video until the reset. Do NOT tap factory reset/format data in recovery (would wipe the iOS image).
- **0030** (`xnu/patches/0030-sweet-ufs-writes.patch`, CI `38852655542`): UFS WRITE(10) + read-modify-write for partial 4 KiB blocks + SYNCHRONIZE CACHE (DKIOCSYNCHRONIZE), only with boot-arg `ufsrw=1`; `ufs_write_blocks` re-checks partition bounds before every write (only place data goes out).
- **0031** (`xnu/patches/0031-sweet-read-write-root.patch`, CI `38852837176`): boot-arg `rootrw=1` clears MNT_RDONLY before the root mount (no data volume on sweet: /private/var is on the root; image has no /etc/fstab); Apple HFS accepts a dirty non-journaled ROOT read-write on SWEET (logs "mounting dirty non-journaled root read-write"). Later: journaled HFS for crash safety. Kernel `xnu/out-0031` (CI `38852837176` success, 5m31s; 0030 run cancelled by the newer push). Boot images (phone ADT `sweet-0028.adt`, ramdisk byte-matched): `shim/out/shim-boot-0031r.img` = 0029k args (read-only, ignition_level=1) and `shim/out/shim-boot-0031w.img` = same + `ufsrw=1 rootrw=1`. PLAN: boot 0031r first and film until the reset (diagnose overnight reset), then 0031w (first ever writes to userdata; v2 image on the SSD is the restore source). `research/check-patch-order.py` cannot check 0031 (staged sweet_hfs files are not in its index); CI stage scripts run first, so CI is the check.

- **ignition_level=1 result** (boot 21:01:39 UTC, `research/boot0029k.log`, photo IMG_20261015_230308): preboot/cryptex stages skipped (need >= 2/3), `dylib_cache: finding shared cache on system volume: ignition level = 1, search root fd = 4, subpath = System/Library/Caches/com.apple.dyld/` -> not found -> `ignition boot failed: 19` -> no shared cache -> libSystem not loaded. FIX IN PROGRESS: image v2 = copy of the flashed image + `/System/Library/Caches/com.apple.dyld/` with HARD LINKS to the 44 cryptex cache files (no extra space; avoids symlink-following doubts), then `tools/sparsediff.py ios16-root-20H392.img ios16-root-20H392-v2.img diff.simg` and flash only the diff. Boot with `ignition_level=1` (shim-boot-0029k.img).
- **ignition_level=0 result** (boot 20:58:07 UTC, `research/boot0029j.log`, photo IMG_20261015_230037): all stages skipped as "ignition level insufficient" (hello/preboot/cryptex1 sniff >= 2, select os cryptex path/graft >= 3, **dyld_cache >= 1**), `ignition boot failed: 89`, "ignition partially disabled", then same `Library not loaded: /usr/lib/libSystem.B.dylib (no such file, no dyld cache)`. => dyld gets the shared cache directory from ignition's dyld_cache stage. Next: `ignition_level=1` (`shim/out/shim-boot-0029k.img`) to skip preboot/cryptex stages but run dyld_cache; its log "finding shared cache on %s ... subpath = %s" will show where it searches. If it searches rootfs /System/Library/Caches/com.apple.dyld, add a symlink there (image rebuild; consider a diff-only sparse flash tool to avoid rewriting 12 GB).
- **APPLE dyld/launchd RUNNING (libignition) with `unentitled_ios_sim_launch=1`** (boot 20:53:24 UTC, `research/boot0029i.log`, photo IMG_20261015_225617): kernel prints "Allowing spawn of iOS binary ... boot-arg set to true"; `shared_region: ... check_np ... vm_shared_region_start_address() failed` (no region yet, normal); dyld's built-in **libignition** (Darwin Ignition Sequence 1.0.0, libignition-51~1974; prints rd=ufsroot0, hardware target sweet, ignition level 0x5, platform 0x2, boot spec local, 7 stages): `hello from launchd.1` -> `preboot: mounting preboot` -> `failed to lookup preboot: 25` (ENOTTY: looks for a separate Preboot volume by role) -> ignition fails -> dyld `Library not loaded: /usr/lib/libSystem.B.dylib ... (no such file, no dyld cache)` -> launchd exit -> panic initproc failed. dyld boot-args found via strings: `ignition_level`, `ignition_force_dylib_root` (forced rootfs/livefs/cryptex fallback), `ignition_halt_after`, `ignition_live_app_graft`; dyld cache search paths include /System/Cryptexes/OS, /System/Volumes/Preboot/Cryptexes/OS/, /private/preboot/Cryptexes/OS/ (present in our image). Next try `ignition_level=0` (`shim/out/shim-boot-0029j.img`).
- **APPLE launchd EXECUTED FROM UFS (2026-10-15).** Flashed iOS image: `img2simg` -> `ios16-root-20H392.simg` (12.1 GB) then `fastboot -S 512M flash userdata ...simg` (24 chunks, 307 s, `research/flash-userdata-ios16.log`; a raw-image flash was killed by earlyoom at 2.6 GB RSS - always flash the sparse image). ABL fastboot hung on getvar after the flash; power+vol-down fixed it. Boot 0029u 20:49:04 UTC (`research/boot0029u-ios16.log`), photo IMG_20261015_225134: `hfs: mounted iOSRoot` -> load_init_program /sbin/launchd -> panic `unexpected SIGKILL of launchd (CS_KILLED) with reason -- namespace 9 code 0xe` = OS_REASON_EXEC / EXEC_EXIT_REASON_WRONG_PLATFORM: our kernel is XNU_TARGET_OS_OSX, iOS-platform binaries are "alien" and refused unless spawn attr platform set or DEVELOPMENT TUNABLE `unentitled_ios_sim_launch`. Next try: same kernel, cmdline + `unentitled_ios_sim_launch=1` (`shim/out/shim-boot-0029i.img`). LONGER TERM: macOS-config kernel marks iOS maps alien (vm_map_mark_alien) and differs from iOS in many policies; an iPhoneOS-config kernel build may eventually be needed.
- **iOS 16 ROOT IMAGE BUILT:** `/run/media/dipa/android/ios-sweet-ipsw/ios16-root-20H392.img` (16 GiB case-sensitive HFS+, label iOSRoot, 12 GB used, fsck OK after `fsck.hfsplus -y` rewrote 32 non-ASCII localized WorkflowKit Shortcut names Linux decomposes differently). Built by `tools/mkiosroot.sh OS.dmg SYSTEMOS.dmg APPOS.dmg OUT.img [SIZE]` (needs sudo; apfs-fuse as root; OS dmg is UDIF -> link must end .dmg). Contents: iPhone X 20H392 OS root + SystemOS cryptex at /private/preboot/Cryptexes/OS (so /System/Cryptexes/OS -> cache, 44 files, dyld_v1 arm64) + AppOS at .../App. /sbin/launchd and /usr/lib/dyld root:wheel 0755. NEXT: (confirm) `fastboot flash userdata ios16-root-20H392.img` (auto-sparse), boot 0029u (rd=ufsroot0) -> Apple launchd attempt.
- **MILESTONE ON HARDWARE: BOOT FROM INTERNAL FLASH.** 0029 CI `38797924912` PASSED, `xnu/out-0029` SHA256 `a68bc847...2a37`. Image `shim/out/shim-boot-0029u.img` (payload-0029u = 0029 kernel + `shim/out/sweet-0028.adt` + `rd=ufsroot0`, NO RAM disk). Boots 20:01:34 and 20:12:37 UTC (`research/boot0029u*.log`), photo IMG_20261015_221403: `SWEET UFS: "userdata" on LUN 0: first block 0x2b8c00, 109643 MiB, read-only` -> `BSD root: ufsroot0, major 1, minor 0` -> `hfs: mounted SweetRoot on device b(1, 0)` -> `SWEET: root volume is not authenticated (error 25); continuing unsealed` -> `load_init_program ... /sbin/launchd` -> `*** SWEET userspace: init running as PID 1 ***` -> heartbeat (ran for minutes unattended). userdata currently holds the 8 MB `research/root-hfs.img`. NEXT: build a multi-GB HFS+ image with the iOS 16 (iPhone X 20H392) userland (OS rootfs + SystemOS cryptex contents incl. dyld shared cache at /System/Library/Caches/com.apple.dyld; preserve modes/owners/symlinks; decompress LZBITMAP via apfs-fuse), flash it to userdata (sparse, needs user OK), then try Apple's dyld/launchd. Driver is read-only (root mounts RDONLY), fine for first launchd attempts.
- **userdata FLASHED with the 8 MB HFS test volume** (user said "flash it", 2026-10-15 19:53:17 UTC, `research/flash-userdata-hfs-test.log`: `fastboot flash userdata research/root-hfs.img` OKAY; pre-checks: one sweet device, partition-size:userdata 0x1AC4BFB000, partition-type f2fs, image fsck OK, SHA256 3626ea69...). Android userdata is now destroyed (expected/approved). Boot 0028u at 19:53:20 (`research/boot0028u-hfs.log`), photo IMG_20261015_215541: `BSD root: ufsroot0` -> **`hfs: mounted SweetRoot on device b(1, 0)` from internal UFS** -> panic `rootvp not authenticated after mounting @bsd_init.c:931` (arm64 macOS-config requires FSIOC_KERNEL_ROOTAUTH sealed root for non-ramdisk roots). Patch **0029** (`dd1c284`): SWEET logs `SWEET: root volume is not authenticated (error N); continuing unsealed` instead of panicking (Apple configs keep the panic; pivot_root still requires auth). CI **`38797924912`** running. Next: download out-0029, phone image with sweet-0028.adt + rd=ufsroot0 (no RAM disk), boot -> expect init from UFS.
- **UFS ROOT DRIVER VERIFIED ON HARDWARE (read-only).** 0028 CI `38796139570` PASSED, `xnu/out-0028` SHA256 `8b981640...9da6`; QEMU HFS RAM-disk regression `research/q0028-hfs` still runs init. Phone boot 2026-10-15 19:50:24 UTC (`research/boot0028u.log`, image `shim/out/shim-boot-0028u.img`, phone ADT `shim/out/sweet-0028.adt` with /sweet-ufs, NO RAM disk, `rd=ufsroot0`), photos IMG_20261015_215151/215220: `SWEET UFS: "userdata" on LUN 0: first block 0x2b8c00, 109643 MiB, read-only` -> `BSD root: ufsroot0, major 1, minor 0` -> `hfs_ValidateHFSPlusVolumeHeader: unknown Volume Signature : f188` (Android-encrypted data, as expected) -> `cannot mount root, errno = 19`, kernel retries mountroot (no panic). Nothing written to flash. NEXT (destructive, needs user confirmation right before): `fastboot flash userdata research/root-hfs.img` (8 MB HFS with test init) then boot rd=ufsroot0 -> expect init from internal flash.
- **PATCH 0028 (`33aceac`): XNU read-only UFS root device**, CI **`38796139570`** running (next artifacts xnu/out-0028, research/bt29, run29.log). `bsd/dev/sweet_ufs.c`: reuses ABL's UFSHCI state (like the shim probe), takes over UTRL at a kmem_alloc_contig region (DMA layout: UTRL 0x0, UCD 0x1000, 1 MiB bounce 0x4000), verifies UTRLBA readback before any doorbell, IE=0 polled, one SCSI cmd at a time on LUN0 (TUR x3, READ(10) via bounce, PRDT 256 KiB chunks), flush_dcache64 by PA around each command (host not dma-coherent per DT), finds GPT partition by name (`ufsroot=` boot-arg, default `userdata`), exposes `/dev/ufsroot0`/`rufsroot0` (512-byte logical sectors, physical 4 KiB, DKIOC* ioctls), refuses writes (EROFS). IOKitBSDInit: `rd=ufsroot0` -> sweet_ufs_rootdev() (lazy init) else panic. ADT: `tools/mkadt.py` adds `/sweet-ufs` reg <0x1d84000 0x3000> for the PHONE only (not --qemu). Local compile OK, imports resolve. Sandbox research/bt28 (pre0028 originals). FIRST PHONE TEST PLAN (non-destructive): boot 0028 with phone ADT + `rd=ufsroot0` and NO RAM disk: expect `SWEET UFS: "userdata" on LUN 0: first block 0x2b8c00, 109643 MiB` + `BSD root: ufsroot0`, then root mount failure (userdata is still Android-encrypted) -> panic. That validates the driver before flashing an HFS image into userdata (needs explicit user confirmation at that time).
- **SUPERSEDES the 64 GiB iosroot GPT plan: user said "u can delete android" (2026-10-15).** Use the existing `userdata` partition (LUN0 sda34, 4K LBA 0x2B8C00, 0x1AC4B MiB ~107 GiB) directly as the iOS root: NO GPT changes. Keep bootloaders, recovery (OrangeFox), modem/persist/fsg/modemst untouched. Write the HFS image later with `fastboot flash userdata` (sparse, auto-split under the 768 MiB limit). Android will no longer boot normally (expected; reinstallable). Order: XNU UFS driver first, read-only against the current GPT; flash only once it can locate userdata. Nothing erased yet.
- **DECIDED (user, 2026-10-15): 64 GiB `iosroot` on LUN0 (sda), taken from userdata (wipes Android user data; Android/super kept).** Planned GPT (4K LBAs): userdata 0x2B8C00..0xD7D6FF (~43 GiB, keep type/unique GUIDs and attributes); iosroot 0xD7D700..0x1D7D6FF (0x1000000 blocks = 64 GiB, 1 MiB aligned); backup GPT area unchanged. Procedure: user backs up phone data -> boot OrangeFox recovery (adb) -> back up GPT (sgdisk --backup + raw dd of LBA 0-5 and last 6 blocks) to research/ -> sgdisk edit -> Format Data -> verify Android boots to setup. NOT EXECUTED YET.
- **INTERNAL UFS WORKS FROM THE SHIM (read-only), user authorized internal-UFS approach incl. flashing (2026-10-15, "i allow everything").** Shim probe `shim/ufs.c` (commit `12ed3ed` + filter): ufshc@1d84000 is UFSHCI 2.1 (ver 0x210, cap 0x1587031F, 32 slots), ABL leaves HCE=1, HCS=0x10F (device present, lists ready, UIC ready); probe takes over UTRL at its own buffer (verifies UTRLBA readback before any doorbell), TEST UNIT READY/READ CAPACITY/READ(10) all succeed. LUN0 = 0x1D7D800 x 4 KiB (~126.6 GB), valid GPT (64 entries at LBA 2). Photos IMG_20261015_212916/213325/213429. Big LUN0 partitions (start in 4K LBAs / MiB): super 0xCA00/0x2200 (8.5 GiB), logdump 0x22CA00/64, minidump 0x230A00/128, rawdump 0x238A00/128, recovery 0x240C00/128, cache 0x248C00/384 ext4, exaid 0x260C00/384, cust 0x278C00/1024 ext4, **userdata 0x2B8C00/0x1AC4B MiB (~107 GiB), fs unreadable = encrypted (metadata encryption)**. cache..cust contiguous = only 1.75 GiB (too small for iOS ~10+ GiB). Plan needing user consent: shrink userdata in GPT (wipes Android data) and add an `iosroot` partition at the end of LUN0. LUNs 1-5 not listed yet (sdb..sdf backed up in backup/lun).
- **fastboot limit measured (2026-10-15, read-only getvar):** `max-download-size: 805306368` (768 MiB); `max-fetch-size` unsupported; `is-userspace: no` (ABL fastboot). A `fastboot boot` image (shim+kernel+RAM disk) must be < 768 MiB, so the 2.5 GiB iOS shared cache cannot ride in the boot RAM disk even if XNU gets all RAM. Real userland needs storage access (UFS driver, or USB host) or a much smaller cache. Unlocking full RAM is still needed later (GUI).
- **iOS 16 USERLAND SOURCE (Claude, 2026-10-15).** Chose **iPhone X (iPhone10,3/10,6, D22/D221AP)** iOS **16.7.16 (20H392)** over iPhone 8: same A11 (no PAC -> plain arm64, runs on Kryo 470/ARMv8.2), last iOS for A11; X userland is home-button-less and tall-screen (1125x2436 vs sweet 1080x2400), better fit for later GUI. Note the X has its OWN SystemOS cryptex (different digest from iPhone 8's). IPSW URL in `research/ipsw-x/URL.txt` (+ BuildManifest). Images on the user's external SSD (NOT in git, do not format that disk: it holds the user's photos): `/run/media/dipa/android/ios-sweet-ipsw/iPhone10,3_16.7.16_20H392/` — `087-86593-047.dmg` = Cryptex1,SystemOS (2,743,074,816 B), `087-86698-044.dmg` = OS rootfs (4,730,814,044 B), both zip CRC-32 verified, plus Firmware/*.root_hash/.trustcache/.mtree. AppOS cryptex is 087-86715-047.dmg (10 MB, same as iPhone 8).
  - Images are raw APFS; files use LZBITMAP (decmpfs type 14). 7z cannot decode. Tools: `ipsw` 3.1.738 (AUR ipsw-bin, user-approved) needs apfs-fuse on Linux; **apfs-fuse** built in user space (system cmake broken: cmake 4.4.4 wants libjsoncpp.so.27, jsoncpp 1.9.6 installed = partial upgrade, NOT fixed) with pip cmake + `-DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_CXX_FLAGS="-include cstdint"`, installed to `~/.local/bin/apfs-fuse` (+apfs-dump-quick). Mount via a comma-free symlink (apfs-fuse splits options on ',' in `iPhone10,3`; exFAT has no symlinks -> put link elsewhere): `apfs-fuse LINK/087-86698-044.dmg MNT` -> `MNT/root/...`; unmount `fusermount3 -u MNT`.
  - Verified from headers: `dyld_shared_cache_arm64` magic `dyld_v1   arm64`; `/sbin/launchd`, `/usr/lib/dyld` = cputype 0x100000c subtype 0 (plain arm64). libSystem exists only inside the cache.
  - **BLOCKER for real userland via RAM disk:** shared cache = 3.10 GiB in 44 files (~2.5 GiB without the 592 MB `.symbols`), but the kernel manages only 1.20 GiB (0xb0000000..0xfd000000). Options: (A) give XNU the phone's full ~6 GB (banks 0x80000000+2G and 0x100000000+0xfcc00000, carve-out holes need pmap support) AND check fastboot max-download-size for a multi-GB boot image; (B) storage driver (Qualcomm UFS) to read a root from flash (no flashing allowed: would need a file/partition strategy); (C) run against individual dylibs extracted from the cache (uncertain).
- **MILESTONE ON HARDWARE: HFS+ ROOT FILESYSTEM -> PID 1.** Boot 2026-10-15 18:22:12 UTC (`research/boot0027b.log`, image `shim/out/shim-boot-0027b.img`), photo `IMG_20261015_202334.jpg`: `BSD root: md0` -> `hfs: mounted SweetRoot on device b(1, 0)` -> `load_init_program: attempting to load /sbin/launchd` -> `*** SWEET userspace: init running as PID 1 ***` -> repeated `SWEET init: still alive`, no panic. Kernel 0027 (built-in Apple OSS HFS + BearSSL MD5), init with SP alignment fix. NEXT: real iOS 16 userland on the HFS image (dyld, libSystem/dyld shared cache, launchd). Known gaps: entitlements (none granted), SHA-1/SHA-384/512 providers, no storage driver (RAM disk only), root mounted read-only.
- **PHONE HFS ROOT (0027) + SIGBUS ROOT-CAUSED.** Phone boot 2026-10-15 17:49:06 UTC (`research/boot0027.log`, photo `IMG_20261015_200031.jpg`): `hfs: mounted SweetRoot on device b(1, 0)` (HFS works on hardware), init printed its first line, then `pid 1 exited -- exit reason namespace 2 subcode 0xa` = SIGNAL/SIGBUS -> `initproc failed to start` panic. Diagnostic boot 18:08:13 UTC (`research/boot0027d.log`, image `shim/out/shim-boot-0027d.img`, diag init `research/diag-init` from scratch diag-init.S with [a][b][c] markers, `cs_debug=1`; photo `IMG_20261015_201547.jpg`): output `PID [a][b]` then SIGBUS -> fault at first `strb w21,[sp]`; no code-signing messages. Cause: kernel enters a static binary with sp at argc, not necessarily 16-aligned (depends on arg/apple string lengths, differs mockfs vs HFS); EL0 SP alignment check -> EXC_ARM_SP_ALIGN -> SIGBUS (sleh handle_sp_align). QEMU does not enforce SP alignment. NOT a kernel bug: real binaries start in dyld which aligns. Fix `1a8fc15`: sweet-init aligns sp at entry. Rebuilt `research/root-hfs.img`, QEMU `research/q0027-hfs2` OK. Phone image `shim/out/shim-boot-0027b.img` SHA256 `098ba46c...c5c` (payload-0027b, ramdisk match check-0027b) ready, awaiting FASTBOOT. Lesson: Assembly `;` is a comment in Apple arm64 asm (use .macro, not ;-joined #define).
- **HFS ROOT WORKS (QEMU).** 0027 CI `38779441895` PASSED, `xnu/out-0027` SHA256 `a8643886...5f6a`. QEMU `research/q0027-hfs` (RAM disk = `research/root-hfs.img`, rd=md0): `BSD root: md0` -> `hfs: mounted SweetRoot on device b(1, 0)` -> `load_init_program: attempting to load /sbin/launchd` -> `*** SWEET userspace: init running as PID 1 ***` + heartbeat, no panic. Phone image `shim/out/shim-boot-0027.img` (payload-0027 = 0027 kernel + sweet-0021.adt + root-hfs.img + rd=md0, ramdisk byte-match check-0027) ready; awaiting FASTBOOT for phone test.
- **HFS ROOT WORK (Claude), patches 0026-0027.**
  - 0026 (`f0e990c` + link fix `64c96f4`): Apple OSS **hfs-627.100.6** (commit `31d5ec238dfab485e78a9a30b8b92d13e8914f03`, paired with xnu-8796.141.3 in macos-135 release.json) staged by `xnu/patches/0026-stage-hfs.sh` into `bsd/sweet_hfs` (core + hfs_encodings; AppleKeyStore include/key prototypes guarded by CONFIG_PROTECT; SDK TargetConditionals copied). New config option `sweet_hfs` (MASTER + MASTER.arm64.sweet); 40 `optional sweet_hfs` files; Makefile.template foreach adds `_CFLAGS_ADD = -include sweet_hfs_compat.h -I...` (MUST come after kernel -D flags; compat undefs BSD/XNU_KERNEL_PRIVATE and the CONFIG_* HFS tests so kext-config.h decides: macOS profile, no content protection). `sweet_hfs_iokit.c` replaces hfs_iokit.cpp/hfs_encodings_kext.cpp: `sweet_hfs_register()` called in bsd_init after vfsinit (encodings init, vfs_fsadd VFS_TBLCANMOUNTROOT, zones, sysctls); is_ejectable 0, iterate_media none, serial KERN_NOT_SUPPORTED, OSKextGetCurrentLoadTag -> kOSKextInvalidLoadTag (renamed via compat macro). hfs_encodings' own `hfs_allocated` renamed per object (separate kexts on Apple; first CI `38777325964` failed on that duplicate at link). mockfs now validates Mach-O magic (its TODO) so non-Mach-O roots fall through to HFS (new fs entries come AFTER mockfs in vfsconf). CI `38778133720` PASSED, `xnu/out-0026` SHA256 `0b49170c...701a`, prints `SWEET HFS: hfs-627.100.6 registered`.
  - HFS+ image: `research/root-hfs.img` (8 MB, mkfs.hfsplus from AUR hfsprogs installed with user approval; loop-mounted with sudo; /sbin/launchd = research/sweet-init, /dev; fsck.hfsplus OK). QEMU `research/q0026-hfs`: `BSD root: md0` then data abort in MD5Init from hfs_getvoluuid (mount computes volume UUID).
  - 0027 (`14bf2b7`): 0020 stager also copies BearSSL hash/md5.c + codec/dec32le.c/enc32le.c; `corecrypto_md5.c` SWEET branch converts MD5_CTX <-> br_md5_context around br_md5_* calls; wrappers sweet_md5.c/sweet_dec32le.c/sweet_enc32le.c. Host test 40/40 match md5sum. CI **`38779441895`** running.
  - Local tooling: `tools/xnu-cc.py` has `XNU_CC_POST` (flags after logged ones). Sandbox `research/bt28/xnu` = 0025 CI tree + 0026/0027 edits; originals `research/pre0026`, `research/pre0027`. HFS local objects `research/hfs-objs`. Checker entries updated to bt28.
  - SHA-1 / SHA-384/512 still have no provider.
- **MILESTONE ON HARDWARE: USERSPACE PID 1 RUNS ON THE PHONE.** Boot 2026-10-15 17:16:00 UTC (`research/boot0025.log`: send OKAY0.410s, boot OKAY0.135s), image `shim/out/shim-boot-0025.img` SHA256 `9dbfa0b1...89db0`. Photo `IMG_20261015_191733.jpg`: `BSD root: md0` -> `load_init_program: attempting to load /sbin/launchd` -> `*** SWEET userspace: init running as PID 1 ***` -> repeated `SWEET init: still alive` (5 s heartbeat), no panic. Kernel 0025 + mockfs RAM disk + built-in no-entitlements AMFI. No flashing performed.
- **NEXT (toward real iOS userland):** real root filesystem with real binaries. Options: (a) build Apple OSS `hfs` (macOS 13.5 tag `hfs-627.100.6`) into SWEET like libpthread, then an HFS RAM disk image; (b) iOS 16 dyld + libSystem/dyld shared cache from the IPSW (needs APFS or repacking onto HFS). Expected hurdles: entitlements (sweet_amfi grants none), SHA-1/MD5/SHA-384/512 providers (BearSSL), missing kexts/daemons. Current init is a static test program, not launchd.
- **MILESTONE: USERSPACE RUNS (QEMU).** 0025 CI `38774788048` PASSED, `xnu/out-0025` SHA256 `5496069b...4877`. QEMU `research/q0025-rd` (150 s, no panic): `BSD root: md0` -> `load_init_program: attempting to load /sbin/launchd` -> `*** SWEET userspace: init running as PID 1 ***` -> `SWEET init: still alive` every 5 s. Exec, ad-hoc SHA-256 code signature, syscalls, devfs /dev/console, select timeouts all work. Phone image prepared: `shim/out/shim-boot-0025.img` 16,515,072 bytes SHA256 `9dbfa0b15140c0bd733a16c4f727f6a7df44a8741f98d8e266d5f2fa4f689db0` (payload-0025 = 0025 kernel + sweet-0021.adt + research/sweet-init + rd=md0; ramdisk byte-match check-0025). Waiting for user to put phone in FASTBOOT.
- **0024 CI `38773277811` PASSED**, `xnu/out-0024` SHA256 `a0ba964b...4348`. QEMU `research/q0024-rd` and **PHONE (boot 2026-10-15 17:05:55 UTC, `research/boot0024.log`, image `shim/out/shim-boot-0024.img` SHA256 `cf3dac86...6964`, 16,510,976 bytes, payload `shim/out/payload-0024.bin` = 0024 kernel + `shim/out/sweet-0021.adt` + RAM disk `research/sweet-init` + rd=md0; ramdisk byte-match `check-0024`)** agree: `Added memory device md0`, `BSD root: md0`, `load_init_program: attempting to load /sbin/launchd`, then data abort in accelerate_entitlement_queries (PC 0x...77d2458, FAR 0x1a0) = NULL AMFI interface. Photo `IMG_20261015_190715.jpg`. RAM disk root is physically verified.
- **0025 (`2518c79`)**: new `bsd/kern/sweet_amfi.c` registers a built-in AMFI interface at EARLY_BOOT/MIDDLE: no entitlements (adjustContextWithoutMonitor succeeds without creating a context, queries KERN_DENIED, copies NULL/KERN_NOT_FOUND, get_xml/transmuted false); WithMonitor KERN_NOT_SUPPORTED; OSEntitlements_query and query_context_to_object panic explicitly (CoreEntitlements closed; no kernel caller); TrustCache version 0 (0015 keys on trust_cache_rt==NULL, img4 absent -> still unavailable); CoreEntitlements table zero (PMAP_CS only). Compiles locally; checker updated (bt27 entries). CI **`38774788048`** running. Next artifacts `xnu/out-0025`, `research/bt29`, `research/run29.log`. Real iOS binaries will need real entitlements later (no OSS CoreEntitlements exists).
- **0021-0024 RAM-disk-root iteration (Claude), QEMU only so far, no new phone boot since 0020.** Each kernel tested with `tools/mkpayload.py KERNEL research/q0021.adt OUT --ramdisk research/sweet-init --cmdline "debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam -noprogress rd=md0"` then `tools/qemu-sweet.py OUT DIR --secs 150 --kernel KERNEL --fail-on-panic` (PATH needs ~/swift/usr/bin for llvm-nm). Fresh ADTs: `research/q0021.adt` (QEMU), `shim/out/sweet-0021.adt` (phone).
  - 0021 CI `38769532000` PASSED, `xnu/out-0021` SHA256 `2b7500a1...962e`, `research/bt25`/`run25.log`. QEMU `research/q0021-rd`: md0 root, then assert `iomediaClass` in IOService::publishHiddenMedia.
  - 0022 (`20ece9c`, publishHiddenMedia without IOMedia class) CI `38770666158` PASSED, `xnu/out-0022` SHA256 `a4d0e787...30c5`, `research/bt26`/`run26.log`. QEMU `research/q0022-rd`: data abort in SHA256_Init (NULL g_crypto_funcs) from vm_kernel_addrhash_internal.
  - 0023 (`c8089d1`, libkern SHA256_Init/Update/Final use built-in ccsha256_ltc_di + ccdigest_init/update on SWEET; also serves code-signing SHA-256; SHA-1/MD5/SHA-384/512 still have NO provider - BearSSL from 0020 could supply them later) CI `38771876423` PASSED, `xnu/out-0023` SHA256 `d763fed7...1003`, `research/bt27`/`run27.log`. QEMU `research/q0023-rd`: **mockfs mounted md0, `load_init_program: attempting to load /sbin/launchd`**, then panic `mockfs_fsnode_vnode failed to create fictitious pages ... rvalue = 5` (mockfs.c:351).
  - 0024 (`3293c80`): mockfs used memdev mi_base (4K page number of a VIRTUAL kernel address for IOKit RAMDisk, truncated to 32 bits) << PAGE_SHIFT as a physical address. Now zero-copy pager mapping only when mi_phys (with 4K units); virtual md uses pagein/blockmap/strategy -> memdev bcopy. memdev's own mdPhys path assumes 4K ppnums (unsafe on 16K arm64), so do NOT switch the RAMDisk to physical. CI **`38773277811`** running. Next artifacts `xnu/out-0024`, `research/bt28`, `research/run28.log`.
  - Sandboxes: bt25/bt26/bt27 contain the next patch's edited files; pristine copies in `research/pre0022`..`pre0024`.
- **PATCH 0021 (Claude): RAM disk root via mockfs -> first userspace program.** Commits `9c37771` (initial; CI `38768500280` FAILED: mockfs_fsnode.c kfree_type(mockfs_fsnode_t) typed-alloc static assert; local xnu-cc stubs `__builtin_xnu_types_compatible` so it can't catch this) and `193772f` (fix), CI **`38769532000`** running: https://github.com/dipa-studio/ios-sweet/actions/runs/38769532000. Next artifacts: `xnu/out-0021`, `research/bt25`, `research/run25.log`.
  - Kernel: `config/MASTER.arm64.sweet` FILESYS_BASE += `mockfs` (XNU's built-in FS: root device is itself a Mach-O, served as /sbin/launchd, plus /dev for devfs). Upstream mockfs bit-rot fixed: kalloc_type/kfree_type used the POINTER typedef mockfs_fsnode_t (nodes were 8 bytes) -> `struct mockfs_fsnode`. `IOService::setRootMedia` asserted IOBlockStorageDriver class exists (IOStorageFamily absent): SWEET-only, a missing class means root=NULL (same as IOSetImageBoot); Apple path keeps assert. All 21 patches apply (`research/check-patch-order.py`); 5 TUs compile locally with -DMOCKFS (`research/mockfs-objs`), imports resolve vs 0020 kernel. Sandbox `research/bt24/xnu` now holds 0021 versions of those 3 files; pristine 0020 copies in `research/pre0021`.
  - Tools: `tools/mkpayload.py --ramdisk IMAGE` appends IMAGE as an extra payload segment right after the kernel, moves kernel_end past it (shim unchanged: ADT+boot_args follow it, image stays below topOfKernelData), and adds ADT `/chosen/memory-map` `RAMDisk`=<phys,size>. Boot with `rd=md0`. Without --ramdisk output is byte-identical to existing 0020 QEMU and phone payloads (verified). `tools/sweet-init.S` + `tools/mkinit.py`: PIC static init (open /dev/console, print PID, heartbeat every 5 s via select, never exits) wrapped into a static arm64 Mach-O (__PAGEZERO, __TEXT@0x100000000, LC_UNIXTHREAD, ad-hoc SHA-256 CodeDirectory v0x20400, 4K pages). Build: `~/swift/usr/bin/clang -target arm64-apple-ios16.0 -c tools/sweet-init.S -o X.o && tools/mkinit.py X.o research/sweet-init` (ld64.lld cannot link static iOS). Signature not verified by a real codesign; the kernel will tell.
  - QEMU with 0020 kernel + RAM disk (`research/q0020-rd.bin`, rd=md0, 150 s `research/q0020-rd150`): `Added memory device md0`, **`BSD root: md0, major 1, minor 0`** (plumbing works), then the setRootMedia assert (now fixed in 0021). NOTE: QEMU needs >60 s to reach IOFindBSDRoot (60 s run showed nothing after stf0; likely RTC/inittodr wait), so use --secs 150.
  - NEXT: download 0021, QEMU 150 s with ramdisk; expect mockfs mount then init exec -> `*** SWEET userspace: init running as PID 1 ***`. Then phone boot with same payload (phone ADT shim/out/sweet-0020.adt pattern + --ramdisk + rd=md0).
- **0020 PHONE RESULT (user transcription of screen, 2026-10-15): KERNEL INIT COMPLETE, WAITING FOR ROOT.** After Skywalk self-tests PASSED, kminit, ifnet_attach lo0/gif0/stf0, screen prints `BSD`, then `Waiting on <dict><key>IOProviderClass</key><string>IOMedia</string><key>Content</key><string>Apple_HFS</string></dict>` and `Failed to write boot-picker-bringup-reason to NVRAM.` No panic. This is IOFindBSDRoot waiting for a root device (none exists); NVRAM warning is expected (no NVRAM driver). QEMU `cpu_idle` snapshot is presumably the same wait (not GDB-confirmed; milestone GDB run was cancelled by user since phone answered it). Draft `research/check-milestones20.gdb` (hbreaks inittodr/vfs_mountroot/IOFindBSDRoot/bsd_utaskbootstrap) left uncommitted/ignored.
- **NEXT MILESTONE: root filesystem -> launchd.** Plan: (1) RAM disk: shim places an image in RAM, ADT /chosen/memory-map `RAMDisk` entry, boot-arg `rd=md0` (XNU md driver). (2) HFS is a separate kext on Apple; build Apple OSS `hfs` (tag paired with macOS 13.5 in distribution-macOS macos-135 release.json) into SWEET like libpthread 0019. APFS is closed. (3) Minimal HFS image with iOS 16 launchd (later: dyld/shared cache; AMFI/code-signing absent will be a later hurdle). User's end goal is full iOS GUI.
- **0020 (AES) VERIFIED + PHONE BOOTED (Claude took over after Codex usage limit).** Actions `38765422261` (`ab9e23f`) PASSED; kernel `xnu/out-0020/kernel.development.sweet` checksum OK; buildtree `research/bt24`, log `research/run24.log`. Actual-kernel AES checks PASS (`research/check-aes20.gdb` / `.log`, 12 extra CBC cases match OpenSSL). 45s QEMU `research/q0020`: no panic, zero unknown glyphs, past old TCP/AES panic -> Skywalk self-tests PASSED -> bsd_autoconf kminit -> ifnet_attach lo0/gif0/stf0; final snapshot PC in `cpu_idle` (idle or waiting; NOT yet diagnosed, could be root-device wait). Image `shim/out/shim-boot-0020.img` 16,461,824 bytes SHA256 `775200cb02d95fc750981516b79d91dcdc96184bbe67a38f9d57c59b4a391828`, ramdisk byte-matches `payload-0020.bin` (`check-0020`). **Phone temporarily booted 2026-10-15 16:10:00 UTC**: one FASTBOOT product sweet, send OKAY0.407s, boot OKAY0.134s, total0.549s, exit0 (`research/boot0020.log`). Awaiting user photo; do not reboot the phone before it. NEXT: read photo; diagnose what QEMU waits on after stf0 (GDB backtrace of threads / longer run). Codex's STOP request below is complete.
- User requests STOP after completing the current0020 AES iteration (Actions/QEMU/phone), then leave a precise committed handoff for another AI. User says FASTBOOT ready again after0019 photo. Do not start a new blocker fix after this iteration.
- Goal: iOS16-generation XNU on Redmi Note10Pro sweet/SM7150. Always commit, use gh/Actions for kernel builds, keep this handoff current. Temporary fastboot boot only; preserve Android/backups. No userland/root filesystem boot yet.
- **Patch0020 update:** initial `e71098d` / Actions `38765012466` superseded by scalar-only compile flags. Added -mgeneral-regs-only to all six provider/BearSSL TUs and corecrypto_aes.c; object disassembly now confirms no SIMD. Updated implementation `ab9e23f`, Actions `38765422261` queued/running: https://github.com/dipa-studio/ios-sweet/actions/runs/38765422261. Do not launch another run. portable BearSSL AES CBC and legacy one-block ECB wired directly into SWEET corecrypto_aes.c. Genuine bitslice implementation, no CPU AES/SIMD requirement, heap or fake global crypto table. Source fetched by `0020-stage-bearssl.sh` from official BearSSL git at immutable `7bea48e5e850ab4cafbe68d3765cdaba13a86d6f`; MIT license retained, downloaded source stays out of git. Kernel limits include adapter only. All128/192/256-bit keys, CBC encrypt/decrypt, copied contexts, in-place/out-of-place; zero block count and size overflow handled, invalid keys clear context. Seven TUs compile to arm64 objects (`research/aes-objs`), imports resolve, all20 patches apply and sources match (`research/patch0020-check.log`). Sandbox `research/bt23/xnu`, originals `research/pre0020`. NEXT: Actions then actual-kernel NIST/random CBC/ECB checks and >=45s QEMU before another phone boot. Next artifacts out-0020 / bt24 / run24.log. 0020 updated CI pending. Local sources/checks match the scalar-only patch.
- **Latest built kernel0019**, implementation `256d3f0`, patches0001-0019. Actions `38763072907` PASSED (4m5s): https://github.com/dipa-studio/ios-sweet/actions/runs/38763072907. Kernel `xnu/out-0019/kernel.development.sweet`, SHA256 `a27df7568f03fb541cf0e8024c0a594fa178a85054fcf9eba29158cbd4c5ecc0`; checksum verified. Log/source `research/run23.log` / `research/bt23` (no nested .git). Seven pthread source/build/header files and staged adaptations byte-match local compile inputs.
- **0019 hardware photo received** `IMG_20261015_175306.jpg`: pthread registration visible, passes mbinit and DLIL checksum/scheduling, same AES fault as QEMU: PC`0xfffffe00079174e0` (`aes_encrypt_key128`), LR`0xfffffe000767c3a4` (`tcp_init`), FAR0x78, x8=0. Disassembly proves NULL g_crypto_funcs->ccaes_cbc_encrypt. Photo processed; no more0019 observation pending. General crypto table remains absent, other hash/mode operations may still fault after0020. DO NOT bypass TCP or install fake crypto. XNU already contains SHA256/HMAC implementations; AES source there is a dispatch wrapper. Full future provider interface libkern/libkern/crypto/register_crypto.h. Apple/corecrypto default README describes evaluation-only licensing, so no external corecrypto was fetched or staged; BearSSL selected for this portable AES integration.
- **0019 pthread FIXED in QEMU and observed beyond its init on phone**: 45s QEMU `research/q0019`, zero unknown glyphs, then AES panic. Actual-kernel API checks PASS `research/check-pthread19.gdb` / `.log`, guest `research/q0019-api`: function/callback table identity, actual provider pthread_init returns, locks/global hash/threadcall/typed zones initialized, thread_selfid via syscall shim + buffer bounds, process hash init/delete via shims restores NULL. Monitor quit prints expected remote-disconnect after PASS. All fixture guests stopped.
- **0019 provider**: genuine Apple libpthread-514.100.2 commit `a6c70ca0e544347a0377babf748f831577ec24f9`, exact paired release with xnu8796.141.3 in distribution-macOS/macos-135/release.json (`research/macos-135-release.json`). 0019 shell stage runs before patches (workflow copies *.sh); three SWEET wrapper TUs use kext BSD header view, vm_fault_external, renamed provider-side pthread_kern/current_uthread; register real function table at EARLY_BOOT SECOND, real pthread_init later. Stager applies bounded address casts, zero user addresses, proper panic format. SWEET opaque ksyn storage enlarged48->56 for trailing kwe_uth, checked with provider static assertion. Local pre-CI TargetConditionals fixture was syntax-only; artifact bt23 carries actual SDK header and CI is authoritative.
- **Phone0019 temporarily booted** 2026-10-15 15:51:36 UTC: exactly one FASTBOOT/product sweet verified; send OKAY0.406s, boot OKAY0.134s, total0.546s, exit0 (`research/boot0019.log`). Image `shim/out/shim-boot-0019.img`, 16,457,728 bytes, SHA256 `19429a57e486b856880df9e27327ed488e0139345311fdb0350974e72103a9a1`. Phone ADT/payload `shim/out/sweet-0019.adt` / `payload-0019.bin` timer19, unpacked ramdisk byte-match (`check-0019`). EntryPA0xb146b488, kernelendPA0xb2000000, boot_argsPA0xb2004000/top0xb2008000. Last user FASTBOOT+USB reply preceded this boot; do not assume phone is still in FASTBOOT.
- **CPU0018 physically verified** by `IMG_20261015_173951 (2).jpg`: boot CPU0 registered, real SGI1 verified, initialization complete -> BSD/MAC/mbinit -> old pthread-table panic. SweetCPU uses legacy IOCPU, ml_processor_register/processor_start/initCPU, real SGI1 clears SIGPdisabled before max CPUs completion; no forced flags/skipped waits. CPU APIs and two-CPU rejection passed (`research/check-cpu18.gdb`, `q0018-api`, `q0018-smp`). Single core; SMP/suspend unsupported. CURRENT SWEET has NO USE_APPLEARMSMP.
- QEMU next run: generate fresh `tools/mkadt.py research/q0020.adt --qemu` (timer27), mkpayload with `debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam -noprogress`, then `tools/qemu-sweet.py PAYLOAD OUT --secs 45 --kernel KERNEL --fail-on-panic`. 12s can miss later panics because IORTC waits30s. Runner snapshot only: panic exit2, blank/incomplete exit3; absence of panic does not mean complete boot. Qualcomm XPU/ABL/panel and phone SMC PSCI require hardware checks.
- Local checker `tools/xnu-cc.py research/run23.log research/bt23 FILTER --per-file`, XNU_CC_OBJDIR for objects. For new BearSSL TUs add XNU_CC_EXTRA with -I bt23/xnu/libkern/crypto/sweet_bearssl/{inc,src}. Patch checker `research/check-patch-order.py` uses temporary upstream index; source fixtures/artifacts ignored under research. GDB mask registers to unsigned64, use function-entry manual-call return traps, discard manipulated guests. No QEMU guest intentionally left running.

## Session log and earlier handoffs (superseded by the active summary above)

### Prior 0019 transition notes (superseded)

- Goal: iOS 16 generation XNU on sweet. Always commit completed work, use gh/Actions for kernel builds, keep this handoff current. Temporary fastboot boot only; preserve Android/backups.
- **0019 build PASSED** Actions `38763072907` (4m5s), implementation `256d3f0`. Kernel `xnu/out-0019/kernel.development.sweet`, SHA256 `a27df7568f03fb541cf0e8024c0a594fa178a85054fcf9eba29158cbd4c5ecc0`; checksum verified. Log/source `research/run23.log` / `research/bt23`; all seven patched files and staged provider adaptations match local compile inputs. Prefer bt23 as the next baseline.
- **0019 pthread FIXED in QEMU**: 45s run `research/q0019` registers provider, passes mbinit, DLIL SUM16 checks and DLIL thread scheduling. Actual-kernel GDB checks `research/check-pthread19.gdb` / `.log` PASS: function/callback table identity, real _pthread_init returns, locks/global hash/cleanup threadcall/typed zones non-NULL, thread_selfid via actual syscall shim with output bounds, process hash init/delete through actual shims restores NULL. Guest stopped after tests; no fixture left running. GDB monitor quit prints expected remote disconnect after PASS.
- **Current next blocker:** QEMU0019 panic data abort FAR0x78 at `aes_encrypt_key128` PC`0xfffffe00079174e0`, called by `tcp_init` LR`0xfffffe000767c3a4`. Disassembly confirms `g_crypto_funcs == NULL`, loading ccaes_cbc_encrypt at+0x78. General crypto registration is still absent; DO NOT bypass TCP or supply fake crypto. Next integrate a genuine compatible crypto implementation/provider (AES first needed here, other digest/mode APIs also used). XNU contains SHA256/HMAC but no AES implementation; its corecrypto_aes.c is a dispatch wrapper. Full crypto table is in libkern/libkern/crypto/register_crypto.h.
- **0019 phone image prepared and verified**, user reports FASTBOOT+USB again; exactly one device/product sweet verified. `shim/out/shim-boot-0019.img`, 16,457,728 bytes, SHA256 `19429a57e486b856880df9e27327ed488e0139345311fdb0350974e72103a9a1`; unpacked ramdisk matches phone payload (`shim/out/check-0019`, `payload-0019.bin`, `sweet-0019.adt`, timer19). EntryPA0xb146b488; kernelendPA0xb2000000; boot_argsPA0xb2004000/top0xb2008000. Usual debug cmdline cpus=1/-noprogress. **Temporarily booted 2026-10-15 15:51:36 UTC**: send OKAY0.406s, boot OKAY0.134s, total0.546s, exit0 (`research/boot0019.log`). User asked for photo after45s. Await the photo; DO NOT reboot again before observation. Bootloader acceptance only; no0019 physical progress observed yet.
- **Hardware photo confirms 0018 progress** (`IMG_20261015_173951 (2).jpg`): real phone prints `SWEET CPU: boot CPU 0 registered, SGI1 verified, initialization complete`, enters BSD/MAC, reaches `mbinit: done`, then the same missing-pthread-function-table panic as QEMU at pthread_shims.c:318. CPU completion/interrupt delivery is now physically observed. The photo was received; no further phone boot performed yet.
- **Patch0019 committed/pushed `256d3f0`; Actions `38763072907` queued/running:** https://github.com/dipa-studio/ios-sweet/actions/runs/38763072907. Do not launch a duplicate. genuine Apple OSS libpthread-514.100.2 provider (immutable commit `a6c70ca0e544347a0377babf748f831577ec24f9`), paired with xnu-8796.141.3 by Apple's `distribution-macOS/macos-135/release.json` (`research/macos-135-release.json`). `0019-stage-libpthread.sh` fetches/stages it before patches; workflow now copies shell scripts too. SWEET-only wrappers compile all three real kernel sources, rename provider-side symbols, use kext header view and vm_fault_external, register the real function table at EARLY_BOOT SECOND. Existing pthread_init then runs the actual provider initialization. No pthread wait/syscall is bypassed. Source staging includes bounded explicit address casts/zero user addresses and panic-format fixes. SWEET kernel opaque ksyn storage enlarged from48 to56 bytes to contain this provider's trailing kwe_uth, with a provider size assertion. Local compile of three provider TUs plus pthread_shims/kern_fork passed; imports resolve and provider exports do not collide with existing kernel symbols. All19 patches apply and changed sources match (`research/patch0019-check.log`). Source sandbox `research/bt22/xnu`, originals `research/pre0019`, objects `research/pthread-objs`. Local TargetConditionals fixture only has target macros for syntax; CI stages the real macOS SDK header and is authoritative. Next Actions artifacts: out-0019 / bt23 / run23.log; run QEMU >=45 seconds. 0019 CI is pending; no 0019 QEMU run yet.
- **Latest kernel implementation `e7d9550`, patches0001-0018; CI `38760004398` PASSED (3m56s)**: https://github.com/dipa-studio/ios-sweet/actions/runs/38760004398. No build is pending. Kernel `xnu/out-0018/kernel.development.sweet`, SHA256 `b3c8d59acc88f93a2c836eb2527a05ed4fbaac7c580a2ea8c3b795137f4aadf1`; checksum verified. Source/log `research/bt22` / `research/run22.log` (baseline for patch0019; no nested .git). New driver/config sources match CI exactly.
- **CPU wait FIXED in QEMU**: SweetCPU uses legacy IOCPU, validates single boot CPU, ml_processor_register -> processor_start -> initCPU real SGI1 -> scheduler/IOKit completion -> ml_set_max_cpus. It does NOT force a flag or skip a wait. CPU APIs passed: Running CPU0, processor_array[0] association, SGI signalling enabled, name, unsupported secondary-start error (`research/check-cpu18.gdb` / `.log`, `research/q0018-api`). Single-core only; SMP and suspend unsupported. Two-CPU topology fails explicitly (`research/q0018-smp`).
- **Next blocker reproduced in 45s QEMU** (`research/q0018-long`, zero unknown glyphs): BSD initialization reaches MAC framework, network mcache and `mbinit: done`, then **`pthread kernel extension not loaded (function table is NULL). @pthread_shims.c:318`**. Do not bypass pthread_init: find/integrate the matching open-source libpthread kernel implementation and register its real function table. A 12s run `research/q0018` looked panic-free before the 30s IORTC wait elapsed; use >=45s or GDB checkpoints for the next iteration. No userland/root filesystem boot yet.
- **Phone 0018 TEMPORARILY BOOTED** 2026-10-15 **15:31:15 UTC**: exactly one FASTBOOT device verified product sweet; send OKAY0.400s, boot OKAY0.134s, total0.539s, exit0. Local log `research/boot0018.log`. This confirms bootloader acceptance only. User was asked for a photo; await it, DO NOT reboot the phone again before their observation. No flashing performed.
- Current hardware image `shim/out/shim-boot-0018.img`, **16,437,248 bytes**, SHA256 **`b7a23595d143a76c72c9fe2cfcc5d77a8f16987b5af1a2703bbffdfa6922908c`**. Phone ADT/payload `shim/out/sweet-0018.adt` / `shim/out/payload-0018.bin` (timer19), unpacked ramdisk exactly matches payload (`shim/out/check-0018`). EntryPA0xb146b488; kernelendPA0xb1ffc000; boot_argsPA0xb2000000/top0xb2004000. Command line `debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam -noprogress`.
- QEMU payload/ADT `research/q0018.bin` / `research/q0018.adt` (timer27). Run `python3 tools/qemu-sweet.py research/q0018.bin research/NEW-OUT --secs 45 --kernel xnu/out-0018/kernel.development.sweet --fail-on-panic`; fresh ADT seed for a new payload. Output fb.png/fb.txt/regs.txt/qemu.log/result.json. Visible panic exit2; blank/incomplete decode exit3; no_panic_observed is snapshot-only, not successful boot. -noprogress prevents the graphical indicator corrupting console text. Qualcomm XPU/bootloader/panel and SMC PSCI still need physical validation.
- Patches0014-0017 fixed PRNG registration/direct SHA256, explicit unavailable trust-cache service with rejected loads/no matches, built-in SweetPlatformExpert, and timer PPI from ADT (phone19/default19, QEMU27). All their checks/artifacts are preserved in the history below. CURRENT SWEET has NO USE_APPLEARMSMP; do not assume gCPUIC/gAIC/gPMGR AppleARMSMP globals exist.
- Local single-file checker: tools/xnu-cc.py research/run22.log research/bt22 FILTER --per-file, output via XNU_CC_OBJDIR. Patch checker `research/check-patch-order.py` applies all18 via temporary index, matches sandbox sources. Sandbox for0018 `research/bt21/xnu`, originals `research/pre0018`, objects `research/cpu-objs`. First compiler issues were missing machine/atomic.h and nonexistent getNameSymbol; fixed and both TUs compiled successfully before CI. Fixtures/artifacts under research are local-only/ignored.
- GDB: mask int(register)&((1<<64)-1) for unsigned kernel pointers; use function-entry manual-call return traps, discard manipulated guests. No QEMU fixture is intentionally left running.

### Earlier active handoff snapshot (superseded)


- **0018 milestone:** Actions `38760004398` PASSED (3m56s), checksums passed, new CPU/build files byte-match CI tree. Kernel `xnu/out-0018/kernel.development.sweet`, SHA256 `b3c8d59acc88f93a2c836eb2527a05ed4fbaac7c580a2ea8c3b795137f4aadf1`; log/tree `research/run22.log` / `research/bt22`. QEMU `research/q0018` 12s: boot CPU registered, SGI1 verified, CPU initialization complete, **BSD initialization entered** (copyright, MAC framework, buffer headers), no panic/zero unknown glyphs. Direct CPU API checks PASS (`research/check-cpu18.gdb`, `.log`, `research/q0018-api`): CPU0 Running, processor matches processor_array[0], real SGI enabled, CPU name correct, secondary-start returns KERN_NOT_SUPPORTED. Two-CPU ADT correctly panics before registration (`research/q0018-smp`). Longer 45s run `research/q0018-long` still running; next BSD wait/fault not yet identified.
- **Prepared 0018 phone image:** `shim/out/shim-boot-0018.img`, 16,437,248 bytes, SHA256 `b7a23595d143a76c72c9fe2cfcc5d77a8f16987b5af1a2703bbffdfa6922908c`. Phone ADT/payload `shim/out/sweet-0018.adt` / `shim/out/payload-0018.bin`, usual debug args with cpus=1 and -noprogress. Unpacked ramdisk byte-compared (`shim/out/check-0018`). Entry PA remains 0xb146b488; kernel end PA 0xb1ffc000, boot_args 0xb2000000/top0xb2004000. User reports FASTBOOT+USB ready; read-only check found exactly one product sweet. NEXT: temporary fastboot boot of this verified image, record send/boot results, then await hardware photo without rebooting again.
- Patch 0018 committed/pushed **`e7d9550`**; Actions **`38760004398`** queued/running: https://github.com/dipa-studio/ios-sweet/actions/runs/38760004398. Do not launch a duplicate run.
- Active continuation: patch **0018** implemented in `iokit/Kernel/arm/SweetCPU.cpp` + arm64 source list + exact qcom,kryo470 personality. Keeps legacy IOCPU, accepts ONLY the single boot CPU, fills ml_processor_info from parsed topology with CPU object as cpu_id, calls ml_processor_register and processor_start. initCPU sends SGI1 via ICC_SGI1R_EL1 and waits (1-second deadline) for real cpu_signal_handler to clear SIGPdisabled. Only after successful startup calls ml_cpu_init_completed/cpusRunning and publishes completion/max CPUs. Secondary startup/suspend are explicitly unsupported. Local C++ compile passed for both TUs (`research/cpu-objs`), all imports resolve, object contains dsb ishst / ICC_SGI1R / isb; all18 patches apply in order and match sources. Sandbox `research/bt21/xnu`, originals `research/pre0018`; next CI artifacts should use `xnu/out-0018`, `research/bt22`, `research/run22.log`. User has the phone available; first run QEMU, then prepare/temporarily boot useful hardware progress.
- Goal: iOS 16 generation XNU on Redmi Note 10 Pro / sweet. User wants persistent progress, commits, kernel builds via `gh` Actions, and this handoff kept current across agent switches. Temporary `fastboot boot` only; preserve Android and backups.
- Latest kernel implementation: **`aa3f991`**, patches **0001-0017**. All four new Actions builds PASSED: 0014 `38748543058` (4m0s), 0015 `38749549779` (4m3s), 0016 `38750733996` (4m3s), 0017 **`38751507437` (4m7s)**. Latest: https://github.com/dipa-studio/ios-sweet/actions/runs/38751507437. No build is pending.
- **Current blocker: CPU initialization has no SWEET CPU driver.** QEMU registers SweetPlatformExpert, then kernel_bootstrap_thread waits in **kperf_init_early -> ml_wait_max_cpus**. Confirmed via actual-kernel GDB call stack (`research/locate-cpu-wait2.log` / `.symbols`) and normal-run `max_cpus_initialized == 2` (MAX_CPUS_WAIT). Do not force the flag or remove the wait. Next implement real CPU registration and completion using XNU's CPU/processor interfaces. CURRENT SWEET uses legacy IOCPU (`USE_APPLEARMSMP` is absent); enabling AppleARMSMP is a separate architectural change requiring GIC/PMGR services. No userland/root filesystem boot yet.
- Fixed this session: PC=0 unregistered PRNG callback (0014, built-in HMAC-SHA256 provider + direct entropy/write_random hashing); absent Image4/AMFI trust-cache service (0015, unavailable runtime, loads rejected and queries no-match); missing platform driver (0016, SweetPlatformExpert exact personality); incorrect QEMU timer IRQ (0017, validated ADT PPI property, phone default19/QEMU27).
- **Latest kernel** `xnu/out-0017/kernel.development.sweet`, SHA256 `055a80190ab998b4df9203f1102072dcc78faad1779a537a514e522b682b582f`. Buildtree/log **`research/bt21` / `research/run21.log`**; all nine changed C/C++/header/config files byte-match local checked sources. Checksums passed. Entry PA `0xb146b488`, kernel end PA `0xb1ff4000`. Preferred baseline for patch 0018: `research/bt21/xnu` (no nested .git).
- **QEMU verified**: `research/q0017-noprogress` ran **30 seconds**, no visible panic, **zero unknown glyphs**, IRQ exceptions returned normally (4 IRQs, tickless idle). It still waits for CPU completion, so this is NOT a completed boot. Earlier 15s run `research/q0017` captured 122 IRQs, timer value27, GICR_ISENABLER0 `0x08000002`, and CPU WAIT; graphical progress overlay corrupted 13 glyphs. Add **`-noprogress`** to keep the console readable. New runner classifies incomplete/blank decoding explicitly (exit3 with --fail-on-panic), visible panic exits2. Snapshot-only; use regs/GDB to diagnose stalls.
- Current QEMU payload/ADT: **`research/q0017-noprogress.bin` / `research/q0017.adt`**. Run: `python3 tools/qemu-sweet.py research/q0017-noprogress.bin research/NEW-OUT --secs 30 --kernel xnu/out-0017/kernel.development.sweet --fail-on-panic`. Generate fresh seed with mkadt for a new payload. QEMU virt models generic ARM execution, not Qualcomm XPU/bootloader/panel or the phone's SMC PSCI conduit.
- **Prepared phone image**: **`shim/out/shim-boot-0017.img`**, 16,416,768 bytes, SHA256 `51ff7fe30b4a6668c3452ffe1da922c5ac30cb8de60625c2a652587ecbd0ec92`. Phone ADT/payload `shim/out/sweet-0017.adt` / `shim/out/payload-0017.bin` (timer19). Unpacked ramdisk exactly matches payload (`shim/out/check-0017`). Command line **`debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam -noprogress`**. NOT sent to phone this session: known CPU-driver wait should be addressed in QEMU first. Last actual phone boot remains 0013; user's latest photo `IMG_20261015_160033.jpg` confirmed the old PRNG PC=0 panic.
- Direct QEMU/GDB API checks: PRNG 600-byte chunking, buffer bounds, changing output, zero-length reads/writes, user reseed, contended refresh, generator1 init/output PASS again on latest0017 (`research/check-prng17.gdb` / `.log`, guest `research/q0017-api`). Trust-cache unavailable-service/argument/output cases PASS on0015 (`research/check-trustcache.gdb` / `.log`). Platform registration + target/product normal/truncated/zero/null/bounds PASS on0016 (`research/check-platform.gdb`, `research/check-platform3.log`). Different platform ID correctly retains IOPanicPlatform fallback (`research/q0016-negative`). Timer PPI32 and size2 correctly panic (`research/q0017-badppi`, `research/q0017-badsize`); omitted property selects19 (`research/q0017-default`). These are API/bring-up checks, not crypto certification or SMP scheduling validation.
- Local checker **`research/check-patch-order.py`** verifies all17 patches and changed source equality using a temporary upstream git index. Fixtures/logs/artifacts under research are local-only and ignored. For GDB unsigned kernel pointers, mask `int(register_value) & ((1<<64)-1)`; x30/x29 may be rendered signed. Stop at a function entry for manual-call return traps, and discard each manipulated guest after API tests. All fixture QEMU guests have been stopped.


- User wants persistent progress toward iOS 16, commits for completed changes, builds through `gh` / GitHub Actions.
- Keep this file current at every milestone so another agent can resume immediately, including when usage limits interrupt a session.
- Patch 0017 committed/pushed `aa3f991`, Actions `38751507437` running: https://github.com/dipa-studio/ios-sweet/actions/runs/38751507437. Next artifacts: xnu/out-0017, research/bt21, research/run21.log. Do not duplicate.
- Patch 0016 kernel downloaded/checksum verified: SHA256 `d06336c54baa06e0df6561a8bd7df98a9b9f7502c9381c62d1a44c045cd1ce46`, `xnu/out-0016/kernel.development.sweet`; buildtree/log `research/bt20` / `research/run20.log`. QEMU `research/q0016` (10s) prints platform expert registered, zero unknown glyphs, no panic observed BUT stalls (timer mapping still wrong until 0017). Direct actual-kernel GDB tests passed for registered instance and target/product names, including maxLength=1/0 and NULL, sentinels intact (`research/check-platform.gdb`, `research/check-platform3.log`, `research/q0016-api3`). First two fixture attempts used premature/wrong return breakpoints; discarded, corrected fixture uses start-return observation then a function-entry return trap. No phone boot yet.
- Patch 0016 CI `38750733996` PASSED (4m3s); artifacts not yet downloaded/booted. Patch 0017 prepared to fix QEMU timer fidelity BEFORE interpreting future no-panic/stall runs: actual `qemu-system-aarch64 -M virt,gic-version=3,dumpdtb=research/qemu-virt.dtb ...` timer property has virtual PPI 11 => INTID 27, while phone uses INTID 19. Kernel formerly hardcoded 19. New optional /arm-io/gic virtual-timer-intid property selects the PPI (validate exact u32 and 16..31); missing property retains phone default 19. One RO-late global drives GIC enable and sleh_irq dispatch. tools/mkadt.py emits phone19/QEMU27. Both C TUs compile (`research/timer-objs`), ADT serialize/parse checks confirm values/addresses, all 17 patches apply and match. Sandbox `research/bt19/xnu`, originals `research/pre0017`; initial local sleh compile failed due read-only exported header not updated, fixed export and BOTH recompiled successfully. CI exports normally.
- Architecture correction for next agent: CURRENT SWEET board_config does NOT define USE_APPLEARMSMP; it compiles the legacy IOCPU path, not cpu_boot_thread/IOPMGR AppleARMSMP. Existing roadmap mentions AppleARMSMP as a future approach. Do not look for gCPUIC/gAIC/gPMGR globals in the current kernel: they are absent. Determine the actual CPU-init wait after platform registration before choosing the next driver architecture.
- Patch 0016 committed/pushed as `0dcdf5c`; Actions `38750733996` running: https://github.com/dipa-studio/ios-sweet/actions/runs/38750733996. Next artifacts: `xnu/out-0016`, `research/bt20`, `research/run20.log`.
- Patch 0016 implemented: new `iokit/Kernel/arm/SweetPlatformExpert.cpp`, arm64 source list, built-in personality in KernelConfigTables.cpp guarded by ARM64_BOARD_CONFIG_SWEET. Matches only xiaomi,sweet at score 10000, keeps IOPanicPlatform fallback for other hardware. Uses IODTPlatformExpert base initialization/power domain and createNubs CPU logical-ID annotation; overrides top-level publishing because base requires nonexistent Apple NVRAM /options. Publishes real CPU/top-level nodes, provides bounded target/product names, and registers the platform service. GIC/PMGR and arm-io child-bus drivers remain separate work. Both C++ TUs compile (`research/platform-objs`), all imports resolve against 0015/own objects, all 16 patches apply and sources match. Sandbox `research/bt19/xnu`; originals `research/pre0016`. NEXT: full Actions/QEMU; inspect CPU boot waits after the platform registers, do not equate absence of panic with successful boot.
- Patch 0015 CI `38749549779` PASSED (4m3s), checksum verified. Kernel `xnu/out-0015/kernel.development.sweet`, SHA256 `ca1b424a596c7058550ad1659080a333e7643270f019656401d80bf2b876645f`; buildtree/log `research/bt19` / `research/run19.log`. QEMU `research/q0015` (10s, zero unknown glyphs) passes trust-cache handling and machine lockdown, then panics `Unable to find driver for this platform: "xiaomi,sweet" @IOPlatformExpert.cpp:2319` (IOPanicPlatform fallback). Next concrete work: add a built-in SWEET IODTPlatformExpert personality/class; keep the fallback for mismatched platforms. No phone boot yet.
- Direct trust-cache API checks PASSED in the actual 0015 kernel under QEMU/GDB (`research/check-trustcache.gdb`, `research/check-trustcache.log`, `research/q0015-api`): runtime pointers NULL, hash/UUID queries return NOT_FOUND, typed/untyped/legacy loads return NOT_SUPPORTED, capabilities outputs zero and bounds preserved, invalid-argument cases still reject. Second PRNG check also verifies contended refresh returns immediately (`research/check-prng2.log`, `research/q0014-api2`).
- Patch 0015 committed/pushed `8f851d4`, Actions run `38749549779` running: https://github.com/dipa-studio/ios-sweet/actions/runs/38749549779. Do not duplicate.
- Direct PRNG API checks passed in the REAL 0014 kernel under QEMU/GDB, stopped before trust-cache init (`research/check-prng.gdb`, log `research/check-prng.log`, guest `research/q0014-api`). Invoked read_random for 600 bytes (chunking and buffer sentinel intact), repeated output differed, zero-length read/write succeeded, write_random(64-byte input) succeeded, secondary generator 1 initialized and generated distinct output. QEMU log has no exceptions during these checks; guest was discarded after the tests. This tests API behavior, not a cryptographic certification or SMP scheduling.
- Patch 0015 implemented in `bsd/kern/kern_trustcache.c`: SWEET with missing Image4/AMFI marks both runtime pointers NULL and logs service unavailability. Existing static loader handles NULL. Public load APIs return KERN_NOT_SUPPORTED; hash/UUID queries return KERN_NOT_FOUND; capabilities outputs are zero with KERN_NOT_SUPPORTED. Invalid-input checks remain, and Apple paths/available-provider initialization retain existing behavior. No trust is granted. Local arm64 compile passed (`research/trustcache-objs`), all 15 patches apply and sources match. Sandbox `research/bt18/xnu`, baseline `research/pre0015`. Next: Actions/QEMU and direct unavailable-service API checks using GDB.
- Patch 0014 CI `38748543058` PASSED (4m0s), artifact checksum passed. Kernel `xnu/out-0014/kernel.development.sweet`, SHA256 `741de20c851755d333759d7e668346f3edb4f325efac4cc7c142d80d1f5ff75c`; buildtree/log `research/bt18` / `research/run18.log`. QEMU run `research/q0014` (10s, zero unknown glyphs) prints `SWEET PRNG: HMAC-SHA256 registered`, passes commpage initialization, loads vnguard policy, THEN panics `image4 interface not available @kern_trustcache.c:253`. PC=0 fault FIXED IN QEMU. No new phone boot performed.
- Next work: SWEET currently has neither AppleImage4 nor AMFI. `trust_cache_runtime_init` unconditionally requires both; unlike BCM2837, SWEET enters this startup path. Investigate an explicitly unavailable trust-cache runtime with rejected loads/no query matches while providers are absent; preserve all Apple-platform checks. Merely skipping the startup call would leave later AMFI/IMG4 dereferences unsafe. Existing load_static_trust_cache already handles trust_cache_rt == NULL.
- QEMU runner now supports `--kernel MATCHING_KERNEL --fail-on-panic`: runtime font extraction from the payload produces exact `fb.txt`, plus `result.json`; a visible panic returns 2. Baseline 0013 re-run `research/q0013-text` detects the same NULL callback panic with zero unknown glyphs. Synthetic glyph roundtrip (including literal `?`) and invalid-VA rejection passed. Screen rows remain circular, not a full log; `no_panic_observed` does not prove successful boot. README has the invocation.
- Patch 0014 committed/pushed as `be61f99`; Actions run `38748543058` is running: https://github.com/dipa-studio/ios-sweet/actions/runs/38748543058. Do not start a duplicate build.
- 2026-10-15 active: hardware photo `IMG_20261015_160033.jpg` confirms the same PC=0 instruction-fetch abort as QEMU (LR `0xfffffe0007443fe4` = read_random). Independently reproduced with kernel 0013 in `research/q0013` (8-second run); prior allocator fix works. Latest tooling commit reviewed: `8d66d2d`.
- Patch 0014 implemented: registers a built-in HMAC-SHA256 DRBG provider at EARLY_BOOT/FIRST, before commpage creation. A shared mutex serializes output/reseed across CPUs (correctness first; no per-CPU scaling yet), initgen validates CPU identities, refresh uses try-lock and the existing entropy filter/health tests. SWEET entropy accumulation and write_random now use the built-in SHA256 directly; no incomplete g_crypto_funcs table is registered. The existing bootloader-seed requirement remains enforced.
- Local validation: both PRNG translation units compile to arm64 objects in `research/prng-objs`; no SHA256 wrapper imports remain. All 14 patches apply in CI order and resulting PRNG sources match local inputs. Sandbox `research/bt17/xnu`, originals `research/pre0014`, checker `research/check-patch-order.py`. NEXT: Actions kernel build, download to `xnu/out-0014`, run the QEMU payload before requesting another phone boot. Baseline QEMU ADT/payload are `research/q0013.adt` / `research/q0013.bin`.
- 2026-10-15 08:15 QEMU EMULATION WORKS (`tools/qemu-sweet.py`, see "QEMU emulation" below). Patch 0013 VERIFIED in QEMU: boot passes kmem_crypto_init and ulock_initialize. NEXT BLOCKER (reproduced in QEMU, expected on hardware too): `pmap_create_commpages -> random() -> RandomULong -> read_random -> prng_funcs.refresh == NULL` (instruction fetch abort at pc 0, lr read_random+0x34). Nobody calls `register_and_init_prng` (closed corecrypto kext does it on Apple). Fix = patch 0014: SWEET-registered cckprng_funcs provider (osfmk/prng/prng_random.c); note random_cpu_init also panics while !prng_ready. The 07:26 hardware boot of 0013 will most likely show this same panic.
- Previous hardware boot: patch 0013 (`a3a46e2`) CI `38686345689` PASSED (3m44s), image `shim/out/shim-boot-0013.img` was temporarily booted on 2026-10-15 at 05:26 UTC: send OKAY (0.407s), boot OKAY (0.134s), total 0.546s. Superseded by the hardware/QEMU PC=0 observation and patch 0014 work above.
- Latest kernel implementation commit: `8f851d4`. Latest successful kernel CI: `38749549779` (patch 0015), https://github.com/dipa-studio/ios-sweet/actions/runs/38749549779.
- CURRENT image: `shim/out/shim-boot-0013.img`, 16,412,672 bytes, SHA256 `110d1c46aee4b60253db24b6535e9781c4cf0fd25ca2a70e9016cf81378cea25`. Kernel `xnu/out-0013/kernel.development.sweet`, SHA256 `f0b1d375995316c550ce7014ff234d8271e9b9ac2857795ceff41b76ba2cd740`, plain arm64. CI log confirms 0013 applied; checksums passed. Entry PA `0xb146b488`, kernel end PA `0xb1ff4000`.
- Current log/buildtree: `research/run17.log`, `research/bt17` (extracted, no nested .git; preferred baseline for patch 0014). Payload/ADT: `shim/out/payload-0013.bin`, `shim/out/sweet-0013.adt` (includes /defaults). Unpacked ramdisk byte-compared with payload in `shim/out/check-0013`.
- Patch-0012 original image: `shim/out/shim-boot-0012.img`, 16,412,672 bytes, SHA256 `cf4b8ec4a65a51888d71c17d09cd0831d6b761b90e2531fdb8e575c32f4fd24a`. Kernel `xnu/out-0012/kernel.development.sweet`, SHA256 `69b78f49f6459cc63a0af44e7cf73c1779ef72130ef72b12ae86c88183ffc742`; checksums passed and sweet_early_relocate symbol present. Entry PA remains `0xb146b488`, kernel end PA `0xb1ff4000`.
- Patch-0012 log/tree: `research/run16.log`, `research/bt16` (extracted, no nested .git; preferred baseline for next patch). CI log confirms 0012 applied. Payload `shim/out/payload-0012.bin`, ADT `shim/out/sweet-0012.adt`; packed ramdisk byte-compared with payload in `shim/out/check-0012`.
- Active payload command line: `debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam`.
- Latest observed photo: `/home/dipa/Downloads/IMG_20261015_071346.jpg` (local only). Stages 9 (kernel framebuffer VA), 10 (TTBR0 off/TLB flush), 11 (physmap table pointers) and 12 (calling pmap_bootstrap) all visible. Persistent diagnostics are VERIFIED ON HARDWARE.
- pmap.c:1987 is the assert after SecureDTLookupEntry(NULL, "/defaults", &entry). The pmap-max-asids property itself is optional; an empty /defaults uses XNU's MAX_ASIDS. Do not bypass the assertion or guess an ASID limit.
- Previous payload-only fix image: `shim/out/shim-boot-0012-defaults.img`, SHA256 `3ff61a268853c6ea7cbf284833f1346a1d791980ca366b6e1a215a86e040512b` (16,412,672 bytes). Same kernel/CI as 0012; ADT 2516 bytes (`shim/out/sweet-0012-defaults.adt`), root /defaults present with no ASID override. Payload `shim/out/payload-0012-defaults.bin`; unpacked ramdisk exactly matches payload (`shim/out/check-0012-defaults`). This boot reached the allocator crypto NULL-pointer fault below.
- Latest hardware photo: `/home/dipa/Downloads/IMG_20261015_071608.jpg` (local only). Normal serial framebuffer console works. VM bootstrap/zone initialization, logging, scheduler, IPC, KDP and ulock_initialize print before the kmem_crypto_init data abort. gPanicBase warnings are expected because PLATFORM_PANIC_LOG_DISABLED is configured, and are not the faulting call.
- Faulting instruction: `ldr x0, [x8, #0x150]` in crypto_random_kmem_ctx_size; x8 = NULL g_crypto_funcs. Source: libkern/crypto/corecrypto_rand.c and osfmk/vm/vm_kern.c:2448. rand.h explicitly permits NON-cryptographic kmem RNGs, but requires no locking in generation and context size <=256. Do not substitute read_random here: the global PRNG provider is also unregistered and kmem generation must remain lock-free. early_random may seed contexts during single-CPU bootstrap; it uses the built-in HMAC-SHA256 DRBG with the host-generated ADT seed.
- Patch 0013 keeps the replacement entirely private to vm_kern.c: SplitMix64 state is 8 bytes per CPU/sizeclass, initialized using early_random. Uniform selection uses rejection sampling to avoid modulo bias. Other platforms retain the original corecrypto calls; SWEET's generic crypto APIs/registration remain untouched. Reference: https://prng.di.unimi.it/splitmix64.c (Sebastiano Vigna, public domain).
- Validation: vm_kern.c compiles to arm64 (`research/kmem-rng-objs`, using `research/run16.log` + `research/bt16`). Undefined symbols include early_random and NO crypto_random_* references. All 13 patches apply in CI order and match the checked source. Original saved as `research/vm_kern.pre0013.c`.
- RNG host checks: extracted actual new helper in `research/kmem-rng-check.c`; 16,384 outputs match the author's downloaded reference (`research/splitmix64-reference.c`), 147,456 bounded outputs satisfy their limits (including 1 and UINT64_MAX), and a forced rejection advances correctly. Full kernel crypto services and the registered kernel PRNG provider remain future work; this patch only supplies the allocator RNG contract.
- Patch-0011 artifacts: kernel `xnu/out-0011/kernel.development.sweet`, log `research/run15.log`, extracted buildtree `research/bt15` (no nested .git). CI log confirms patch 0011 applied; artifact checksums passed. Kernel is plain arm64, entry VA `0xfffffe000746b488` -> PA `0xb146b488`, kernel end PA still `0xb1ff4000`.
- Patch-0011 image: 16,412,672 bytes, SHA256 `29ad5cbfc752473de4af2c471a24a8b34f92da4bff5afec65c614b90cd3ad53a`. Kernel SHA256 `8ac3a956894b09f7bd0d890de8c5de38c65513287feb1e1bcd12db8ca772ee5c`. Payload/ADT in `shim/out/payload-0011.bin`, `shim/out/sweet-0011.adt`. Header unpacked/checked in `shim/out/check-0011`.
- First patch-0011 attempt timed out waiting for FASTBOOT; superseded by the successful send/boot recorded above. Do not repeat the boot before the user reports the current screen.
- Patch-0011 photo: `/home/dipa/Downloads/IMG_20261015_070218.jpg` (local only). Visible stages 1-8 and old red shim text; entry PA B146B488, boot args PA B1FF8000 / top B1FFC000. No evidence yet locating execution after stage 8.
- Patch-0012 sandbox: `research/bt15/xnu` (NO nested .git). Proposed permanent debug VA: VM_MIN_KERNEL_ADDRESS + ARM_TT_L2_SIZE, in the reserved gap below gVirtBase and above low globals; map the same PA framebuffer as Normal-NC in the final TTBR1 before arm_vm_physmap_init changes phystokv(). Keep the early panic sink until normal kprintf startup.
- Patch 0012 validation: all 4 changed C translation units compiled to arm64 objects in `research/post-ttbr0-objs`; internal header export added to osfmk/arm64/Makefile and recreated locally in EXPORT_HDRS for pe_serial.c. All 12 patches apply in CI order and match all 6 edited files. Baselines are saved under `research/pre0012/`.
- Actual mapping-helper host model (`research/early-map-check.c`, barrier stubbed only for host compilation) confirms: VA `0xfffffe0002000000`, L1 index 2016, L2 index 1; descriptor `0x006000009c000605` = framebuffer PA, Normal-NC, outer-shareable, EL1 RW, PXN+UXN. All other L2 entries preserved. The gap is excluded by ARM_LARGE_MEMORY's pmap_virtual_region(0).
- Next boot command line MUST add `-enable_kprintf_spam`: DEVELOPMENT disables kprintf_output by default even when DB_KPRT is set (`pexpert/arm/pe_kprintf.c`). Planned command line: `debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam`.

### Patch 0012 screen legend (after original stages 1-8)
- 9: kernel framebuffer VA live; 10: TTBR0 off / TLB flushed; 11: physmap pointers rebound.
- 12: calling pmap_bootstrap; 13: pmap_bootstrap returned; 14: early I/O page tables ready; 15: arm_vm_init returned.
- 16: calling serial_init; 17: fbcon config read / mapping; 18: fbcon mapping returned; 19: serial_init returned; 20: kprintf startup complete.
- Normal serial initialization clears the screen, so earlier stages may disappear before 19. If serial exists, early console disables after 20; otherwise early panic output stays enabled.
- Local source sandbox: `research/bt13/xnu` (git baseline `623b060`, patches 0001-0008 already in baseline; uncommitted export edits correspond to patch 0009). Preserve those edits when producing patch 0010.
- Previous compile log/tree: `research/run13.log`, `research/bt13`; previous kernel: `xnu/out/kernel.development.sweet`. New successful log/tree: `research/run14.log`, `research/bt14`; new kernel: `xnu/out-0010/kernel.development.sweet`.
- Current device access: patch-0012 image was temporarily started from FASTBOOT; no adb connection is expected. Never flash partitions for bring-up; use `fastboot boot` with the shim image.
- Patch `0010` lives in `xnu/patches/0010-sweet-early-framebuffer-debug.patch`. Its exact compiled sources are under `research/bt13/xnu`; generated objects are in `research/early-objs`.
- Local checks passed: all 5 changed/new translation units compiled to arm64 Mach-O objects; new console only imports `_doprnt` and `iso_font` (both exist in the previous kernel). All 10 patches applied to a temporary upstream git index in CI order, and all 7 resulting changed source files matched the local compile inputs.
- Reproduce changed-file compilation: `XNU_CC_OBJDIR="$PWD/research/early-objs" python3 tools/xnu-cc.py research/run13.log research/bt13 arm_init.c arm_vm_init.c kern/debug.c arm64/start.s osfmk/arm64/sweet_early.c --per-file` (create the output directory first). The helper now accepts explicit new source paths absent from the old artifact's Makefiles and rejects empty selections.
- Device command result: `adb reboot bootloader`, then `timeout 30s fastboot boot shim/out/shim-boot-0010.img`: send OKAY (16028 KB), boot OKAY, total 0.541s. This confirms bootloader acceptance only, not XNU progress.
- The successful boot above was on 2026-10-14. On 2026-10-15, `timeout 45s fastboot boot ...` timed out waiting for a device; no image was sent. Boot image SHA256 rechecked and unchanged. No new build is needed to repeat the trial.
- Earlier retry: `timeout 90s fastboot boot shim/out/shim-boot-0010.img` timed out (exit 124). This is superseded by the successful 2026-10-15 repeat boot recorded above; do not repeat it until the user reports the screen.
- User observation confirms MMU-on C entry, platform expert, CPU topology/bootstrap, startup bootstrap and cpu_init all complete. Failure is within arm_vm_physmap_init (non-XNU_MONITOR branch), before stage 8 / TTBR0 teardown. Old red shim text remains behind the early console; this is expected because only written rows are cleared.
- New edit/compile sandbox is `research/bt14/xnu` (extracted artifact, NO nested .git; `git diff` there would act on the parent project). Use a saved baseline file / generated unified diff, or explicitly initialize a local baseline before editing. `research/bt13/xnu` does have its own baseline git repo.
- Exact user-reported panic: `arm_vm_init.c:1606 Assertion failed: (temp_ptov_table[ptov_index - 1].va + temp_ptov_table[ptov_index - 1].len) <= physmap_end`.
- Root cause: MacOSX build sets `ARM_LARGE_MEMORY=1`; `XNU_MONITOR` is off. Block alignment in arm_vm_physmap_slide can add gaps, but the non-PPL large-memory physmap_end omitted the padding already present in the small-memory branch. Patch 0011 reserves PTOV_TABLE_SIZE*ARM_TT_TWIG_SIZE (8*32MB) in both the aperture bound and its L1 allocation; monitor/PPL builds retain zero padding. The assertion is preserved.
- Validation: `arm_vm_init.c` compiled to an arm64 object using `research/run14.log` + `research/bt14` (object in `research/physmap-objs`). All 11 patches apply in CI order and produce exactly that source. Host harness `research/physmap-check.c` extracts the real XNU slide function with page-table-write stubs: all 65,536 page-aligned slides within 1GB checked against the current kernel memory layout; old bound fails 65,504 cases, padded bound fails zero; worst overrun 0x1ffc000 bytes. Baseline source saved as `research/arm_vm_init.pre0011.c`.
- CI: https://github.com/dipa-studio/ios-sweet/actions/runs/38638702083 (success; artifacts and full log downloaded).
- New image: `shim/out/shim-boot-0010.img` (16,412,672 bytes, SHA256 `ed2c270e0081bad5ff517be415f9bfe8805463aea7866732203fa97ac737e64e`). Previous image preserved as `shim/out/shim-boot-pre0010.img`.
- New kernel SHA256: `3ee05270cc291c49589a101678f904b1b69cb2f2575e05398bce8a4e052f409a`. Artifact checksums passed; arm64 (not arm64e), early-console symbols present. Payload entry VA `0xfffffe000746a488` -> PA `0xb146a488`; kernel end PA `0xb1ff4000`. Command line remains `debug=0xc serial=3 cpus=1 keepsyms=1`.

### Patch 0010 screen legend
- Bottom-left white 64x32 tile: assembly entered `start_first_cpu`, before page tables/MMU.
- Text `SWEET EARLY 1`: entered `arm_init` with MMU on; 2: platform expert done; 3: CPU topology done; 4: CPU bootstrap done; 5: startup bootstrap done; 6: CPU init done; 7: entering `arm_vm_init`; 8: leaving bootstrap TTBR0.
- `SWEET EARLY PANIC:` prints a copy of panic arguments before normal panic handling needs per-CPU/thread state.
- In patches 0010/0011 the console disabled before TTBR0 invalidation; patch 0012 replaces that with a persistent kernel VA alias and diagnostics through normal serial/kprintf startup (see its legend above).
- Screen contents require a physical observation from the user: adb cannot capture a framebuffer after Android has been replaced by a bare-metal kernel.

## QEMU emulation (2026-10-15)
- `tools/mkadt.py OUT.adt --qemu` = same ADT with QEMU virt GICD 0x08000000 / GICR 0x080a0000 / CNTFRQ 62.5 MHz.
- `tools/qemu-sweet.py PAYLOAD OUTDIR [--secs N] [--hmp "x /8gx ADDR"] [--gdb]`: host-side copy of shim/loader.c
  (segments + ADT + boot_args at their PAs, 6-instruction stub sets x0 and jumps), `-M virt,gic-version=3 -cpu cortex-a76`
  (same ID_AA64MMFR0 as Kryo 470), 4G RAM so 0x9c000000 fb and 0xb0000000 kernel are plain RAM.
  Outputs `fb.png` (the screen), `regs.txt`, `qemu.log` (exceptions with ESR/FAR/ELR). `--gdb` halts with a stub on :1234
  (system `gdb` + `set architecture aarch64`, `hbreak *VA` works with the MMU on).
- Not emulated: Qualcomm XPUs, ABL, real panel, PSCI conduit (QEMU virt uses hvc). Hardware still decides those.
- Example: `python3 tools/mkadt.py /tmp/q.adt --qemu && python3 tools/mkpayload.py xnu/out-0013/kernel.development.sweet /tmp/q.adt /tmp/pq.bin --cmdline 'debug=0xc serial=3 cpus=1 keepsyms=1 -enable_kprintf_spam' && python3 tools/qemu-sweet.py /tmp/pq.bin /tmp/q`

## Layout
- `backup/`  partition dumps + full sdb..sdf LUNs, `SHA256SUMS` (all verified on-device == local)
- `dtb/`     live FDT (from OrangeFox), PixelOS boot.img dtb, dtbo, dts versions
- `shim/`    bare-metal boot shim (`./build.sh` -> `out/shim-boot.img`)
- `research/` mainline sm7150 dts, XNU pe_fiq.c etc, PocketDarwin patches
- `tools/unpack_bootv2.py`

## Device access
- No root in PixelOS 17 (user build, adb root disabled). Root = `fastboot boot recovery/recovery.img` (OrangeFox R12.0_2, temp boot, not flashed).
- `fastboot boot` works for stock boot.img, OrangeFox, and our shim.
- Shim resets itself via PSCI SYSTEM_RESET; IMEM restart_reason 0x77665500 is seen
  (bootreason=bootloader) but ABL still boots Android, so it does not stop in fastboot.

## Hardware facts (live DT + shim measurements)
- Framebuffer (ABL cont splash): 0x9c000000, 1080x2400, stride 4320, a8r8g8b8, panel is DSC *video* mode (no kick needed).
- RAM: 0x80000000+2G, 0x100000000+0xfcc00000. Live reserved-memory = PixelOS base dtb + sweet dtbo fixups.
- GICv3: GICD 0x17a00000, GICR 0x17a60000 (stride 0x20000, 8 PEs). GICD_TYPER 0x007B041D: SecurityExtn=1 (DS=0).
  ABL leaves GICD_CTLR = 0x10 (ARE_NS on, groups off). Writing 0x13 reads back 0x12: EnableGrp1A (bit1) is the one that matters.
- GIC Group 1 VERIFIED (shim 2c): vtimer INTID 19 = 30 IRQs/300ms, ptimer INTID 18 = 30, SGI 1 to self = 10/10.
  ICC_SRE=1 already, ICC_CTLR 0x8440, priority/enable writes stick. GICR_IGROUPR0 and GICD_IGROUPRn read 0 from NS
  even though Group 1 delivery works (RAZ in NS view) - do not use them as a health check.
  INTID 28 shows pending constantly (unknown PPI 12).
- Timer 19.2 MHz. Qualcomm PPI numbering: secure-phys/phys/virt/hyp = PPI 1/2/3/0 -> vtimer INTID 19, ptimer 18 (NOT 27/30).
- PSCI 1.1 via SMC, SMCCC 1.1. CPU_ON ok; SYSTEM_SUSPEND and SYSTEM_RESET2 unsupported.
- SMP: CPU_ON works for all 7 secondaries (MPIDR 0x81000n00).
- Entry EL1, MMU off, x0 = DTB (magic ok). ID_AA64MMFR0 = ...101122: 16K granule YES, 4K YES.
- No serial console: debug UART SE is in SPI mode on sweet. Screen is the only debug channel.

## XNU implications
- XNU GICv3 path (pexpert/arm/pe_fiq.c, VMAPPLE) puts the timer (PPI 27) in Group 0 = FIQ. With SecurityExtn=1,
  Group 0 is secure -> impossible from NS EL1. Need: Group 1 IRQ, ICC_IGRPEN1, INTID 19, and the timer handled in the IRQ path.
- XNU VMAPPLE PSCI uses `hvc`; sweet needs `smc`.
- PocketDarwin NonAppleGenericCpu.patch only swaps -mcpu=apple-h7 for -march=armv8-a.

## Milestone 3 (2026-10-14): 16K MMU verified
- ABL loads the Image at 0x80080000 (base 0x80000000 + 0x80000) regardless of text_offset=0.
- 16K granule, T0SZ=28 (L2 start, 32MB blocks), MAIR 0x44ff00, TCR 0x1409CB51C, PARange=2 (40-bit PA).
- Only own image pages WB (Qualcomm XPUs: never map carve-outs cacheable); fb Normal-NC; rest Device.
- AT S1E1R checks all as expected; unmapped -> translation fault L2.
- Fill fb: 110 ms (MMU off) -> 3.5 ms (NC). Memory loop 70 ms -> 0.7 ms. vtimer + SGI IRQs still fine with MMU on.

## XNU loader design notes (xnu-8796)
- Entry: `_start` -> `start_first_cpu`, x0 = boot_args (PA), MMU off, EL1. boot_args: Revision/Version 2,
  virtBase/physBase/memSize/topOfKernelData, Boot_Video (fb 0x9c000000, rowBytes 4320, 1080x2400, depth 32),
  deviceTreeP/Length (ADT), CommandLine[608], bootFlags, memSizeActual.
- start.s maps [kernel mach header .. physBase+memSize) with cacheable BLOCKS. On Qualcomm every XPU carve-out
  must therefore lie below the kernel: use physBase = 0xb0000000 (above ramdump_fb 0xaf000000+16M,
  cdsp_sec, qseecom), end before rmtfs 0xfde01000 -> memSize ~0x4d000000 for bring-up.
- Base ADT: iPhone 8 d20ap DeviceTree from iOS 16.7.16 IPSW (tools/remotezip.py + tools/adt.py; LZFSE payload).
  Template values are empty: the loader must fill chosen/*, memory-map, cpu*/reg etc. like iBoot.
- XNU build: GitHub Actions (dipa-studio/ios-sweet, xnu.yml) via blacktop/darwin-xnu-build, MACOS_VERSION=13.5.
  New-clang fixes in xnu/patches; Xcode 16 iig is incompatible (IORPC.kernelContent) -> macos-14 runner, oldest Xcode.

## Kernel architecture plan (SWEET machine config)
- First stock build (VMAPPLE) is arm64e (PAC). Kryo 470 = ARMv8.2, no PAC -> SWEET must build plain arm64
  (HAS_APPLE_PAC is only defined for __arm64e__, so arm64 drops PAC automatically).
- Template: VMAPPLE (16K pages, GICv3 code in pe_fiq.c) minus APPLEVIRTUALPLATFORM hypercalls/paravirt PAC,
  plus BCM2837 (generic ARM: no APPLE_ARM64_ARCH_FAMILY Apple sysregs). Do not link the KDK lib<cfg>.os.*.a.
- Timer: XNU expects it on FIQ (sleh_fiq -> rtclock_intr). SWEET: GIC Group 1, so sleh_irq must ack ICC_IAR1,
  route INTID 19 to the same timer path, SGIs to cpu_signal_handler, EOI via ICC_EOIR1.
- SMP/interrupts: open-source AppleARMSMP (USE_APPLEARMSMP) needs an IOInterruptController (AIC role) and an
  IOPMGR (CPU power -> PSCI CPU_ON via SMC). Plan: built-in IOKit classes (SweetGIC, SweetPMGR, platform
  expert) compiled into the kernel and matched via iokit/KernelConfigTables.cpp -> no closed kexts needed.
- Debug: xnu patch 0003 sweet-fbcon = kprintf drawn on the framebuffer (ADT node "sweet-fbcon").
- ADT /arm-io ranges must not map to parent 0 (pe_arm_get_soc_base_phys()==0 disables serial): use parent 0x1000000.

## Status 2026-10-14 late: first XNU boot attempt
- SWEET kernel builds (CI run 38635343732, patches 0001-0009). Verified offline: arm64, no PAC, no >v8.2 code,
  70300 classic relocs all in range (slide 0 = no loader work), entry = __start.
- Boot: shim loader worked (initrd 0x846F0000-0x855FE3E0, BOOTARG 0xB1FF8000, JUMP 0xB146A488) but screen stayed
  red -> xnu died/hung before serial_init (fbcon). kprintf is a no-op before STARTUP_SUB_KPRINTF.
- Historical next-step plan (patch 0010, now implemented and built; see active handoff above): early fb debug channel
  1. start.s start_first_cpu (after mov x20,x0 / mov x21,#0): PA marker band (MMU off, direct store to 0x9c000000).
  2. start.s after both create_bootstrap_mapping calls: add ONE block entry to the existing V=P L2 table
     (x25 + 2*PGBYTES; do NOT call create_bootstrap_mapping again: fb and RAM share L1 entry 0, it would replace
     the L2 table). Entry = TYPE_BLOCK|VALID|SH(OUTER)|ATTRINDX(CACHE_ATTRINDX_WRITECOMB=1)|AF|PNX|NX|0x9c000000,
     index = (va & ARM_TT_L2_INDEX_MASK) >> ARM_TT_L2_SHIFT.
  3. new osfmk/arm64/sweet_early.c (+files.arm64 entry): sweet_early_mark(n) colored bands at screen bottom and
     sweet_early_putc using iso_font via VA=PA while the bootstrap TTBR0 is live; disable before
     arm_vm_init's set_mmu_ttb(invalid_ttep) (arm_vm_init.c:2148).
  4. markers in arm_init after PE_init_platform, ml_parse_cpu_topology, cpu_bootstrap, kernel_startup_bootstrap,
     cpu_init, before arm_vm_init.
  5. panic hook at top of panic_trap_to_debugger: va_copy + _doprnt(fmt, &copy, sweet_early_putc, 16).
  Verify with tools/xnu-cc.py (compile+symbols) and patch-order simulation before the single CI run.

## Live7 session (1125x2436, p0097b) - UI is drawn but frozen

Observation, ~45 min guest time: `SWEET FB: display on`, framebuffer 32 % lit, and the
content is a static light panel (~y 700 title row, ~y 1220 button) that does not change
after a slow swipe-up (562,2200 -> 562,480) or a Home key. Taps do reach the guest
(`SWEET HID: touch 0 down at 562,1240`), so input is fine - the *client* is not
consuming it. Reading: SpringBoard/backboardd are blocked on a reply that never comes,
which is the gestalt stall seen in the ring; the visible page is one partially drawn
frame, not a live lock screen.

Consequence: unlocking and launching apps cannot be demonstrated until the stall is
removed (sweetgestalthelp stand-in, or LaunchServices pre-seed). The M0 gate stays red.

## M0 result: the guest unlocks and launches apps (live7)

The earlier "frozen UI" reading was wrong, and the correction matters:

- Taps were always delivered (`SWEET HID: touch 0 down`), and keys too (`SWEET HID: key 0x40`).
- The screen that looked static was the PosterBoard "ADD NEW" poster card; tapping its
  orange + opened the wallpaper sheet and its X closed it again, so the client was alive.
- What did not work was my *gesture*: a swipe of 16 steps x 12 ms or 30 x 30 ms is not
  recognised as the Home gesture. A **60-step drag at 45 ms per step** (562,2380 -> 562,400)
  is, and it lands on the home screen (Settings, Safari in the dock, Search, status bar).
- A tap on Settings (172,875) then produced `exec Preferences` and the real Settings list
  (Sign in to your iPhone / Airplane Mode / Wi-Fi / Notifications / General ...).

So the M0 gate - "a tap opens an app" - is met on the x86 host at 1125x2436. SpringBoard is
slow to draw (tens of seconds per screen) but it is not stalled forever, and the gestalt
stall hypothesis is now only about *latency*, not about a dead service.

Lesson for the input tool: drags need duration and step count, not just distance. Any future
UI automation should use `--steps 60 --ms 45` for Home-style gestures and plain taps otherwise.

## Safari opens; the guest has no network device

Safari from the dock is foreground with `google.com` in the address bar and the clock ticking
(4:44 -> 4:46 over the watch window), so a second app launch path works too.  The page body
stays blank: `tools/qemu-sweet.py` never adds a `-netdev`/`-device virtio-net`, so the guest
has no interface at all (mDNSResponder runs, but nothing to bind).  iOS 16 ships no
virtio-net driver either - AppleVirtIONet is a macOS kext - so a NIC for the guest is a
DEXT/kext project of its own, not a launcher flag.

Reading (not yet verified): the orange progress bar under the address bar is Safari waiting on
a connection that can never be made, not a render failure.

## savevm is safe mid-draw (checked by Muse, 2026-12-02)

Recorded because it decides whether the CI gate can snapshot whenever it likes:
`save_snapshot()` in `migration/savevm.c` calls `vm_stop(RUN_STATE_SAVE_VM)` before it
writes any state (pinned fork vphone @74a7cda5, around line 3273), so a snapshot is a
frozen instant, never a torn draw, and `-loadvm` resumes exactly there.
`tools/sweet-snap.py` (HMP savevm) and `tools/sweet-runner.py` snapshot-save both stop
the guest first, belt and braces.  The risk is therefore not the mechanism but *when*
the snapshot is taken: it must be after unlock, on the home screen, with the target app
never launched, or a "cold launch" assertion measures nothing (tools/test-guest-m0.py
enforces this with its home-band check).

Second trap found the same night: `--resume` uses the payload/kernel you pass now, so a
snapshot from a different kernel sha makes the ring dump addresses wrong.  A gate that
only greps for `SWEET ` must therefore FAIL on an empty ring instead of warning.

