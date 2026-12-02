# IPSW → image wizard — design note (M3, build-order step 7)

Status: implemented in the runner prototype (`tools/sweet-runner-ui.py`,
"Wizard" button, `RunnerModel` wizard methods, 158 checks in
`tools/test_sweet_runner_ui.py`). This is the last prototype step of
the `docs/LAUNCHER-UI.md` build order: the first-run screen that turns the
user's own IPSW into a bootable image on their Windows machine, then lands
on the main window. The decisions below are what the wizard
implements, in this order, and the stop rules say when it must refuse
instead of guessing.

One step still has no standalone tool yet, so the wizard reports it
as "no tool yet" instead of running it: the DSC patch is inline
Python in rootfs.yml — extracting it into
`tools/sweet-dsc-patch.py` is the next piece, and until then path A
stops at the DSC step. The dmg extract is done:
`tools/sweet-dmgs.py`, wired into the wizard, so path A now runs
past the dmgs step. The WSL2
prerequisite check is implemented but still unverified on the user's
machine (it only runs on Windows), and the `--wsl-tools` checkout
path must be set before any path-A step runs.

## What the wizard produces

Exactly what CI produces today, from the same inputs, so a wizard-built
image and a CI-built image are interchangeable:

- `rootfs.img` — the HFS+ iOS root (`tools/mkiosroot.sh`, 15G in CI,
  16G default), tweaks applied (`tools/sweet-root-tweaks.py`), DSC
  patches applied (the two `mov w0,#0; ret` patches in rootfs.yml).
- `payload.bin` — kernel + ADT + boot-args (`tools/mkpayload.py`).
- The kernel itself comes from CI (`.github/workflows/xnu.yml`,
  `kernel-latest` release), not from the wizard: the wizard never builds
  XNU on the user's machine.

The wizard pins the IPSW the same way CI does: device `iPhone10,3`,
build `20H392` (`.github/workflows/rootfs.yml`, `IPSW_DEVICE` /
`IPSW_BUILD`). It pins the build number, not the marketing version —
the README/QUICKSTART version string next to that build number
disagrees with it, so the build number is the only identifier the
wizard trusts. A different IPSW is a user choice, offered as an
explicit "use another IPSW" path, never a silent upgrade.

## Two paths, in this order

The wizard offers the download path first and the build path second.
Both end at the same three files; the main window cannot tell which
path produced them.

### Path B (first): download the CI-built image

1. The wizard checks, via `gh`, whether the user's own private repo
   has a `rootfs` image artifact (the rootfs.yml run's artifact, or a
   `kernel-latest` release for the kernel). This is the user's own CI
   output, fetched back to their own machine — no Apple bits are
   redistributed to anyone (`docs/LICENSING.md`).
2. If no image artifact exists, the wizard says so plainly — "no image
   published yet: run rootfs.yml with `keep_image` on, or build
   locally" — and offers path A. It never fails obscurely and never
   downloads a partial artifact. (CI only uploads the ~6 GB image when
   the run is dispatched with `keep_image: true`; the storage-quota
   lesson is why the upload is opt-in.)
3. The kernel is always fetched from `kernel-latest` the same way
   rootfs.yml fetches `mgprobe` / `sweetbridge` from it.

### Path A (second): build on the user's machine

This is the CI `rootfs.yml` flow, run under WSL2, step for step:

1. **Download the IPSW** from Apple with the `ipsw` tool
   (`blacktop/ipsw`, the same tool CI uses: `ipsw download ipsw
   --device iPhone10,3 --build 20H392`). The IPSW stays on the user's
   machine and is cached, so a rebuild never re-downloads it.
2. **Extract the three OS dmgs** from `BuildManifest.plist`
   (OS / SystemOS / AppOS) — `tools/sweet-dmgs.py IPSW --out dmgs`,
   the same selection rootfs.yml does.
3. **Build the root** — `tools/mkiosroot.sh OS.dmg SystemOS.dmg
   AppOS.dmg rootfs.img 15G`. This is a Linux flow: `apfs-fuse`
   (built from source, pinned to `66b86bd` in CI), `hfsprogs`,
   loop mounts, `sudo`, `rsync -aH` as root.
4. **Apply the root tweaks** — mount the image (`mount -t hfsplus
   -o loop,force`), run `tools/sweet-root-tweaks.py`, unmount.
   With a `sweetbridge` binary fetched from `kernel-latest`, pass
   `--install-bridge`; without one, the image ships without the
   bridge, exactly as CI does — the wizard never fails the build
   over a missing optional helper.
5. **Patch the DSC** — the same two vaddrs rootfs.yml patches
   (`0x189089614`, `0x19c57c430`), with the same prologue check
   before overwriting.
6. **Pack the payload** — `tools/mkadt.py` + `tools/mkpayload.py`
   with the boot-args from `docs/QUICKSTART.md`.
