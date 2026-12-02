# Legal notice — Sweet Runner

The short, user-facing legal notice for the runner (About box and
installer). The full licensing design — component table, GPLv2 written-offer
mechanism, release audit checklist, owner decisions — is in
`docs/LICENSING.md`; the runner's own code licence is in the repo `LICENSE`
file. Status: preparation only — no release has been cut yet, so this is the
text the runner will ship, not a notice already in users' hands.
Last checked 2026-12-02.

## Not affiliated with Apple

Sweet Runner is an independent project by Mohamed Ahmed. It is not
affiliated with, endorsed by, or sponsored by Apple Inc. Apple, iPhone,
iOS and macOS are trademarks of Apple Inc., registered in the U.S. and
other countries. Nothing in this project claims otherwise.

## Your iOS image comes from your own IPSW

Sweet Runner contains **no Apple software**. It does not ship a kernel,
a root filesystem, a dyld shared cache, or any other Apple binary, and it
never downloads or uploads one. The iOS image is built on your own machine
from an IPSW file you supply (PLAN-V2 W6). If you do not have an IPSW for
a device you own, the runner cannot build an image for you.

## Licences of what ships in the runner

| What | Licence | What it means for you |
| --- | --- | --- |
| Our own code (kernel patch series, shim, `tools/`, CI, docs) | Proprietary — **all rights reserved** (see the repo `LICENSE` file) | You may run it as part of Sweet Runner; you may not reuse or redistribute it. |
| The QEMU binary (our `ios-sweet-qemu` fork of `qemu-vphone`) | **GPLv2** | You have the right to the complete corresponding source. The installer carries a written offer naming the exact repo tag/commit the binary was built from; the source stays available for at least three years after the last distribution of that version. |
| `dynarmic` (vendored in the QEMU fork) | BSD-0 | Its licence text and copyright notice ship in the install. |
| `lzfse` (linked into the QEMU binary) | BSD-3 | Its licence text and copyright notice ship in the install. |
| `apfs-fuse` (image builder) | GPLv2 | Covered by the same written offer as the QEMU binary. |

The installed directory contains a `LICENSES/` folder with the full
licence texts (`GPLv2.txt`, `BSD-0-dynarmic.txt`, `BSD-3-lzfse.txt`,
`GPLv2-apfs-fuse.txt`) and a one-page `NOTICE.txt` summary naming each
component, its licence, and where its source lives. The runner's About
box shows the same notices — they are not buried.

The QEMU binary is not locked to our build: nothing in the runner stops
you from replacing it with your own build of `ios-sweet-qemu`.

## Signed releases

Every release artifact (installer, standalone QEMU binary, source
tarball) ships with a `SHA256SUMS` file, and the sums file is signed.
The signing key is held solely by the owner (Mohamed Ahmed) on his own
machine; only the public fingerprint is published, so you can verify a
release out of band:

- Key: RSA 4096, key ID `43142DDDF524E033`
- Fingerprint: `9A433AEE78EDD38218A5C6B843142DDDF524E033`
- Created 2026-12-02, expires 2046-11-27

If a checksum or a signature does not verify against that fingerprint,
do not install the artifact.

## No warranty

Sweet Runner is provided "as is", without warranty of any kind. It runs
an experimental iOS guest under emulation; expect slow performance,
missing features, and the occasional guest panic. Keep backups of
anything that matters: the runner's reset-to-clean exists for exactly
that reason.

## What is not supported yet (R11)

The runner states its limits honestly instead of letting you discover
them. As of 2026-12-02:

- **No GPU acceleration on x86.** The guest rasterises on the CPU; that
  is why the panel is 750x1334 and animations are trimmed
  (`docs/GPU-RESEARCH.md`).
- **No pinch gesture** until the guest driver carries multi-touch — the
  tablet path carries one pointer (PROGRESS.md, W5).
- **Scroll fps and resume time have no measured baseline yet.** The
  metric gate skips them until one is published
  (`docs/metrics-baseline.json`).
- **ARM64 Windows and ARM-host streaming numbers do not exist yet.**
  Do not treat the PLAN-V2 ladder's later rows as promises until a boot
  test runs on those tracks.

The full per-track expectations are in `docs/PERFORMANCE-EXPECTATIONS.md`.

## Sources

- `docs/LICENSING.md` — the full licensing and packaging design
- `LICENSE` — our own code's licence (proprietary, all rights reserved)
- `docs/PERFORMANCE-EXPECTATIONS.md` — per-track targets vs measured
- `docs/PLAN-V2.md` §2 (R1–R12), §9 (risks 8–9)
