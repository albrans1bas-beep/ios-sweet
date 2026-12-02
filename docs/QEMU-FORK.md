# The ios-sweet-qemu fork (S3)

2026-12-02. Design note for the PROGRESS.md item
"Create `ios-sweet-qemu` repo from `qemu-vphone`" (S3 dynarmic
accelerator). This is the import procedure, the nettle fix, the CI
plan and the patch layout — the repo creation itself is the next
step after this note.

## 1. What the fork is for

`ios-sweet-qemu` is the home of every QEMU-side change the plan
needs, on top of a QEMU tree that already knows how to run an iOS
guest:

- the RAM-framebuffer display console from `docs/DISPLAY-PATH.md`
  §3A (the only route to QEMU's own display path, and the thing
  that removes the 11 MB/frame QMP copy);
- the panel-profile and TCG tuning defaults (`tb-size`, display
  default) once the guest side lands;
- later, `accel/dynarmic` (S3) and the L2 GPU work
  (`docs/GPU-RESEARCH.md`, `reims-vgpu` / `metal2vulkan`).

Upstream QEMU 11.1.3 (our own-build workflow, `.github/workflows/
qemu-build.yml`) stays the shipped TCG baseline until this fork
boots iOS. The fork does not replace it on day one.

## 2. The upstream, verified 2026-12-02

Source: `YahiaAngelo/qemu-vphone`, default branch `vphone`
(about 398 MB on GitHub). `VERSION` on that branch reads
`qemu-vphone-0.1.0_QEMU-10.2.2_10.1.3_hybrid` — a QEMU 10.2.2
base. Head commit at the time of writing is
`74a7cda52b41843da77fc1091c439c03dd56104d` (2026-11-11); pin
to a recorded commit, do not track a moving branch (upstream
also has an `ios18-wip` branch and several `vphone-*` experiment
branches).

It is a fork of `ChefKissInc/QEMUAppleSilicon`, itself derived
from QEMU. On the `vphone` branch it adds, per its README:

- `-M vresearch101`: Apple's virtual research platform (the board
  Virtualization.framework presents to an iOS guest), with SEP,
  GIC, AVP devices, NVRAM and firmware store;
- `-cpu apple-gxf`: an AArch64 CPU with Apple's GXF extension;
- `usb-touchscreen` (a Virtualization.framework-compatible HID
  touchscreen), xHCI and hub fixes, vhost-vsock queue sizing;
- the `apple-gfx-mmio` paravirtual GPU device, backed by
  `reims-vgpu`, which links into QEMU as a static library;
- TCG performance work for iOS guests (16 KiB target pages, jump
  cache and lookup changes, TLB tuning), each switchable by an
  environment variable documented in vphone-linux's
  `docs/PERFORMANCE.md`.

Build and usage instructions live in `vphone-linux`; this
repository is consumed there as a submodule. Our guest is iOS
16.7.16 (20H392) on our own `virt` machine, not vphone-linux's
`vresearch101` setup — the fork gives us the TCG work and the
machine model, and our payload (kernel + ADT from the `ios-sweet`
CI) is what boots on it. Whether `-M vresearch101` or `-M virt`
is the right machine for our payload is decided by the first
boot attempt, not by this note.

## 3. Licence: GPLv2, separate public repo

QEMU is GPLv2 and the fork inherits it — the `LICENSE` file
carries the QEMUAppleSilicon notice unchanged. That decides the
repo shape, per `docs/LICENSING.md`:

- `ios-sweet-qemu` is a **separate, public** repo under
  `albrans1bas-beep`. It is the GPLv2 written-offer mechanism:
  anyone who receives our QEMU binary gets the source here.
- Our patches in `patches/sweet/` are GPLv2 too once
  distributed — that is the price of shipping a QEMU fork, and
  it does not touch the proprietary code in `ios-sweet` itself
  (our own code stays all rights reserved, per the W11 owner
  decision; the fork contains no Apple bits and no `ios-sweet`
  code).
- Keep the upstream history intact on import (no squash): it
  preserves attribution and is what the written offer points at.

## 4. The nettle blocker is already solved upstream

`meson.build:1764` requires `nettle >= 3.10` (when gcrypt is not
used). Ubuntu 24.04 LTS ships nettle 3.9.1 (`3.9.1-2.2build1.1`
in noble), so a plain `apt install libnettle-dev` fails the
configure step — that is the "nettle ≥ 3.10 blocker" in PLAN-V2
§10. Upstream's own CI (`.github/workflows/build.yaml`, Linux
job, `runs-on: ubuntu-latest`) already carries the fix, and the
fork's CI copies it verbatim:

