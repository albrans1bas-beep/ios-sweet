# S3: `accel/dynarmic` skeleton — guest memory + register mapping

Design note for PLAN-V2 S3. Exit: an `accel/dynarmic` skeleton exists
in `ios-sweet-qemu` — `-accel dynarmic` is accepted, one vCPU runs a
dynarmic `Jit::Run` loop with guest memory and registers mapped, and
anything it cannot do yet falls back to TCG instead of crashing. The
proving ground is an arm64 Linux guest (PLAN-V2 §S3); iOS comes only
after Linux boots under it.

## Current state (2026-12-02)

- `ios-sweet-qemu` exists: `qemu-vphone` forked at pin `74a7cda5`
  (qemu-vphone 0.1.0 on QEMU 10.2.2, branch `vphone`), first CI build
  green (run `46824256103`).
- dynarmic is vendored: `azahar-emu/dynarmic` master `a4660158`
  (2026-09-26) as a gitlink at `subprojects/dynarmic`, fork commit
  `6dbcf77a`; still BSD-0 (`LICENSE.txt`). Upstream moved since
  PLAN-V2 was written (`dynarmic/dynarmic` is gone, `lioncash/dynarmic`
  archived) — the pin tracks the maintained Azahar fork.
- Nothing in the fork uses dynarmic yet. There is no `accel/dynarmic`
  directory, no `-accel dynarmic`, no glue at all. TCG is the only
  accelerator on x86-64.
- PLAN-V2 §S3 target: boot ≤ 3 min, scroll ≥ 30 fps, dynarmic default
  on x86 with a TCG fallback. This note covers only the skeleton —
  guest memory + register mapping — not the speed work.

## The two sides, as they actually are

### dynarmic A64 (pinned `a4660158`)

The whole public surface is `src/dynarmic/interface/A64/` — two
headers, `a64.h` (`Jit`) and `config.h` (`UserConfig`,
`UserCallbacks`), plus `halt_reason.h`. There is no MMU, no
interrupt controller, no system-register model and no device model:
dynarmic is a pure A64 JIT that calls back into the host for
everything outside the instruction stream.

`Jit` (from `a64.h`, verified at the pin):

```text
Jit(UserConfig) / Run() / Step() / Reset()
ClearCache() / InvalidateCacheRange(start, length)
HaltExecution(hr) / ClearHalt(hr) / IsExecuting()
GetSP/SetSP, GetPC/SetPC
GetRegister(i)/SetRegister(i), GetRegisters()/SetRegisters()   (31 GPRs)
GetVector(i)/SetVector(i), GetVectors()/SetVectors()           (32 x 128-bit)
GetFpcr/SetFpcr, GetFpsr/SetFpsr, GetPstate/SetPstate
ClearExclusiveState(), DumpDisassembly(), Disassemble()
```

`UserCallbacks` (from `config.h`, verified at the pin) — the host
must implement all of these; the ones with a default are noted:

```text
MemoryReadCode(vaddr)            // default: MemoryRead32; 4-byte aligned, LE
MemoryRead8/16/32/64/128(vaddr)  // may be unaligned
MemoryWrite8/16/32/64/128(vaddr, value)
MemoryWriteExclusive8/16/32/64/128(...)   // default: false (always fails)
IsReadOnlyMemory(vaddr)          // default: false; true lets the JIT
                                 // assume the value never changes
InterpreterFallback(pc, n)      // execute exactly n instructions from pc
CallSVC(swi)                     // SVC executed
ExceptionRaised(pc, exception)   // UnallocatedEncoding, ReservedValue,
                                 // UnpredictableInstruction, WaitForInterrupt,
                                 // WaitForEvent, SendEvent, SendEventLocal,
                                 // Yield, Breakpoint, NoExecuteFault
DataCacheOperationRaised(op, value)        // DC CISW/CIVAC/CSW/CVAC/CVAU/
                                           // CVAP/ISW/IVAC/ZVA; default no-op
InstructionCacheOperationRaised(op, value) // IC IVAU/IALLU/IALLUIS; no-op
InstructionSynchronizationBarrierRaised()  // default no-op
AddTicks(ticks) / GetTicksRemaining() / GetCNTPCT()
```

