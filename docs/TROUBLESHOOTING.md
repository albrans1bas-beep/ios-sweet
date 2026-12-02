# Troubleshooting

Every entry here is a problem that actually happened, with the cause
and the fix. If a symptom is not here, open an issue with the run
log and the framebuffer screenshot.

## The guest does not unlock, or taps do nothing

**Cause:** input only reaches the guest through virtio-input, which
only works with `--display egl-headless --gpu`. Without it, taps go
nowhere.

**Fix:** run with `--display egl-headless --gpu`. Unlock is a long
slow drag, not a flick: 60 steps × 45 ms from the bottom of the
screen (see `tools/sweet-input.py` and the unlock note in
`docs/PROGRESS.md`).

## The panel is still 1125×2436 after setting 750×1334

**Cause:** the size is forced in three places — the ADT canvas, the
SweetFramebuffer logical default, and the DSC UIScreen patch — and
with `sweetfb_native=1` the remaining source is the guest-side
surface (backboardd/SpringBoard).

**Fix:** none yet; this is the known W4 blocker. Setting the
boot-arg alone does not change it.

## Safari opens but stays blank

**Cause:** the guest has no NIC. iOS ships no virtio-net driver.

**Fix:** none yet; see `docs/VIRTIO-NET.md` for the plan (QEMU
usb-net + user NAT so the guest gets a `ue0` interface).

## Boot takes ~19 minutes to reach a usable UI

**Cause:** SpringBoard blocks in `-[ISDefaults init]` on the
`com.apple.mobilegestalt.xpc` helper round trip, and first-boot
LaunchServices seeding is slow under TCG (~1 bundle per 7 s).

**Fix:** none yet; this is the M0 work (`docs/LS-PRESEED.md`,
`docs/GESTALT-STANDIN.md`). A booted guest that already seeded is
fast — use `--resume` with a snapshot.

## The disk image is corrupt after a crash

**Cause:** QEMU was killed while writing the raw disk. A SIGKILL on
the raw disk corrupts HFS+.

**Fix:** always run with `--overlay`. The overlay takes the writes;
the clean root image is never touched. `tools/sweet-reset.py`
(dry-run by default) deletes only the overlay.

## `gh run download` stalls

**Cause:** known issue with large artifacts on this repo.

**Fix:** use `tools/sweet-image.py` and the `kernel-latest` rolling
release instead.

## Pushing a workflow file fails with 403

**Cause:** the Meta Muse AI GitHub App has no Workflows permission,
and that permission cannot be added from the repo's Settings page.

**Fix:** push workflow files with the GitHub PAT
(`~/workspace/custom-connectors/custom.github-pat/bin/push_workflow.py`).
Every commit it pushes carries author name Muse.

## An artifact upload fails with "storage quota has been hit"

**Cause:** the repo's Actions storage quota is full. Usage is
recalculated every 6–12 hours.

**Fix:** do not upload large binaries as artifacts (see
`.github/workflows/qemu-build.yml`: the build is proven by its log,
not by an upload). Old artifacts expire by their retention days;
check what is using the space before adding a new upload.

## The metric gate fails the build

**Cause:** `boot_to_home`, `tap_latency_ms` or `app_launch_s`
degraded more than 20% against `docs/metrics-baseline.json`
(PLAN-V2 §7).

**Fix:** read `metrics.json` from the run's logs artifact and compare
each metric with the baseline. If the regression is real, fix the
change; if the baseline is stale, update it with a measured run and
say why in the commit message.

## The guest hangs and the run never finishes

**Cause:** usually the guest is stuck in a daemon round trip (see the
19-minute boot above) and QEMU is still running.

**Fix:** `tools/sweet-watchdog.py` — it reports a hang when no run
output changes for 300 s, and `--kill --pid` SIGTERMs QEMU. Check
the ring dump (`tools/sweet-log-bundle.py`) for the last thing the
guest did.

## A run finished but has no logs artifact

**Cause:** the upload step failed, most often the storage quota
above, or the run was cancelled before the upload.

**Fix:** check the run's "Upload logs" step. Without the artifact
there are no screenshots and no metrics from that run; the next run
is the one to watch.

## Things that do not work yet (not bugs)

Wi-Fi, Bluetooth, cellular, audio, camera, sensors, GPS, Face ID /
SEP, App Store and Apple ID sign-in, and leaving an app with the home
gesture. These are known gaps, not something a retry will fix.