```sh
wget https://ftpmirror.gnu.org/gnu/nettle/nettle-3.10.2.tar.gz
echo "fe9ff51cb1f2abb5e65a6b8c10a92da0ab5ab6eaf26e7fc2b675c45f1fb519b5 nettle-3.10.2.tar.gz" | sha256sum -c - || exit 1
tar -xvf nettle-3.10.2.tar.gz
cd nettle-3.10.2
./configure
make -j$(nproc)
sudo make install
```

then configure with `PKG_CONFIG_PATH=/usr/local/lib64/pkgconfig`.
Do not switch the runner to a newer Ubuntu just for nettle:
Ubuntu 24.04 LTS + the source build is reproducible and is
exactly what upstream tests. (Ubuntu 25.10 does ship nettle
3.10.x, but that is not a reason to move the CI base.)

Upstream's configure line, for the fork's first CI workflow:

```sh
../configure --target-list=aarch64-softmmu,x86_64-softmmu \
  --disable-guest-agent --enable-slirp --enable-lzfse \
  --enable-nettle --enable-gnutls --disable-werror
make -j$(nproc)
```

The remaining dependencies are the standard set from the same
job (`build-essential libtool ninja-build pkg-config
device-tree-compiler libglib2.0-dev gnutls-bin libjpeg-turbo8-dev
libpng-dev libslirp-dev libssh-dev libusb-1.0-0-dev liblzo2-dev
libncurses5-dev libpixman-1-dev libsnappy-dev vde2 zstd
libgnutls28-dev libgmp10 libgmp3-dev lzfse liblzfse-dev`) plus
meson from pip. `reims-vgpu` is **not** a submodule and not a
build dependency for the first build: `meson.build:733-737` picks
it up by pkg-config (`reims-vgpu`, static) only when present, and
the GPU work is L2 — the fork builds without it first, and the
"pvg silently disabled" case from `docs/GPU-RESEARCH.md` is the
expected state until then. The submodules that do exist are the
standard QEMU roms (`roms/seabios`, `ipxe`, `openbios`, `edk2`,
…) plus `util/mlib`; CI checks out with `submodules: true`.

## 5. Import procedure

> Import, as done 2026-12-02 (owner approved 08:03 EET): the clone+push
> route below did NOT work — the PAT is only available as a surrogate
> that the runtime replaces on api.github.com, and `git push` needs
> github.com (Bearer and Basic both 401, verified). The import instead
> used the GitHub fork API: the empty placeholder repo was renamed to
> `ios-sweet-qemu-placeholder` (the PAT has no `delete_repo` scope),
> then `POST /repos/YahiaAngelo/qemu-vphone/forks {"name":
> "ios-sweet-qemu"}` created the fork with full history (125,798
> commits), branch `vphone` at pin `74a7cda5`, default branch `vphone`.
> A fork preserves the upstream history exactly like a clone+push and
> shows the upstream link on GitHub, so it satisfies §3. Steps 4–5
> (README pin, build workflow) were then done with the contents API.
> Do not retry the clone+push route unless push auth changes.

One run, by hand (not a workflow — the repo has to exist before
any workflow can run in it):

1. Create the repo: `albrans1bas-beep/ios-sweet-qemu`, public,
   no README/license/gitignore from the web UI (the tree brings
   its own). The user's PAT (`repo` scope) can create it via
   `POST /user/repos`; the web UI is the fallback.
2. Clone upstream with history, pinned to the recorded commit:
   ```sh
   git clone --branch vphone https://github.com/YahiaAngelo/qemu-vphone.git ios-sweet-qemu
   cd ios-sweet-qemu
   git checkout 74a7cda52b41843da77fc1091c439c03dd56104d
   ```
   Do not use `--depth 1`: the history is the attribution and
   the GPLv2 source offer.
3. Re-point and push:
   ```sh
   git remote set-url origin https://github.com/albrans1bas-beep/ios-sweet-qemu.git
   git push -u origin vphone
   ```
   Set the default branch to `vphone` on the repo settings page
   (it matches upstream; renaming to `main` can wait until our
   patches outnumber the upstream tracking).