`UserConfig`: `callbacks`, `processor_id`, `global_monitor`
(`ExclusiveMonitor*`, shared across vCPUs), `optimizations`
(default `all_safe_optimizations`).

`HaltReason` (from `halt_reason.h`): `Step`, `CacheInvalidation`,
`MemoryAbort`, `UserDefined1`–`UserDefined8` (bit flags).

### QEMU side (fork pin `74a7cda5`)

- A new accelerator is a directory under `accel/` plus one `subdir()`
  line in `accel/meson.build` (today: `subdir('tcg')`, then `hvf` /
  `kvm` / `xen` / `stubs` under `have_system`). `accel/tcg` is the
  model to copy: `tcg-accel-ops.c` + `cpu-exec.c` + `cputlb.c`.
- The plug point is `AccelClass` (`include/accel/accel-ops.h`):
  `init_machine`, `cpu_common_realize` / `cpu_common_unrealize`,
  `ops` (`AccelOpsClass`), `get_stats`, `has_memory`. The vCPU loop
  is driven through the ops class, not by calling the JIT directly
  from machine code.
- Guest CPU state is `CPUARMState` (`target/arm/cpu.h`):
  `xregs[32]`, `pc`, `pstate` (`uint32_t`), `sp_el[4]` (banked SPs),
  `vfp.zregs[32]` (each `.d[2]`), `vfp.fpcr` / `vfp.fpsr`
  (`uint64_t`). Two traps: NZCV live in split-out `CF/VF/NF/ZF`,
  DAIF in `env->daif`, BTYPE in `env->btype` — so PSTATE must go
  through the `pstate_read()` / `pstate_write()` helpers, never a
  raw `env->pstate` copy; and `xregs[31]` is the SP alias in A64,
  not a 32nd general register.

## Register mapping

Sync on every entry to and exit from `Jit::Run` (halt, exception,
interrupt check, single-step). The JIT owns the registers while it
runs; QEMU owns them while it does anything else (devices, gdbstub,
snapshot save/load, `info registers`).

| dynarmic | QEMU `CPUARMState` | Notes |
| --- | --- | --- |
| `GetRegister(0..30)` | `env->xregs[0..30]` | X31 is SP, never a GPR |
| `GetSP()` | `env->sp_el[current EL]` | `xregs[31]` is the A64 SP alias; confirm which one the skeleton copies at implementation time — copy one, not both |
| `GetPC()` | `env->pc` | |
| `GetPstate()` | `pstate_read(env)` | Reassembles NZCV + DAIF + BTYPE; never copy `env->pstate` raw |
| `GetVector(0..31)` | `env->vfp.zregs[i].d[0..1]` | 128-bit LE: `d[0]` low, `d[1]` high; `aa64_vfp_qreg()` is the existing accessor |
| `GetFpcr()` / `GetFpsr()` | `env->vfp.fpcr` / `env->vfp.fpsr` | Truncated to 32 bits on the dynarmic side; QEMU keeps them in 64-bit fields |
| `global_monitor` | one `ExclusiveMonitor` per machine | Shared across vCPUs so `LDXR`/`STXR` pairs stay atomic; `ClearExclusiveState()` on exception entry and context switch |

System registers have no dynarmic side at all — there is no
`GetSystemRegister`. Every `MRS`/`MSR` to a system register the JIT
does not model must leave the JIT. That is the skeleton's main open
question (see below), not a mapping row.

## Guest memory mapping

dynarmic's `VAddr` is a `uint64_t` guest virtual address and it has
no page tables. The skeleton must therefore translate in the
callbacks — dynarmic never sees a guest physical address:

- `MemoryRead*/MemoryWrite*` take the guest VA, walk the guest page
  tables with QEMU's existing walk (`get_phys_addr` /
  `arm_cpu_get_phys_page_attrs` path in `target/arm/`), then do the
  access on the resulting physical address through the CPU address
  space (`address_space_ld*` / `address_space_st*`). A translation
  fault is a `MemoryAbort` halt: stop the JIT, let QEMU raise the
  fault the normal way (`arm_cpu_do_interrupt`), sync registers back,
  resume.
- `MemoryReadCode` defaults to `MemoryRead32`; keep the default —
  instruction fetch goes through the same translation, so execute
  permissions are enforced by the walk, not by a second check.
