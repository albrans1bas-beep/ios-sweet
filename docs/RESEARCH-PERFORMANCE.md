# Research: how to get MacBook-class speed for an arm64 iOS guest on an x86 host

Scope: our exact problem is **full-system, cross-ISA emulation of arm64 on
x86-64** (QEMU TCG). On a MacBook the same guest runs under HVF at near-native
speed because the ISAs match. Everything below is the published research on
closing that gap *without* ARM hardware.

Numbers are the papers' own, on their benchmarks (mostly SPEC CPU2006/2017) —
they are the ceiling for compute, and our UI is partly composite-bound, so
expect less in practice.

---

## 1. The single most relevant paper: CAPTIVE (2016)

*T. Spink, B. Franke — "Hardware-Accelerated Cross-Architecture Full-System
Virtualization", ACM TACO.* <https://doi.org/10.1145/2996798>

ARM-based **full-system** guest on an **x86 host with Intel VT**:

- guest MMU events mapped onto the host's memory-virtualisation extensions,
  so page-table walks stop being software work;
- a block-based DBT engine running inside the VM;
- guest MMIO mapped to fast device calls; cheaper asynchronous guest
  interrupts.

Result: **2.5× average, up to 5.88× over QEMU**, 915 MIPS average (1280 peak)
of guest instruction throughput. This is the paper that says "our problem is
solvable with 2–6× by making the MMU/I/O paths hardware-assisted rather than
rewriting the translator".

## 2. Second tier: better TCG, no new JIT

| Technique | Paper | Reported |
| --- | --- | --- |
| Multithreaded DBT + LLVM optimiser on separate cores, **indirect branch translation cache**, lightweight atomic emulation | HQEMU, IEEE TPDS 2013 <https://doi.org/10.1109/tpds.2013.56> | **2.5×** over QEMU, ARM→x86-64, SPECint; 25× on parallel workloads |
| **Peephole + instruction fusion** inside QEMU | Electronics 13(9):1608, 2024 <https://www.mdpi.com/2079-9292/13/9/1608> | up to **1.52×**, code size −14 % |
| **saSLP**: pack guest NEON into host AVX2/AVX-512 words/registers | ACM TACO 2019 <https://doi.org/10.1145/3301488> | **1.6× (AVX2) / 2.3× (AVX-512)** on vector code |
| Multi-threaded DBT hypervisor with online+offline optimisation | Spink et al., ACM TOCS 2018 <https://doi.org/10.1145/3386161> | **2.21×** integer / **6.49×** floating point over QEMU |

These stack roughly multiplicatively where they do not overlap (branch cache,
peephole, vector fusion are different hot paths).

## 3. Third tier: replace TCG (the MacBook-class ceiling)

- **Direct translation without an IR** (Parker, 2025)
  <https://arxiv.org/html/2501.03427> — prototype reported **up to 35× over
  QEMU TCG**, arguing the IR round trip is the bottleneck.