7. **Hand off to the main window** with the three paths
   (payload, rootfs image, kernel). The window boots with
   `tools/qemu-sweet.py` exactly as QUICKSTART does: `--overlay`
   (mandatory — a bad boot must never corrupt the clean root),
   `--gpu`, `--display sdl` on Windows, `--smp 2`,
   `--snap-every 600`.

## What the wizard must verify before it promises path A

WSL2 is the only Windows route for path A, and two of its
prerequisites are **unverified** — the wizard checks them on the
user's machine before starting, and refuses path A with a plain
message if either fails:

- `modprobe hfsplus` works in WSL2 (the WSL2 kernel may not ship
  the hfsplus module; CI installs `linux-modules-extra` on Ubuntu
  runners for exactly this reason).
- FUSE works in WSL2 (`apfs-fuse` needs it), loop mounts work, and
  `sudo` is available.

If WSL2 is absent, or either check fails, path A is closed and the
wizard says so — it does not attempt a native-Windows build of a
Linux flow. Path B stays available. This check is the first thing
the wizard implementation must run on the user's machine; until it
runs, path A is "probably works", not "works".

Also verified on the user's machine at wizard time, not assumed:
QEMU for Windows is the pinned installer
(`qemu-w64-setup-20260811.exe`, QEMU 11.1.0, SHA-512 checked —
`.github/workflows/windows-smoke.yml`); `qemu-sweet.py` finds it via
`QEMU_SYSTEM_AARCH64` or `PATH`.

## Progress, resume, and failure handling

- **Budget shown up front**: the IPSW download plus the build needs
  tens of GB free (CI only trusts a volume with ≥ 20 GB free), the
  build itself runs well over an hour (CI `rootfs.yml` timeout is
  150 min), and the first cold boot is ~38 min
  (`docs/PERFORMANCE.md`). The wizard says this before the user
  commits to the download, not after.
- **Resumable**: every step is skippable when its output already
  exists — cached IPSW, extracted dmgs, built image, fetched kernel.
  Re-running the wizard after a failure resumes at the failed step;
  it never restarts from the download.
- **A failed build never deletes a good image**: the new image is
  built to a temporary name and renamed into place only when the
  DSC-patch step and a `fsck.hfsplus -fy` pass. A previous good
  image stays bootable throughout.
- **Each step's failure names the step and the fix**, in the
  `docs/TROUBLESHOOTING.md` pattern: which command failed, what it
  means, what to do. The wizard shows the step's log lines, not a
  generic "something went wrong".
- **No upload, ever**: the IPSW and the built image never leave the
  user's machine. The only network traffic is the IPSW download from
  Apple and the `gh` fetch of the user's own CI artifacts.

## Handoff to the main window

The wizard does not invent new settings keys. `sweet-settings.py`
owns RAM / vCPUs / panel / scale / tb-size / GPU / input / display /
CPU — it has no disk, kernel or payload key, and the wizard does not
add one in this note. The wizard passes the three paths to the main
window, which passes them to `qemu-sweet.py` as the positional
payload plus `--disk` and `--kernel`. Whether image paths belong in
the settings file is an open decision for the settings work, not
for this note.

## What is deliberately not in the wizard

- No phone path. The Redmi Note 10 Pro hardware route is README-only;
  the wizard is the QEMU path.
- No auto-update of the IPSW, the kernel, or QEMU. The wizard builds
  the pinned versions; updating a pin is a separate decision.
- No telemetry, no crash reporter, no account. The log bundle is the
  support channel (`docs/LAUNCHER-UI.md`).
- No second implementation of any step: the wizard shells out to
  `mkiosroot.sh`, `sweet-root-tweaks.py`, `mkadt.py`, `mkpayload.py`
  and `qemu-sweet.py`, exactly as the window shells out to the
  control tools. If a tool is missing or exits non-zero, the wizard
  shows the error; it does not guess.

## Open items (unblocking order)

1. Run the WSL2 prerequisite check on the user's machine
   (`hfsplus`, FUSE, loop mounts, `sudo`) — decides whether path A
   is real or closed. The check is implemented (`wizard_check_wsl`,
   `sudo -n` so a password prompt fails instead of hanging) but
   still unverified on the user's machine — it only runs on Windows.
2. Confirm a `rootfs` image artifact exists (or dispatch rootfs.yml
   with `keep_image`) so path B has something to download.
3. ~~Implement the wizard UI in the runner (Tkinter prototype first,
   WinUI 3 for v1.0) over the steps above.~~ Done in the prototype
   (`tools/sweet-runner-ui.py`, "Wizard" button, 158 checks in
   `tools/test_sweet_runner_ui.py`); WinUI 3 for v1.0 still open.
   One step (DSC patch) still reports "no tool yet" until
   `tools/sweet-dsc-patch.py` exists; the dmg extract is wired to
   `tools/sweet-dmgs.py`.
4. Decide whether image paths belong in `sweet-settings.py`.
