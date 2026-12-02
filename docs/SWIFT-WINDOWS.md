# Swift for Windows + SDK headers from the user's IPSW — design note (W8, PLAN-V2)

Status: design only, 2026-12-02. Nothing here changes the image or the build yet.

## Why this exists

The guest-side helpers (`sweetbridge`, `sweetgestalthelp`) are arm64e iOS
binaries. Today CI builds them on the macOS runner with the real iphoneos
SDK (`tools/mkiosroot.sh`: "CI builds the helper on the macOS runner and
rootfs.yml stages it"). The M3 product runs on the user's Windows machine,
so the question is whether the user can build those helpers on Windows,
without a Mac and without Xcode.

## What Swift for Windows actually is

- The official swift.org toolchain, installed on Windows via WinGet
  (`winget install --id Swift.Toolchain`), after the Visual Studio 2022
  C++ components + Windows SDK. It ships: `swiftc`, clang/LLVM, the Swift
  Package Manager, a debugger, SourceKit-LSP, and a VS Code extension.
- It targets **Windows**. It does **not** ship Apple's iOS, iPadOS, macOS,
  watchOS, tvOS or visionOS SDKs, the iOS Simulator, or Xcode. A Windows
  `swiftc` can compile Swift; it cannot supply UIKit, Foundation-for-iOS,
  or any Apple framework. (swift.org platform support matrix and Windows
  install docs.)
- Consequence: "Swift for Windows" is a host toolchain, not an iOS SDK.
  The iOS half has to come from somewhere else — the user's own IPSW.

## Where the iOS SDK comes from: the user's IPSW

Legal line (`docs/LICENSING.md`): Apple bits are never redistributed;
images are built from the user's own IPSW. The same rule applies here:
the SDK inputs are reconstructed on the user's machine from their IPSW
and never leave it.

Extraction tool: blacktop's `ipsw` CLI (Go, prebuilt binaries including
Windows). From the iOS 16 IPSW for the target device:

- `ipsw extract --dyld --dyld-arch arm64e <ipsw>` — the dyld shared
  cache, which holds every system dylib.
- `ipsw dyld extract <DSC> <Dylib>` — one dylib out of the cache, for
  inspection and as linking input.
- `ipsw class-dump <DSC> <Framework> --headers -o ./headers/` — ObjC
  headers for public *and* private frameworks, generated from runtime
  metadata (`ipsw swift-dump` does the same for Swift metadata).
- `ipsw mount fs <ipsw>` — the filesystem DMG, for anything that lives
  on disk rather than in the cache.

What the IPSW does **not** contain: C header files. The IPSW ships
binaries, not an SDK. So there are two different kinds of "SDK headers"
and they come from different places:

1. **Declarations the helpers compile against** — generated, not shipped:
   class-dump output for the ObjC frameworks, plus hand-written minimal C
   headers for the C APIs the helpers actually call (libSystem, `xpc`,
   `dispatch`, CoreFoundation, IOKit, Mach). The helpers only touch a
   small API surface, so a curated header set is feasible; a full SDK
   reconstruction is not the goal.
2. **Link inputs** — `.tbd` text-based stubs, generated from the extracted
   dylibs (symbol lists), so the linker can resolve `xpc_*`,
   `dispatch_*`, `CF*` without the real binaries. The guest's dyld
   resolves them at runtime against the real shared cache.

## What can actually be built on Windows (decision)

- **Rung 1 — C only.** The guest helpers (`sweetbridge`,
  `sweetgestalthelp`) are C, like `tools/mgprobe.c`. Build them with the
  clang that ships inside the Swift-for-Windows toolchain (or a
  standalone LLVM):
  `clang -target arm64-apple-ios16.0 -isysroot <reconstructed SDK> -arch arm64e`,
  linking against the generated `.tbd` stubs. No Apple SDK is needed
  beyond the reconstructed headers + stubs, and no Swift runtime is
  involved.
- **Swift guest code is deferred, not just unstarted.** Swift for Windows
  ships the Swift compiler and the *Windows* Swift runtime, not the iOS
  Swift runtime or the iOS Swift modules (Foundation/Dispatch overlays
  for iOS). Cross-compiling Swift to `arm64-apple-ios` from Windows
  would need those modules plus an iOS SDK layout `swiftc` understands
  (`-sdk` + `-target`); that path is unverified, and nobody in the
  project needs it yet — both helpers are C by design, and the host-side
  runner is Python, not Swift.
- **Host side:** Swift for Windows is available for any future
  Windows-native runner UI, but that is a separate decision; nothing
  here commits to it.

## Build recipe (Windows, rung 1)

1. Install: Visual Studio 2022 Community with the C++ ARM64 tools +
   Windows 11 SDK, then `winget install --id Swift.Toolchain -e`;
   verify `swift --version` and `clang --version` (clang ships with
   the toolchain).
2. Get the SDK inputs: `ipsw extract --dyld --dyld-arch arm64e` on the
   user's iOS 16 IPSW; `ipsw class-dump` the frameworks the helper uses;
   generate `.tbd` stubs from the extracted dylibs; lay out
   `<sdk>/usr/include` (curated headers) +
   `<sdk>/usr/lib/*.tbd` +
   `<sdk>/System/Library/Frameworks/*.framework/*.tbd`.
3. Compile: `clang -target arm64-apple-ios16.0 -isysroot <sdk> -arch arm64e -O2 -o sweetbridge sweetbridge.c -lxpc …`
   (link against the stubs).
4. Sign: by the owner, on the owner's machine. The signing key is held
   solely by Mohamed Ahmed, generated on his own machine, never by an
   agent or CI, and only the public fingerprint is published in the repo
   (`docs/LICENSING.md`, "Decisions"). So the helper is signed by Mohamed
   when it is built for real use. Whether the guest also accepts an
   ad-hoc signature for local testing is the same open question as the
   gestalt stand-in (`docs/GESTALT-STANDIN.md`) — answerable only by
   trying it in a booted guest. Do not solve signing twice, and never ask
   for the private key: it must never be sent to Muse or anyone else.
5. Install: `tools/sweet-root-tweaks.py` stages the binary at
   `/usr/local/bin` + a launchd job (same repurposed-job pattern as
   mgprobe); verify from the ring dump that it starts and answers
   `ping`.

## What stays on macOS CI

Until rung 1 is proven in a booted guest, CI keeps building guest
helpers on the macOS runner with the real iphoneos SDK. The Windows
path is an alternative build route, not a replacement, and the image
build does not depend on it. The Windows route only becomes the default
when a helper built this way boots, registers its service, and answers
in the guest — the same bar as the gestalt stand-in.

## Open questions

1. Does the permissive image accept an ad-hoc-signed helper for local
   testing, or does it need Mohamed's key (held solely by him, signed on
   his machine — see step 4 above)? Shared with the gestalt stand-in;
   try in a booted guest.
2. Do `.tbd` stubs generated from DSC-extracted dylibs link cleanly for
   the `xpc` / `dispatch` / `CF` symbols the helpers use, or does the
   linker need the real binaries?
3. Does class-dump output for the private frameworks the helpers touch
   compile as-is, or need hand cleanup (it usually needs some)?
4. Is the clang inside the Swift toolchain new enough for arm64e +
   `-target arm64-apple-ios16.0`, or is a standalone LLVM needed?
   (Check `clang --version` on the user's machine; arm64e codegen is
   the bar.)

## Non-goals

- No full iOS SDK reconstruction, no UIKit app building on Windows, no
  Swift guest code, no redistribution of Apple bits.
