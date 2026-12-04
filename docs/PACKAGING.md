# Packaging & installer — design note (M3 / W6)

Design note for the PROGRESS.md item "Packaging + installer + GPLv2
notices" (M3 v1.0 Windows product). Status: design only — no installer
exists yet, no release has been cut. The licence side is already
decided in `docs/LICENSING.md` (component table, GPLv2 written-offer
mechanism, signed `SHA256SUMS`, release audit checklist) and the
user-facing text in `docs/LEGAL-NOTICE.md`; this note covers only the
installer mechanics those docs assume: what a release is, what the
installer puts where, first run, uninstall, and updates. Last checked
2026-12-02.

## Current state (2026-12-02)

- The runner window is WinUI 3 (Windows App SDK) — `docs/LAUNCHER-UI.md`.
  The prototype is Tkinter (`tools/sweet-runner-ui.py`); the WinUI 3
  window is still the v1.0 target, and it spawns `qemu-sweet.py` as a
  child process and owns its lifetime.
- There is no auto-update, no crash reporter, no telemetry
  (`docs/LAUNCHER-UI.md`) — the log bundle is the support channel.
- The runner ships as a signed installer only, with Mohamed's key, on
  his machine; CI never signs (`docs/LAUNCHER-UI.md`, `docs/LICENSING.md`).
  Key: RSA 4096, key ID `43142DDDF524E033`, fingerprint
  `9A433AEE78EDD38218A5C6B843142DDDF524E033`.
- QEMU on Windows is the pinned installer `qemu-w64-setup-20260811.exe`
  (QEMU 11.1.0, SHA-512 checked — `.github/workflows/windows-smoke.yml`,
  run 3 GREEN); `qemu-sweet.py` finds it via `QEMU_SYSTEM_AARCH64` or
  `PATH` (`docs/IPSW-WIZARD.md`).
- Our QEMU fork (`ios-sweet-qemu`, `vphone` @ `74a7cda5`) builds in
  Linux CI only (`qemu-fork-build.yml`, first build run `46824256103`
  GREEN). No Windows build of the fork exists yet, so the fork binary
  cannot ship in the installer until one does.
- The image is built from the user's own IPSW on their machine
  (`docs/IPSW-WIZARD.md`): `rootfs.img` (15G in CI, 16G default),
  `payload.bin`, kernel fetched from `kernel-latest`. No Apple bits in
  any release artifact (`docs/LICENSING.md`).
- Settings live in the one JSON file `sweet-settings.py` reads
  (`docs/LAUNCHER-UI.md`); it has no version field yet.

## What a release is

One signed installer, one signed checksums file, one source pointer:

- `SweetRunner-<version>-setup.exe` — the signed installer (see §3).
- `SHA256SUMS` + `SHA256SUMS.sig` — signed with Mohamed's key, on his
  machine (`docs/LICENSING.md`).
- The tag the installer was built from (`v0.x.y`, §6) — the same tag
  appears in the written offer (`docs/LICENSING.md`) and in the
  runner's About box, so a binary whose source commit cannot be named
  is not shippable.
- No Apple bits: no kernel, no root filesystem, no dyld shared cache,
  no Apple binaries of any kind in any release artifact
  (`docs/LICENSING.md`). What a release *may* contain: our source, our
  tools, the QEMU binary (once it builds on Windows), and docs.

## Installer tool — recommendation, owner decides

| Tool | For | Against |
| --- | --- | --- |
| **Inno Setup (recommended for v1.0)** | Free, scripted, single `.exe`, full control over files and registry, no container, well-known for open-source Windows apps | Not the "native" WinUI 3 packaging; no Store path |
| WiX Toolset / MSI | Standard enterprise installer, good for machine-wide installs | Heavier authoring (XML) for the same single-file result |
| MSIX (Windows App SDK native) | Clean install/uninstall, Store-ready | App-container restrictions fight what the runner does: it spawns `qemu-system-aarch64.exe` as a child process, writes multi-GB images under `%LOCALAPPDATA%`, calls WSL2, and needs broad file access |

Recommendation: **Inno Setup for v1.0**, a single signed `.exe`, a
per-user install (no admin — see §4). Revisit MSIX only if a Store
listing is ever wanted. The choice is the owner's; the rest of this
note does not depend on it.

## Install layout

Per-user install, no admin required for the runner itself:

```text
%LOCALAPPDATA%\Programs\Sweet Runner\
    SweetRunner.exe            WinUI 3 window
    tools\                    the tools the window shells out to (§5)
    LICENSES\                 GPLv2.txt, BSD-0-dynarmic.txt,
                              BSD-3-lzfse.txt, GPLv2-apfs-fuse.txt,
                              NOTICE.txt, GPLv2-OFFER.txt
                              (docs/LICENSING.md — all five files,
                              present in the installer or it does
                              not ship)
```