- `IsReadOnlyMemory`: return false everywhere at first (the safe
  conservative answer). Once code pages are known, return true for
  pages mapped read-only/executable so the JIT can constant-fold —
  but only after the invalidation path below is proven, or stale
  code will run.
- Code invalidation: `InstructionCacheOperationRaised(IC IVAU)` and
  `InstructionSynchronizationBarrierRaised()` call
  `Jit::InvalidateCacheRange` for the touched range; a guest page-table
  write or TLB flush must do the same for the affected VAs, or the JIT
  will keep running translated code for memory the guest rewrote.
  This is the same class of bug as a stale TCG TB — the skeleton
  fails closed (invalidate wide) until the precise ranges are proven.
- `DC ZVA` zeroes the range in guest memory through the callbacks;
  the other DC ops are no-ops for the JIT (there is no host cache to
  clean — the JIT reads through the callbacks every time).
- Devices and MMIO go through the same callbacks: a VA that maps to
  MMIO lands in QEMU's memory-region dispatch exactly as a TCG load
  would. No separate device path.

Cost note: every guest memory access becomes a callback + a page-table
walk unless a fast path is added. The skeleton does not add one — a
direct-mapped TLB cache in the callbacks is S4 tuning work, recorded
here so nobody "optimises" it into the skeleton. The Linux-boot
proving ground will measure the cost first.

## Exceptions, SVC, and the way out of the JIT

- `CallSVC(swi)` → halt the JIT, sync registers, take the SVC
  exception through QEMU's normal path (`arm_cpu_do_interrupt`,
  syndrome from the instruction). The JIT does not know ELs.
- `ExceptionRaised`: `UnallocatedEncoding` / `ReservedValue` /
  `NoExecuteFault` → the matching QEMU undefined / prefetch-abort
  path. `WaitForInterrupt` / `WaitForEvent` → halt and let QEMU's
  idle/wait handling decide (do not spin inside the JIT).
  `Breakpoint` → QEMU's breakpoint path (gdbstub + `BRK`).
  `UnpredictableInstruction` → `InterpreterFallback` if it exists,
  else the QEMU unpredictable-behaviour path.
- `HVC` / `SMC`: dynarmic has no callback for either. They surface
  as `ExceptionRaised` (verify which one at implementation time
  against the pinned source — do not assume). The skeleton routes
  them to QEMU's HVC/SMC handling; iOS uses HVC for PSCI-style
  calls on `virt`, so this path must work before the iOS attempt.
- Interrupts: the JIT does not take interrupts. The vCPU loop runs
  `Jit::Run` in slices bounded by `GetTicksRemaining()` and checks
  QEMU's pending-interrupt flags on every halt; a pending interrupt
  syncs registers out and takes the IRQ/FIQ through QEMU. `AddTicks`
  accounts the slice; `GetCNTPCT` reads QEMU's virtual counter
  (`CNTVCT_EL0` path) so guest time and host time stay in step.
- `MemoryWriteExclusive*` defaults to `false` (always fails). That
  is correct-but-slow for the skeleton: exclusive stores spin and
  retry. Wire the real `global_monitor` implementation before the
  Linux boot, or lock-heavy guests will look hung.

## `InterpreterFallback` — the known hard part

`InterpreterFallback(pc, n)` must execute exactly `n` instructions
starting at `pc`. QEMU has no "run one instruction under TCG"
entry point to call into — TCG runs whole translation blocks. The
skeleton takes the honest order:

1. First: no fallback implementation at all. Instructions dynarmic
   cannot translate (system-register accesses, the oddball encodings)
   halt the JIT with `UserDefined1` and the skeleton logs the PC.
   The Linux boot tells us exactly which instructions those are —
   the log is the work list.
2. Then: a whitelist. The handful of system registers Linux and
   iOS actually touch (`CNTVCT_EL0`, `TPIDR_EL0`, `DAIF` via
   `MSR`, the cache-maintenance encodings) get a small callback
   table in the glue that reads/writes the QEMU `CPUARMState`
   fields directly, without leaving the JIT.
3. Only if (2) proves too narrow: a real fallback that copies
   register state into a TCG vCPU, single-steps one TB, and copies
   it back. That is a project of its own and is not part of the
   skeleton.

