# S2: PLT-style interception — design note

Status: design only, 2026-12-02. Nothing here changes the guest or the
fork yet: the `ios-sweet-qemu` repo does not exist yet (see
`docs/QEMU-FORK.md`), so this note is written to be picked up the day it
lands. It answers the one question `docs/MIXED-MODE.md` left open: *how*
does the fork actually hook a call into a shared library, in a dyld
shared cache on arm64e, and divert it to a `tools/sweet-idl.py` stub?

Exit (from MIXED-MODE.md): intercept one function (`libm sin`) end to
end, with a unit test comparing native vs translated results; no ABI
faults over a 30-minute run; measured gain ≥ 1.3× on UI paths vs S1.
Stop rule: if `sin` cannot be intercepted cleanly after two attempts,
stop S2 and put the effort into S3 (dynarmic).

## The guest call path (what we are hooking)

On iOS 16.7.16 (20H392), arm64e, almost every library call goes through
the dyld shared cache (DSC):

1. The caller does `bl <stub>` to a dyld stub in the caller's image
   (or in the DSC itself).
2. The stub loads the real target from a symbol-pointer slot —
   `__la_symbol_ptr` (lazy) or `__nl_symbol_ptr` (non-lazy) — and
   branches to it. On arm64e that branch is authenticated (`braa` /
   `blraa`): the pointer in the slot is PAC-signed.
3. On the first call through a lazy stub, the slot still points at the
   dyld stub binder (`dyld_stub_binder`); the binder resolves the
   symbol, writes the real (signed) target into the slot, and jumps to
   it. Later calls go straight to the target.

So a "PLT-style interception" here is **not** patching a GOT entry the
way ELF does it. There are two honest hook points, and they behave
differently around lazy binding and PAC:

## Hook point A (chosen): translation-time, keyed on the stub address

When TCG translates a block containing `bl <stub-address>`, and that
stub address is in the interception table, emit a call to the generated
host stub instead of translating the stub body. The generated stub
(from `tools/sweet-idl.py`) runs the host function, marshals the
result back into the guest registers, and returns to the caller
(`x30`) as if the guest function had run.

Why this point, and not the slot:

- **PAC never matters.** We divert before the stub body executes, so
  we never load or authenticate the signed pointer. We do not need to
  know the pointer value, re-sign anything, or touch the slot.
- **Lazy binding never matters.** The stub address is fixed at image
  load; whether the slot holds the binder or the resolved target, the
  caller still calls the same stub address, so the same translation
  diverts. No TB invalidation on resolve.
- **The mapping is static.** Stub address → symbol comes from dyld
  metadata, not from runtime state: the `__stubs` section, the
  `__la_symbol_ptr` / `__nl_symbol_ptr` layout, and the DSC symbol
  tables (`dyld_info` / `dyld_stub_binder` entries). It can be built
  once per image at fork start-up, from the same DSC the guest runs.

What the fork needs for A:

1. A **stub table** built at start-up: guest stub address →
   generated-stub function pointer, for every function in the IDL
   files the build enabled (first: `libm sin` only). The table is
   populated from the DSC's symbol tables; a stub whose symbol is not
   in the table is translated normally — the fallback is "do nothing",
   never "guess".
2. A **TCG hook** in the arm64 translator (upstream QEMU 10.2.2 tree
   the fork imports, `target/arm/translate-a64.c`, the `BL`/`BLR`
   translation path): before emitting the branch, look the target
   address up in the stub table; on a hit, emit a call to the
   generated stub with the guest CPU state instead.
3. The generated stub's **register contract**, matching the guest
   calling convention exactly: arguments in `x0`–`x7` / `v0`–`v7`,
   result back in `x0` / `v0`, `sp` untouched, return address `x30`
   untouched, `errno` and the FP environment saved and restored
   around the host call (already the contract `sweet-idl.py`
   generates to — see `tools/sweet-idl.py`).
4. A **per-function enable flag** (QEMU `-sweet-mixed-mode` option or
   environment variable listing enabled functions, default: only
   `sin`). CI can bisect a bad stub by disabling one function at a
   time instead of rebuilding.

## Hook point B (rejected for now): patch the symbol-pointer slot

Write the address of a small guest trampoline into the
`__la_symbol_ptr` / `__nl_symbol_ptr` slot, so the stub branches to
our code. Rejected as the first approach, for three reasons:

- The slot holds a **PAC-signed** pointer and the stub branches with
  `braa`. A raw trampoline address fails authentication. Re-signing
  needs the IA key, which lives in the guest kernel / Secure Enclave
  path we do not control — or patching the stub's `braa` into a plain
  `br`, which means writing guest code pages and invalidating every
  TB that translated the stub.
- **Lazy binding fights back.** The binder overwrites the slot on
  first resolution, so a patched slot is either clobbered (lazy) or
  has to be re-patched after every bind — a race with the guest thread
  doing the binding.
- It mutates guest memory the guest itself owns, so a wrong write
  corrupts the DSC for every process, not just the intercepted call.

Keep B as a fallback only if A proves unworkable: it is the only
route if the translator cannot see the stub address (for example a
call through a function pointer that was copied out of a stub, rather
than a direct `bl` to the stub).

## What A does not cover (known gaps)

- **Indirect calls.** A call through a function pointer (`blr x8`)
  whose value came from a stub address is not a direct `bl` to a
  stub, so the translator hook does not fire. First scope excludes
  these: the picked libraries (`libm`, `zlib`, CommonCrypto one-shot)
  are called directly in the hot paths, and the IDL generator already
  refuses callback-taking functions. Measure later whether indirect
  calls matter; if they do, the fix is a runtime guard in the TB
  that checks the branch target against the stub table, which costs a
  load + compare per indirect branch.
- **Struct-by-value arguments.** Same exclusion as `MIXED-MODE.md`:
  arm64 and x86-64 pass them differently, and the generator does not
  handle them yet. Functions with struct-by-value args stay
  unintercepted until the generator does.
- **Dyld re-export / interposition.** If dyld interposes a symbol
  (fishhook-style, or the DSC's own re-exports), the stub address can
  change at load time. The stub table is built from the loaded DSC,
  not from a fixed address list baked into the fork, so a re-export
  that changes the stub address is picked up — as long as the table
  is rebuilt if the guest re-loads the cache (it does not, in
  practice, after boot).
- **Threading.** The generated stub must hold no QEMU-wide lock
  across the host call (same rule as MIXED-MODE.md): one slow
  `compress` must not stall the other vCPU. The TCG hook runs on the
  translating vCPU's thread; the host call runs there too.

## Order of work (fork plumbing, step 1 of MIXED-MODE.md)

1. **Stub table + one function.** In the fork, build the table from
   the DSC at start-up and wire the translator hook for `libm sin`
   only, behind the enable flag. No other function, no other library.
2. **Unit test in the fork.** A tiny guest program calls `sin()` in a
   loop; run it once with interception on and once with it off
   (flag). Compare results bit-for-bit, allowing the last-ulp
   difference MIXED-MODE.md already accepts for host vs iOS libm.
   The test also calls `sin()` before and after the lazy binder
   resolves the stub (fresh process vs warm), proving binding does
   not change the interception.
3. **Fault test.** Call `sin()` with NaN, ±Inf, and a denormal; the
   guest must not fault and `errno` must be the guest's afterwards,
   not the host's.
4. **Then** add the rest of libm from `tools/sweet-idl-sample.idl`,
   then zlib, then CommonCrypto one-shot — in that order, one
   library per step, each gated on the soak in step 5 of
   MIXED-MODE.md.

## Validation on the iOS guest (before claiming S2)

- 30-minute soak (Settings, Safari, scrolling) with interception
  on: zero ABI faults, zero new panics, zero `hfs_swap_BTNode`
  lines — judged by `tools/sweet-soak-report.py` against R8.
- `tap_latency_ms` and `app_launch_s` vs the S1 baseline in
  `docs/metrics-baseline.json` (2280 s boot, 9700 ms tap, 18.9 s app
  launch); ship only if ≥ 1.3×.
- If any step faults: disable that one function with the flag, keep
  the rest, and record the fault in the soak report — a single bad
  stub must never take down the whole track.

## Open questions (for the fork, not for this note)

1. Exact translator hook location in the imported QEMU 10.2.2 tree
   (`target/arm/translate-a64.c` vs the shared `translate.c` branch
   helper) — confirm on import; the note names the candidate, the
   fork pins the real one.
2. Whether `qemu-vphone`'s TCG changes (16 KiB pages, RAS, indirect
   branch cache) interact with the hook — the indirect-branch cache
   is the reason indirect calls are out of scope for step 1.
3. Where the stub table lives (per-vCPU vs shared, rebuilt on
   `loadvm`) — decide when the fork's memory model is read; a stale
   table after a snapshot load would divert to a freed stub.