- **FEX-Emu / Box64 / Rosetta 2** (x86→ARM, the mirror problem) show what a
  mature JIT reaches: FEX's own milestone target is **latency ~4× native,
  throughput ~0.75× native** (<https://github.com/FEX-Emu/FEX/milestone/2>).
  That *is* the MacBook-class result, achieved by a dedicated recompiler.
- **coMulator** (MICRO'26) <https://xianweiz.github.io/doc/papers/26micro_comulator.pdf>
  — hybrid compile+emulate, **7.9× average, >75 % of native restored**, by
  offloading guest functions that can be cross-compiled. Applicable to *the
  user's own app*, not to Apple's closed binaries.
- **Arancini** (ASPLOS'26) <https://dl.acm.org/doi/10.1145/3779212.3790127>
  — hybrid translator, up to 5× over QEMU, formalised memory models.

**Important asymmetry in our favour:** the hard case in the literature is
strong-on-weak (x86 guest on ARM host), which needs fences injected
everywhere. We have the easy direction — **weak ARM guest on strongly ordered
x86 host** — so a custom arm64→x86-64 JIT has a lower correctness tax than
FEX does.

**What does not exist:** an open, maintained arm64→x86-64 JIT we could drop
in. Houdini (Android, closed, Intel) and ExaGear (ARM32, closed) prove the
technique ships commercially but are unusable here. So tier 3 means writing
one.

---

## 4. What this means for Sweet Runner

| Route | Mechanism | Expected on i5-10300H | Effort | Risk |
| --- | --- | --- | --- | --- |
| **R0** (current) | stock QEMU TCG | boot 38 min, UI unusable | — | — |
| **R1** | our build (`-march=native`, LTO, PGO) + TCG knobs (`tb-size=4096`, mtTCG, affinity) | **−25…40 %** | 1–2 weeks | low |
| **R2** | R1 + stall removal + panel/frame work + snapshot resume | boot **8–10 min**, resume s, UI 12–18 fps | 4 weeks | low |
| **R3** | R2 + tier-2 research: indirect-branch cache, peephole/fusion, NEON→AVX2 SLP, HQEMU-style parallel optimiser | **boot 4–6 min**, UI 20–30 fps, app launch 5–10 s | 2–4 months | medium |
| **R4** | tier 3: dedicated arm64→x86-64 JIT (FEX architecture, direct translation, no IR) | **0.5–0.75× native**: the MacBook result | 1–2 person-years | high |
| **H** | ARM hardware: M-series Mac / Snapdragon X / ARM64 KVM VM, streamed to Windows | **near-native today** | days | none |

## 5. Recommendation

1. **Ship R1+R2 now** — guaranteed, cheap, and it is what makes v1.0 usable.
2. **Fund R3 as the x86 performance track** — it is the best value per month
   and every item is a self-contained patch with a measurable benchmark
   (boot time, tap latency, scroll fps).
3. **Do not start R4** unless R3 is exhausted and someone owns it full time.
4. **If "fast today" matters more than "on Windows":** run on ARM and stream
   to Windows. Mac mini M4 ≈ $599 new (M1 mini ≈ $350–450 used), Snapdragon X
   mini-PC ≈ $700–900, or rent an ARM64 VM (Azure Cobalt 100 = the 4-core
   3.4 GHz part used in the Prism benchmarks) and point our viewer at it over
   SSH port-forward. Same guest, same payload, hardware acceleration.

## 6. Benchmarks to keep honest

Everything above must be validated on our workload, not SPEC:

- `boot_to_lock`, `boot_to_home` (guest wall time)
- `tap_latency_ms` (input → display change)
- `app_launch_s` (`exec <App>` → first frame)
- `scroll_fps` (scripted fling in Settings)
- `resume_s` (loadvm → first presented frame)
- host CPU-seconds per boot (a translation-efficiency proxy independent of
  wall-clock scheduling noise)

---

## 7. Adopt, do not build: existing components found

This is the part that changes the schedule. Several things we planned to
write already exist:

### 7.1 A mature arm64→x86-64 JIT: **dynarmic**
<https://github.com/suyu-emu/dynarmic> — BSD-0, C++20, used in production by
Switch emulators. Supports **guest v8 (64-bit)** and **host x86-64**, has a
"bring your own memory system" API and code-injection hooks. This is the
single most valuable find: R4 no longer means "write a JIT", it means
"integrate a JIT as a QEMU accelerator".

Also usable / to borrow from:
- **bifrost-emu** (FrostJIT, Unlicense) <https://github.com/sloppyman2567/bifrost-emu>
  — arm64→x86-64 JIT with typed IR → SSA → x86-64, block chaining,
  indirect-branch cache, tier-2 superblocks. Newer, less mature, no license
  friction.
- **ballistic** <https://github.com/pound-emu/ballistic> — dynarmic rewrite,
  currently Tier-1 only, **GPLv2** (viral; avoid unless the project's licence
  allows).
- **Digitalis** <https://digitalisx64.github.io/> — open ARM64→x86_64 backend
  on AOSP's Berberis with interpreter / lite / heavy tiers; a good design
  template for a tiered translator.
- **a64tox64** <https://github.com/dslsdzc/a64tox64> — a survey repo that
  collects the ARM64→x86-64 papers *and* reference-tree pointers; use it as
  our reading list instead of re-deriving it.

### 7.2 A QEMU-integrated speedup we can copy: **mixed-mode shared libraries**
Spink & Franke, LCTES 2024 <https://doi.org/10.1145/3652032.3657565> —
implemented **inside open-source QEMU**: intercept calls into shared
libraries and redirect them to native host implementations, with an IDL
generating the marshalling stubs. **2.7×–6.3× average, up to 28×.**

Why this matters more for us than for them: iOS userland is almost entirely
dyld-shared-cache code, so a few hot leaf libraries (libm, zlib, SQLite,
CommonCrypto) are a large share of the cycles. Start there, not with UIKit.

### 7.3 Free wins, no research needed
- QEMU's own **savevm/loadvm** → instant-on resume. No code.
- QEMU's **GTK/SDL display or VNC** instead of our QMP `pmemsave` viewer →
  deletes a component we wrote and removes 11 MB/frame.
- Our own QEMU build with `-march=native`, LTO and PGO.
- The vphone fork (QEMU 10.2.2 + iOS TCG work) we already cloned.

### 7.4 Revised effort for R4

| Approach | Effort | Note |
| --- | --- | --- |
| Write an arm64→x86-64 JIT from scratch | 1–2 person-years | avoid |
| **Integrate dynarmic/FrostJIT as a QEMU accel** | **3–6 months** | first prove it on an arm64 **Linux** guest, then point it at iOS |
| Mixed-mode shared libraries only | 3–6 weeks | 2.7–6.3× on library-heavy code, inside QEMU as published |
| Use QEMU's display + savevm + own build | days | no research at all |

**Recommended order:** free wins → mixed-mode libraries → dynarmic backend
prototype on Linux → only then, iOS.