If (1) shows the untranslatable set is large (more than the whitelist
can cover), the skeleton stops and the note gets a second revision
before any more code is written — do not grow the fallback silently.

## Build wiring

- New directory `accel/dynarmic/` in `ios-sweet-qemu` with a
  `meson.build`, added as `subdir('dynarmic')` in `accel/meson.build`
  next to `subdir('tcg')`. Guarded so a host without C++ or without
  the submodule still builds TCG-only.
- dynarmic is C++; QEMU is C. The glue is a C++ translation unit
  that exposes a C `AccelClass` (`-accel dynarmic`, registered the
  same way TCG registers `-accel tcg`). The dynarmic static library
  comes from `subprojects/dynarmic` (already vendored) via Meson —
  no system install, no second copy.
- Host scope for the skeleton: x86-64 only. dynarmic has an AArch64
  host backend too, but the Windows/x86-64 target is the point of
  S3; the AArch64 backend is a later line, not a skeleton blocker.
- CI: extend `.github/workflows/qemu-fork-build.yml` with a
  `-accel dynarmic` configure + build job once the skeleton compiles
  (a follow-up commit, not this note). The job must stay green —
  the fork build is the gate for every later S3 step.

## Verify

1. Host unit test of the mapping table: a fake `CPUARMState` with
   known `xregs` / `pc` / `pstate` (including set NZCV + DAIF bits)
   / `vfp.zregs` round-trips through the glue's sync functions and
   comes back identical — catches the cached-PSTATE-bits trap and
   the `xregs[31]`/SP confusion before any guest runs.
2. `-M virt -cpu max -accel dynarmic` accepts the flag and reaches
   the JIT loop (a tiny bare-metal guest that loops is enough for
   this step — no kernel needed).
3. arm64 Linux guest boots under `-accel dynarmic` (PLAN-V2 §S3
   proving ground). First boot is allowed to be slow; the metric
   is "boots at all, same kernel log as TCG".
4. Same Linux guest, same kernel, TCG vs dynarmic: no fault, no
   divergence in the boot log. That is the skeleton's exit gate —
   the speed numbers come later (S3 measured items).

## Stop rule

If the Linux boot stalls on the untranslatable set for more than the
whitelist can cover, or the callback-per-access cost makes the boot
more than ~10× slower than TCG before any tuning, stop: keep TCG
the default, record the blocker with the PC log from step 1 above,
and do not start the iOS attempt. S3 stays open, TCG stays the
product.

## Open decisions (not decided by this note)

- Which EL the JIT runs at, and where EL changes (exception entry /
  return) sync registers — the skeleton runs the guest at EL1 like
  TCG does, but the exact sync points are implementation detail.
- Whether the page-table walk in the callbacks reuses QEMU's
  `get_phys_addr` directly or goes through a small translation cache
  — correctness first, cache later.
- The `HVC`/`SMC` exception mapping (verify against the pinned
  dynarmic source at implementation time).
- `TPIDR_EL0` and friends: callback table (option 2 above) vs
  leaving them to the fallback — decided by the Linux-boot PC log.

## Sources verified 2026-12-02

- dynarmic `a4660158` (`azahar-emu/dynarmic`): `src/dynarmic/interface/A64/a64.h`
  (`Jit` API), `src/dynarmic/interface/A64/config.h` (`UserCallbacks`,
  `UserConfig`), `src/dynarmic/interface/halt_reason.h`
  (`HaltReason` flags) — read from the pinned commit.
- Fork pin `74a7cda5` (local bare clone `qemu-vphone.git`):
  `accel/meson.build` (subdir pattern), `include/accel/accel-ops.h`
  (`AccelClass`), `target/arm/cpu.h` (`xregs[32]`, `pc`, `pstate`
  with cached NZCV/DAIF/BTYPE, `sp_el[4]`, `vfp.zregs` /
  `vfp.fpcr` / `vfp.fpsr`, `pstate_read` / `pstate_write`).
- PLAN-V2 §S3 + §2 (dynarmic BSD-0, Linux guest as proving ground,
  3-min boot target); `docs/QEMU-FORK.md` for the pin and the
  submodule move.