Per-user data — never inside the program directory, so an upgrade or
uninstall cannot take it by accident:

```text
%LOCALAPPDATA%\SweetRunner\
    settings.json             the one file sweet-settings.py reads
    images\                   IPSW cache, rootfs.img, payload.bin,
                              kernel (hours of work — see §7)
    overlays\                 qcow2 overlays (mandatory — a bad boot
                              must never corrupt the clean root)
    snapshots\                snapshot state
    rundirs\                  qemu.log, serial.txt, metrics.json
    log-bundles\              exported log-bundle.zip files
```

- Disk budget: the wizard already refuses to promise a build on a
  volume with < 20 GB free (`docs/IPSW-WIZARD.md`); the installer
  applies the same check to the data drive before installing, and
  states the number instead of failing obscurely.
- The installer never writes into `C:\Program Files` and never asks
  for admin for the runner itself. The only step that may need admin
  is the QEMU prerequisite (§5), and that is a separate, explicit
  prompt, not a silent elevation.

## QEMU — prerequisite now, bundled later

Until the fork builds on Windows, the runner uses the pinned upstream
QEMU 11.1.0 installer, not a bundled binary:

1. The installer checks for QEMU the same way `qemu-sweet.py` does:
   `QEMU_SYSTEM_AARCH64`, then `PATH`, then the launcher's fallback
   directories (`{commonpf64}\QEMU`, `{commonpf64}\qemu`,
   `C:\Program Files\QEMU`, `D:\QEMU`, `D:\qemu`) — issue #28. The
   native probes use `{commonpf64}`, not `{pf}`: Setup runs in
   32-bit install mode by default, so `{pf}` is the x86 Program
   Files path and would select an old x86 QEMU before the native
   one (issue #37). A pinned binary found only through a fallback
   directory counts as found.
2. If it is missing (or a different version), the installer offers to
   run the pinned installer (`qemu-w64-setup-20260811.exe`, SHA-512
   checked — `.github/workflows/windows-smoke.yml`) and refuses to
   promise a boot until it is there. It never downloads an unpinned
   QEMU.
3. Once the fork builds for Windows, the fork binary ships inside
   the installer instead and this prerequisite goes away. The
   written offer then names the exact `ios-sweet-qemu` tag/commit
   the binary was built from (`docs/LICENSING.md`) — a fork binary
   whose source commit cannot be named is not shippable.

## How the Python tools ship — open, decide before the installer is built

The runner shells out to the Python tools (`qemu-sweet.py`,
`sweet-runner.py`, `sweet-settings.py`, `sweet-shot.py`,
`sweet-reset.py`, `sweet-log-bundle.py`, `sweetctl.py` — see
`docs/LAUNCHER-UI.md`), and a user's Windows machine does not
necessarily have Python. The installer must ship the tools in a form
that runs without the user installing Python first. Options, in
order of preference:

1. Freeze the tools the runner calls into single-file executables
   (PyInstaller or equivalent) and ship those.
2. Bundle an embedded Python runtime (`python-embed`) and ship the
   `.py` files against it.

Either way the window keeps shelling out to the tools — it never
re-implements them (`docs/LAUNCHER-UI.md` stop rule). Decide with a
one-day spike on the user's machine before the installer is built;
do not guess, and do not ship an installer that assumes Python is
already installed. The spike plan is written —
`docs/PYTHON-SHIPPING.md` (spike hypothesis: embeddable Python 3.12
+ the `.py` files, since the tools invoke each other as
`[sys.executable, <sibling>.py]` and freezing would need a dispatch
rewrite; the spike itself still has to run on the user's machine).

## First run

The first-run screen is the IPSW → image wizard (`docs/IPSW-WIZARD.md`):
pick the user's own IPSW, build the image (path A under WSL2) or
download the CI-built image (path B), then land on the main window.
No account, no telemetry, no crash reporter. The wizard's budget
(≥ 20 GB free, build well over an hour, first cold boot ~38 min) is
shown before the user commits, not after.

## Uninstall

- Removes the program directory and the Start-menu entry.
- **Keeps `%LOCALAPPDATA%\SweetRunner` by default.** The images are
  hours of work (build + first boot); deleting them silently on
  uninstall would destroy the user's only copy. The uninstaller
  offers an explicit "also delete my images and settings" checkbox,
  unchecked by default, and names what it will delete before it does.
- Never deletes the user's IPSW cache without asking — the IPSW is
  the user's own file, not ours to throw away.

## Updates — manual, never automatic

There is no auto-update (`docs/LAUNCHER-UI.md`). The runner offers a
manual "Check for updates", which fetches the latest release tag —
the repo is private, so the check goes through `gh` with the user's
GitHub auth, the same mechanism as the wizard's path B
(`docs/IPSW-WIZARD.md`). A new version means the user downloads the
new signed installer; an in-place upgrade keeps
`%LOCALAPPDATA%\SweetRunner` untouched. A downgrade is refused with
a plain message until the settings file carries a version field —
add one to `sweet-settings.py` before the first update ships, so an
old runner never silently reads a newer settings file.

## Versioning

- One channel, no beta split until v1.0 ships: versions are git tags
  `v0.x.y` on `albrans1bas-beep/ios-sweet`, and the tag is the version
  the installer reports, the About box shows, and the written offer
  names.
- CI does not build the installer today. `host-tools.yml` runs
  `tools/test_sweet_packaging.py`, which compiles the real script
  whenever Inno Setup 6.3+ is on the host: the `windows-latest` runner
  has it (so the compile runs there), the `ubuntu-latest` one does not
  (it prints two loud SKIPs instead). The unsigned release artifact is
  still built on the owner's machine and signed there (signing happens
  only there — `docs/LICENSING.md`). An unsigned installer is never
  published as a release.
- Building it needs Inno Setup **6.3 or newer**: `x64os` and BOM-less
  UTF-8 `.iss` support both start in 6.3.

## What the installer must never do

- Ship Apple bits, or fetch them from us (`docs/LICENSING.md`).
- Lock the QEMU binary: nothing in the runner stops the user from
  replacing it with their own build of `ios-sweet-qemu`
  (`docs/LEGAL-NOTICE.md`).
- Install without the `LICENSES/` directory, or with a written offer
  that does not name the exact source tag/commit
  (`docs/LICENSING.md` release audit checklist — a fail on any line
  blocks the release).
- Phone home, install telemetry, or require an account.
- Assume Python is installed (§5), or assume WSL2 is present — the
  wizard checks WSL2 prerequisites on the user's machine and refuses
  path A plainly when they fail (`docs/IPSW-WIZARD.md`).

## Acceptance

- Install on a clean Windows VM (`windows-latest` smoke extended,
  or a clean VM): installer runs without admin, `LICENSES/` present,
  QEMU prerequisite detected or installed, first-run wizard builds
  or downloads an image, guest boots.
- Uninstall keeps `%LOCALAPPDATA%\SweetRunner`; reinstall finds the
  images and boots without rebuilding (R1, R7).
- Log bundle export and About-box notices work after install
  (R10, R11).
- `SHA256SUMS` verifies against the published fingerprint
  (`9A433AEE78EDD38218A5C6B843142DDDF524E033`); a bad signature is a
  failed release, not a warning.

## Stop rule

If the chosen installer tool cannot produce a signed single-file
installer that installs without admin and launches the WinUI 3
window on a clean VM, stop and revisit the tool choice. Do not ship
a zip-with-instructions as v1.0 — the installer *is* the R1
deliverable ("install on Windows … < 45 min, wizard").

## Open questions

1. Installer tool: Inno Setup (recommended), WiX/MSI, or MSIX —
   the owner's call.
2. How the Python tools ship (§5): freeze vs embedded runtime —
   spike plan written in `docs/PYTHON-SHIPPING.md` (hypothesis:
   embeddable Python 3.12 + the `.py` files); the spike itself still
   has to run on the user's machine.
3. Per-user vs machine-wide install: per-user is recommended here
   (no admin, data stays with the user); machine-wide is only
   needed if several users share one machine.
4. Update check against a private repo: `gh` auth is assumed —
   confirm the flow works without a GitHub CLI install, or make the
   wizard's `gh` check a prerequisite.
5. Settings version field: add to `sweet-settings.py` before the
   first update ships (§8).
6. Windows build of the `ios-sweet-qemu` fork: until it exists, the
   pinned upstream QEMU installer stays a prerequisite (§5).

## Sources

- `docs/LICENSING.md` — component table, GPLv2 written offer,
  signed checksums, release audit checklist, owner decisions
- `docs/LEGAL-NOTICE.md` — user-facing notice (About box + installer)
- `docs/LAUNCHER-UI.md` — WinUI 3 window, no auto-update, signing
  only on the owner's machine
- `docs/IPSW-WIZARD.md` — first-run wizard, pinned QEMU installer,
  WSL2 prerequisites, disk budget
- `docs/PLAN-V2.md` §2 (R1, R7, R10, R11), §11 (W11)
- `.github/workflows/windows-smoke.yml` — QEMU 11.1.0 install on
  windows-latest, run 3 GREEN (`46826373214`)
