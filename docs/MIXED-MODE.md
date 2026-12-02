# S2: mixed-mode shared libraries

Design note for PLAN-V2 S2 and `docs/RESEARCH-PERFORMANCE.md` §7.2.
Exit: no ABI faults over a 30-minute run; measured gain ≥ 1.3× on UI
paths vs S1.

## The idea

Do not translate every instruction. When the guest calls into a
shared library, run the host's native version of that function
instead, and translate only the arguments and the result.

This is Spink & Franke, LCTES 2024
<https://doi.org/10.1145/3652032.3657565>: implemented inside open-source
QEMU, intercepting calls into shared libraries and redirecting them
to native host implementations, with an IDL generating the
marshalling stubs. Reported **2.7×–6.3× average, up to 28×** on
library-heavy code.

Why it fits us better than it fit them: iOS userland is almost
entirely dyld-shared-cache code, so a few hot leaf libraries are a
large share of the cycles. Start there, not with UIKit.

## Library picks (in order)

1. **libm** — pure functions (`sin`, `cos`, `pow`, `sqrt`), no state,
   no callbacks, no pointers except the return value. The first
   function to intercept. Risk: the host libm and iOS libm can differ
   in the last ulp. Acceptable for UI rendering; never use it for
   anything that needs bit-exact results.
2. **zlib** (`compress`, `uncompress`, `crc32`) — buffer in, buffer
   out. Marshalling is a memory copy through the guest-memory mapping.
   No callbacks, no persistent state in the simple calls.
3. **CommonCrypto** (`CC_SHA256`, `CC_MD5`, `CCCrypt` one-shot) —
   stateless one-shot calls first. Streaming contexts (`CC_SHA256_Init`
   / `Update` / `Final`) carry state across calls, so they come second
   and need a host-side context table keyed by the guest pointer.
4. **SQLite** — last and hardest. Handles, prepared statements, and
   callbacks into guest code (`sqlite3_exec` callbacks, custom
   functions). A callback means the host library calls back into
   translated guest code, which needs a guest trampoline. Do SQLite
   only after 1–3 are proven in a soak.

## How the interception works

- The guest calls a library function through its dyld stub / PLT.
  In our QEMU fork, hook that call site: instead of translating the
  guest function body, jump to a generated stub.
- The stub is generated from an IDL description of the function
  signature. It marshals each argument: scalars pass through (same
  little-endian, same widths), guest pointers are translated to host
  pointers through the guest-memory mapping, buffers are copied when
  the callee writes through them.
- The host function runs natively on the host CPU. The stub marshals
  the return value back, restores the guest register state, and
  returns to the caller as if the guest function had run.
- Structs passed by value are the sharp edge: arm64 and x86-64 pass
  them differently. The IDL must describe the layout; the generator
  emits the conversion. Functions with struct-by-value arguments are
  excluded until the generator handles them.

## What can go wrong

- **ABI faults**: a wrong size or alignment in one stub corrupts the
  guest stack. Every stub gets a unit test in the fork before it is
  enabled: call it from a tiny guest program and compare against the
  translated version.
- **Callbacks**: any library call that takes a function pointer
  (SQLite, `qsort`) cannot run natively unless the stub builds a
  trampoline back into translated code. Exclude callback-taking
  functions from the first three libraries.
- **Thread safety**: host libraries are called from translated guest
  threads. The stub must hold no QEMU-wide lock across the call, or
  one slow `compress` stalls every vCPU.
- **errno and floating point**: the stub saves and restores the guest
  `errno` and FP environment around the host call; a host `libm`
  changing the FP flags must not leak into the guest.
- **State**: any function that keeps state between calls needs a
  host-side table keyed by the guest handle, with a lifetime tied to
  the guest's close/free call. A leaked entry is a slow memory leak
  in the host process.

## Order of work

1. Fork plumbing: intercept one function (`libm sin`) end to end,
   with a unit test comparing native vs translated results.
2. IDL + stub generator: describe a function, get a stub. No
   hand-written stubs after this point.
3. libm + zlib, then CommonCrypto one-shot calls.
4. 30-minute soak on the iOS guest: Settings, Safari, scrolling.
   Zero ABI faults, zero new panics.
5. Measure `tap_latency_ms` and `app_launch_s` against the S1
   baseline in `docs/metrics-baseline.json`. Ship only if ≥ 1.3×.
6. SQLite, only after step 5 is green.

## Stop rule

If the first function (`libm sin`) cannot be intercepted cleanly
after two attempts — the call site cannot be hooked, or the stub
corrupts the guest — stop S2 and put the effort into S3 (dynarmic),
which does not depend on library interception.
