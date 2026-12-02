# Quick start — Sweet Runner (QEMU)

Run the iPhone X iOS 16.7.16 (20H392) userland under QEMU on a Windows or
Linux host. This is the "Sweet Runner" recipe from the README, written as
steps. The phone path (Redmi Note 10 Pro hardware) is in the README; this
doc is only the QEMU path.

Current state (2026-12-02): cold boot to a usable touch-driven UI takes
~38 minutes on 2 vCPUs; a resumed snapshot is back in ~10 s. See
`docs/PERFORMANCE.md` for the measured baseline and `docs/PLAN-V2.md` for
what is still missing. If something below fails, check
`docs/TROUBLESHOOTING.md` first.

## 0. Prerequisites

- A Windows or Linux host. The repo's CI builds the kernel
  (`.github/workflows/xnu.yml`) and the root image
  (`.github/workflows/rootfs.yml`); you do not need a Mac or a phone.
- The iPhone X iOS 16.7.16 IPSW, if you build the root image yourself
  (`tools/mkiosroot.sh` takes the OS, SystemOS and AppOS disk images
  from it — see the README §2). Or download the CI-built root image.
- Python 3 and QEMU. The repo's own build
  (`.github/workflows/qemu-build.yml`, QEMU 11.1.3, `-march=native` + LTO)
  is the measured one; stock QEMU also boots.
- 2 vCPUs is the fast and stable setting; 4 vCPUs adds nothing, because
  the bring-up stall is serial-bound.

## 1. Get the kernel and the root image

From CI (no local build needed):

```sh
gh run download -R albrans1bas-beep/ios-sweet -n xnu-kernel -D xnu/out
# root image: the rootfs.yml run's artifact, or build it locally:
tools/mkiosroot.sh OS.dmg SystemOS.dmg AppOS.dmg ios16-root.img 16G
sudo python3 tools/sweet-root-tweaks.py /mnt/iosroot   # on the mounted image
```

`sweet-root-tweaks.py` applies the bring-up changes: it skips Setup, seeds
the activation state, removes the baseband daemon, and disables the
watchdogs that kill slow apps. Its header explains each change.

## 2. Pack the payload

```sh
python tools/mkpayload.py kernel.development.sweet sweet-qemu.adt payload.bin \
    --cmdline "rd=vroot0 debug=0xc serial=3 cpus=2 keepsyms=1 \
    unentitled_ios_sim_launch ignition_level=1 launchd_unsecure_cache=1 \
    launchd_ios_sessions=1 sweetvio_test=1 sweetfb_noconsole=1 \
    sweet_nosave sweet_nosync=1 -noprogress wdt=-1"
```

`mkadt.py` builds `sweet-qemu.adt` from the iPhone X device tree
(`tools/remotezip.py` can fetch the `DeviceTree.d22ap.im4p` from the IPSW
without downloading the whole file — see the README §2).

## 3. Boot it

```sh
python tools/qemu-sweet.py payload.bin run/live --secs 14400 --snap-every 600 \
    --smp 2 --input both --display egl-headless --gpu --overlay \
    --disk rootfs.img --kernel kernel.development.sweet \
    --dump-symbol sweet_log_ring:0x400000 --dump-symbol sweet_log_total:8
```

Notes:

- `--overlay` is mandatory. Without it the first-boot root gets corrupted
  if QEMU is killed; the overlay takes the writes and the clean root image
  is never touched.
- `--display egl-headless --gpu` is mandatory for input: without it, taps
  never reach the guest.
- `--secs` is guest wall time and ends the run, so use a large value
  (14400) for an interactive session.
- The boot prints the QMP address (e.g. `tcp:127.0.0.1:51782`). Every
  control tool below needs it as `--mon`.
- `--snap-every 600` saves a snapshot every 10 minutes, so `--resume`
  (step 6) has something to load.

What to expect: ~5 min to the first container-manager crash, ~19 min to
the self-wake, ~38 min to a usable touch-driven UI. Measured baseline:
`boot_to_home` 2280 s, `tap_latency_ms` 9700 ms, `app_launch_s` 18.9 s
(`docs/metrics-baseline.json`).

## 4. Watch it

```sh
python tools/sweet-view.py --outdir run/live --fps 2 --scale 3
```

Scale 3 is a 375×812 window; scale 2 is taller than a 1080p screen.

## 5. Drive it

Unlock is a long slow drag, not a flick:

```sh
python tools/sweet-input.py --mon tcp:127.0.0.1:51782 --outdir run/live \
    --steps 20 --ms 30 swipe 562 2400 562 600      # unlock
python tools/sweet-input.py --mon tcp:127.0.0.1:51782 --outdir run/live \
    tap 200 400                                     # tap (x, y in panel pixels)
python tools/sweet-input.py --mon tcp:127.0.0.1:51782 --outdir run/live key home
```

Type text with the host keyboard instead of tapping each letter:

```sh
python tools/sweet-keys.py --mon tcp:127.0.0.1:51782 --type "Hello"
```

Take a screenshot at any time (exit 3 if the frame is blank):

```sh
python tools/sweet-shot.py --mon tcp:127.0.0.1:51782 --outdir run/live \
    --fail-on-blank
```

Tap Settings and confirm the guest really ran it: the ring log should show
`exec Preferences` and the Settings list (Airplane Mode / Wi-Fi /
General …). Read the ring without rebooting:

```sh
python tools/_ringprobe.py tcp:127.0.0.1:51782 run/live
```

## 6. Resume, pause, shut down

The second boot is the fast one — snapshots make the 38-minute cold boot
optional:

```sh
python tools/qemu-sweet.py payload.bin run/live --resume --overlay \
    --disk rootfs.img   # + the same --smp/--input/--display/--gpu flags as step 3
```

Or control a running guest over QMP:

```sh
python tools/sweet-runner.py --mon tcp:127.0.0.1:51782 status
python tools/sweet-runner.py --mon tcp:127.0.0.1:51782 pause
python tools/sweet-runner.py --mon tcp:127.0.0.1:51782 resume
python tools/sweet-runner.py --mon tcp:127.0.0.1:51782 snapshot-save clean-boot
python tools/sweet-runner.py --mon tcp:127.0.0.1:51782 snapshot-list
python tools/sweet-runner.py --mon tcp:127.0.0.1:51782 shutdown
```

Snapshot save/load pause the guest first, so the snapshot is consistent.

Settings (RAM, vCPUs, panel, scale, tb-size, GPU, input, display, CPU)
live in one JSON file — `tools/sweet-settings.py set/get/reset/validate`,
and `qemu-args` prints the flags `qemu-sweet.py` accepts.

## 7. When it breaks

- Guest hangs and the run never finishes:
  `tools/sweet-watchdog.py` reports a hang when no run output changes for
  300 s (`--kill` SIGTERMs QEMU).
- Collect everything for a bug report:
  `tools/sweet-log-bundle.py` zips the ring dump, QEMU log, screenshots
  and `metrics.json` (never the disk images).
- Back to a clean image: `tools/sweet-reset.py` (dry-run by default)
  deletes only the overlay and framebuffer outputs, never the clean root.
- `docs/TROUBLESHOOTING.md` has every failure seen so far, with cause
  and fix.

## 8. What does not work yet

No Wi-Fi, Bluetooth, cellular, audio, camera, sensors, GPS, Face ID /
SEP, App Store or Apple ID sign-in, and you cannot leave an app with the
home gesture yet. Safari opens but stays blank (no NIC yet — see
`docs/VIRTIO-NET.md`). The 750×1334 panel profile does not take effect
yet (known W4 blocker). These are known gaps, not bugs to retry.