4. Record the pin in the fork's README (one line: upstream repo,
   branch, commit, date) so a later rebase can tell how stale the
   import is.
5. Add `.github/workflows/qemu-fork-build.yml` — a copy of
   upstream's Linux job from §4, plus a smoke step
   (`qemu-system-aarch64 --version` and `-M help` listing
   `vresearch101`, `-cpu help` listing `apple-gxf`). No artifact
   upload: the storage-quota lesson from `qemu-build.yml` (run
   46772303082) applies here too — log the binary size + sha256
   instead.
6. First green CI run on that workflow closes the "create" item;
   the fork is then real, not just a mirror.

## 6. Our patches (`patches/sweet/`)

Each of our QEMU-side changes lives as a numbered patch file
under `patches/sweet/` **and** as an applied commit on `vphone`,
so the patch set can be rebased onto a newer upstream commit
without losing it. Order of arrival:

1. `0001-ramfb-console.patch` — the RAM-framebuffer display
   console from `docs/DISPLAY-PATH.md` §3A. First patch: it is
   the reason the fork exists before S3.
2. `0002-tcg-defaults.patch` — TCG tuning defaults (`tb-size`
   4096 and friends) so the fork matches what `qemu-sweet.py`
   already passes on the command line.
3. `0003-panel-default.patch` — 750x1334 panel default, once
   the guest side of the panel profile lands (blocked today on
   the SweetFramebuffer default + DSC UIScreen patch, see
   `docs/DISPLAY-PATH.md`).
4. `accel/dynarmic` — not a patch; it arrives as a vendored
   submodule (`subprojects/dynarmic/`, BSD-0) plus a new
   `accel/dynarmic/` directory, and only after the fork builds
   green. That is a separate PROGRESS item. **Done 2026-12-02:**
   dynarmic is vendored at `a4660158` (master, 2026-09-26),
   commit `6dbcf77a` on `vphone`, with the stanza appended to
   the upstream `.gitmodules` (its 13 `roms/*` / `util/mlib`
   entries kept). Upstream moved since PLAN-V2 was written:
   `github.com/dynarmic/dynarmic` is gone (404) and
   `lioncash/dynarmic` is archived (last push 2024-03-05); the
   pin tracks the maintained Azahar fork
   `azahar-emu/dynarmic`, still BSD-0 (`LICENSE.txt`). Clone
   with `--recurse-submodules`. The `accel/dynarmic/` skeleton
   (guest memory + register mapping) is still open.

## 7. What the fork does not do (yet)

- It does not boot iOS by itself. The first boot attempt needs
  our payload (kernel + ADT from the `ios-sweet` CI) and a
  decision on `-M vresearch101` vs `-M virt` (§2).
- It does not replace the S1 own-QEMU-build workflow until that
  boot works; `qemu-sweet.py` keeps invoking the 11.1.3 build.
- It does not include the GPU: `apple-gfx-mmio` builds only
  with a `reims-vgpu` checkout, and the Rust toolchain for it
  is L2 work (`docs/GPU-RESEARCH.md`).
- It vendors `dynarmic` since 2026-12-02 (§6.4) but has no
  `accel/dynarmic/` skeleton yet — the JIT is checked out, not
  wired in.

## 8. Acceptance

- Repo `albrans1bas-beep/ios-sweet-qemu` exists, public, default
  branch `vphone`, upstream commit `74a7cda5…` recorded in its
  README.
- `qemu-fork-build.yml` green on first push: nettle 3.10.2
  source-build step passes, configure succeeds, the
  `aarch64-softmmu` binary builds, and the smoke step lists
  `vresearch101` and `apple-gxf`.
- `patches/sweet/` exists with the numbering scheme from §6,
  even if only the README placeholder is there on day one.

## 9. Risks

- Upstream moves: `vphone` head is 2026-11-11 today; if the
  import happens later, re-pin to the then-current head and
  record it — never import an unrecorded commit.
- The fork is ~400 MB to clone; CI should use a shallow clone
  (`fetch-depth: 1`) since it only needs HEAD, and the full
  history lives on the `vphone` branch.
- `vresearch101` expects the vphone-linux guest setup (SEP,
  firmware store); our `virt`-machine payload may not boot on
  it at all. If the first boot attempt fails on the machine
  model, the fallback is `-M virt` with only the TCG work kept
  — that decision is recorded in the boot attempt's notes, not
  guessed here.
