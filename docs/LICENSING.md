# W11: Licensing & packaging

Licensing preparation note for PLAN-V2 W11 and M3 ("installer, recovery,
logs, docs, licence notices"). Status: preparation only — no release has
been cut, no notices have shipped yet. Last checked 2026-12-02.

## Why this exists

Two risks in PLAN-V2 §9 ride on getting this right:

- **Risk 8 — QEMU GPLv2 compliance slip** (prob low, impact high).
  Mitigation: separate repo, notices, source offer.
- **Risk 9 — Apple software redistribution** (prob certain, impact legal).
  Mitigation: user-supplied IPSW only.

Both are cheap to prevent now and expensive to fix after a release.

## Component table — what we use, what we ship, what it obliges

| Component | Licence | Do we ship it? | Obligation |
| --- | --- | --- | --- |
| Our own code in `albrans1bas-beep/ios-sweet` (XNU patch series, shim, `tools/`, CI, `docs/`) | Ours — **no LICENSE file exists in the repo yet** (verified 2026-12-02: `LICENSE` returns 404) | Yes, as source + in the runner | Choose a licence before the first release; until then it is unlicensed, which means nobody else may legally reuse it. This is an open decision for the owner, not a default. |
| `ios-sweet-qemu` (our QEMU fork: `qemu-vphone` tree + our patches + vendored `dynarmic`) | **GPLv2** (QEMU is GPLv2; the fork inherits it) | Yes, as a binary in the runner | Full GPLv2 compliance: ship the licence text, a written source offer, and keep the complete corresponding source available. See below. |
| `qemu-vphone` base (`YahiaAngelo/qemu-vphone`, QEMU 10.2.2 + iOS TCG work) | GPLv2 | Yes, inside the fork binary | Covered by the fork's GPLv2 compliance; keep its copyright notices intact. |
| `dynarmic` (vendored in the fork as a submodule) | **BSD-0** | Yes, inside the fork binary | Include the BSD-0 licence text and its copyright notice. BSD-0 asks for almost nothing, but the notice still ships. |
| `lzfse` (required by `hw/arm/apple-silicon/boot.c`) | BSD-3 | Yes, linked into the fork binary | Include the BSD-3 licence text and its copyright notice. |
| `apfs-fuse` (APFS DMG extraction from the user's IPSW) | GPLv2 | Yes, in the image builder | GPLv2 compliance again: licence text + source offer covers it too. |
| `reims-vgpu` / `metal2vulkan` (from `vphone-linux`, L2 GPU track) | GPLv2 | Not yet — research only (`docs/GPU-RESEARCH.md`) | No obligation until shipped; if it ever ships, it falls under the same GPLv2 handling as the fork. |
| `bifrost-emu` / FrostJIT | Unlicense | **No — reference only**, never a backend | None. Do not copy its code into the fork: it is incomplete (missing exceptions, SMC, ASIDs) and using it as a backend would be a design mistake, not just a licence one. |
| Apple software (iOS kernel, userland, IPSW contents) | Apple — proprietary | **Never** | The image is built from the user's own IPSW on their machine (PLAN-V2 W6). No Apple bits are redistributed, uploaded, or bundled in any release artifact. |

## GPLv2 compliance — the concrete mechanism

GPLv2 §3 gives three ways to satisfy the source obligation for a binary
distribution; we use the **written-offer** route (b), because the runner
is distributed as a Windows installer, not alongside a source tree:

1. **Separate repo is the source.** `ios-sweet-qemu` holds the complete
   corresponding source for the shipped QEMU binary: the `qemu-vphone`
   tree, our patches under `patches/sweet/`, the vendored `dynarmic`
   submodule, and the build scripts/CI that produce the binary. The
   offer points at that repo, at the exact tag/commit the binary was
   built from. A binary whose source commit cannot be named is not
   shippable.
2. **Written offer in the installer.** The installer (and the runner's
   About box) carries a `LICENSES/GPLv2-OFFER.txt` stating: the QEMU
   binary is GPLv2, the complete corresponding source is available at
   the named repo/commit, and a copy will be supplied on a durable
   medium for the cost of distribution on written request for at least
   three years after the last distribution of that version.
3. **Licence texts in the install.** `LICENSES/` in the installed
   directory contains: `GPLv2.txt` (full text), `BSD-0-dynarmic.txt`,
   `BSD-3-lzfse.txt`, `GPLv2-apfs-fuse.txt` (same GPLv2 text, separate
   file so each component's notice is unambiguous), and
   `NOTICE.txt` — a one-page plain-language summary naming each
   component, its licence, and where its source lives.
4. **No "further restrictions".** The runner must not wrap the QEMU
   binary in a licence, EULA click-through, or technical measure that
   forbids the user from replacing it with their own build. The
   installer may offer our build as the default; it must not lock the
   user to it.

## Apple bits — the hard line

- The IPSW wizard takes the user's own IPSW file, verifies it, and
  builds the image locally. It never downloads an IPSW, never uploads
  one, and never ships a pre-built image containing Apple code.
- Release artifacts contain **no** kernel, no root filesystem, no
  dyld shared cache, no Apple binaries of any kind. What a release
  *may* contain: our source, our tools, the QEMU fork binary, and docs.
- Checksums are recorded for the *user's* IPSW (so a rebuild is
  reproducible), never as a way to fetch Apple bits from us.

## Checksums + signed release artifacts

- Every release artifact (installer, standalone QEMU binary, source
  tarball) ships with a `SHA256SUMS` file, and the sums file itself is
  signed. The signing key and its fingerprint are published in the
  repo (not in the installer alone) so a user can verify out-of-band.
- The source tarball for a release is cut from the exact tagged commit
  the binary was built from, and the tag name appears in the written
  offer. If the tag and the binary disagree, the release is pulled.

## Release audit checklist (gate before any release)

Run this before cutting a release; a fail on any line blocks the release.

- [ ] `LICENSES/` present in the installer with all five files above.
- [ ] Written offer names the exact `ios-sweet-qemu` tag/commit the
      binary was built from; the tag exists and builds.
- [ ] No Apple binaries in any release artifact (scan the artifact
      file list; anything from an IPSW is a fail).
- [ ] `SHA256SUMS` present and signed; signature verifies against the
      published key.
- [ ] Our own code has a chosen licence and a `LICENSE` file in
      `ios-sweet` (open decision — see the component table).
- [ ] Runner About box shows the same notices as the installed
      `LICENSES/` directory (R11: unsupported features stated in the UI
      extends to licence information being visible, not buried).

## Open decisions for the owner

1. **Licence for our own code** — pick one before the first release
   (PLAN-V2 §11 asks whether GPLv2 is acceptable for the shipped QEMU
   binary; the same conversation decides our code's licence).
2. **Signing key** — who holds it, and where its fingerprint is published.
