# TCG tuning — design note (W4 / S1)

Status: **design note only**. The launcher already passes the main knob
(`tools/qemu-sweet.py --tb-size`, default 4096); nothing here is measured
yet in a booted guest. The A/B plan in §5 is what turns these reasoned
defaults into measured ones.

## 1. What we are tuning

On x86-64 Windows the guest runs under QEMU TCG: every arm64 instruction
is translated to host code at run time and the translations live in a
**translation block (TB) cache**. Two things dominate TCG cost for iOS:

1. **TB cache flushes** — when the cache fills, QEMU flushes it entirely
   and retranslates everything the guest runs next. A flush in the middle
   of a boot is pure lost time.
2. **Serial translation** — with one vCPU there is one TCG thread; the
   guest's boot arc is mostly serial work (see `docs/PERFORMANCE.md` §7:
   the 38-minute boot is dominated by service stalls, not arithmetic).

So the S1 tuning is: make the cache big enough that a boot (nearly) never
flushes it, keep MTTCG on, and do not pay for anything the guest does not
need. Everything else — mixed-mode libraries (S2), dynarmic (S3) — is a
later track; this note is the TCG fallback those tracks keep.

## 2. The knobs, and what we pass today

| Knob | Today | Why |
| --- | --- | --- |
| `-accel tcg,tb-size=N` | `4096` MiB (`--tb-size`, `qemu-sweet.py:325,460`) | §3 |
| `-accel tcg,thread=` | not passed — MTTCG default | §4 |
| `-smp` | `1` (`--smp`, default 1) | guest kernel must also be told `cpus=N`; see §4 |
| `-cpu` | `cortex-a76` | ARMv8.2 like Kryo 470, same `ID_AA64MMFR0` |
| `-icount` | never | forces single-threaded TCG (§4) |
| `-accel tcg,split-wx=` | not passed yet | §4, Windows-only |

## 3. `tb-size`: why 4096 MiB

`tb-size=n` is the TCG translation block cache size in MiB
(`qemu-options.hx`: "Controls the size (in MiB) of the TCG translation
block cache"). Upstream raised the 64-bit default from 32 MB to 1 GiB in
QEMU 5.0 because a small cache flushed "hundreds of times" during a boot
(QEMU commit `600e17b26`).

iOS is far past that default's comfort zone. The launcher comment
(`qemu-sweet.py:454-458`) records the measurement behind our value:

- iOS generates **~5 GB of translated code per boot**;
- with a 1 GiB cache the buffer fills and flushes fully every few
  minutes — vphone-linux measured **14 flushes in 49 min** — and each
  flush retranslates everything the guest runs next;
- 2048 MiB was the old value; **4096 MiB is the S1 value**
  (`docs/PERFORMANCE.md` §2: "the laptop has the RAM for 4 GiB").

4096 is a reasoned starting point, not a measured optimum. It costs 4 GiB
of host RAM on top of guest RAM, which the target laptop can afford; on a
smaller host `--tb-size` turns it down. The A/B in §5 is what confirms or
revises it.

**Verified 2026-12-02 — the 2 GiB ceiling is real, and the clamp is
silent.** Read from the QEMU source we ship (`qemu-build.yml`, QEMU
11.1.3):

- `tcg/x86_64/tcg-target.h:57`: `#define MAX_CODE_GEN_BUFFER_SIZE
  (2 * GiB)` on x86-64. The cap exists because the buffer must fit in
  the range of the host's direct branches, as used by TCG's `goto_tb`
  (`tcg/region.c:890-897`).
- `tcg/region.c:1445-1449` (`tcg_region_init`): if the requested size
  exceeds the cap, it is clamped to the cap — **with no warning**,
  so nothing in the QEMU log reveals it. `tcg_set_tb_size`
  (`accel/tcg/tcg-all.c:408-430`) stores the requested value
  unvalidated; the clamp happens later, at init.
- `tcg/aarch64/tcg-target.h:30`: `#define MAX_CODE_GEN_BUFFER_SIZE
  ((size_t)-1)` — effectively unlimited. On an ARM64 host (tracks B/H)
  the full 4096 MiB is honoured.

So on the x86-64 Windows laptop the launcher has been requesting 4096
and QEMU has been running 2048 all along — which is why
`docs/PERFORMANCE.md` §2 says "we run 2048 today". The launcher now
passes the effective size itself (`tools/qemu-sweet.py`:
`effective_tb_size()`) and prints one line when it clamps, so the
command line is honest and the user is told. `sweet-settings.py`
still accepts up to 16384 MiB; values above 2048 are clamped the same
way on x86-64. The A/B in §5 now tests 2048 vs 1024 on x86-64 — 4096
vs 2048 would have compared 2048 against itself.

## 4. The other knobs

- **`thread=multi` (MTTCG).** `thread=single|multi` controls the number
  of TCG threads; with multi-threading there is one thread per vCPU.
  QEMU enables it by default where the target supports it and no
  incompatible feature (e.g. `icount`/replay) is on — so the launcher
  does not pass it today. If a future QEMU build ever changes that
  default, pass `thread=multi` explicitly rather than silently losing
  it. With `--smp 1` it buys nothing today: one vCPU means one TCG
  thread. `docs/PERFORMANCE.md` §2 recommends **2 vCPUs, not 4**
  ("measured, the stall is serial; more vCPUs cost cache") — that is
  the smp change to try first, and only with the guest kernel told
  `cpus=N` to match.
- **Never `-icount`.** Deterministic instruction counting forces
  single-threaded TCG. It is a debugging tool, not a performance knob.
- **`split-wx=off` (Windows only).** One RWX mapping instead of split
  write/execute mappings means fewer `mprotect` flushes. Only if the
  Windows QEMU build supports it; do not pass it on Linux CI.
- **Host CPU pinning.** Pin QEMU's vCPU threads to distinct physical
  cores (`start /affinity` on Windows) and keep the host off SMT
  siblings (`docs/PERFORMANCE.md` §2). This is a runner concern, not a
  launcher flag.
- **Do not pay for debug output.** `-d int,guest_errors,unimp` logging
  stays on while we are still learning the guest, but a `-d` log on a
  timed run is not a timed run: keep it out of the A/B measurements.

## 5. Measurement plan (the part that is not done)

Run the same payload and the same smoke on the CI/local runner, varying
only one knob at a time, and read the verdict from the tools that already
exist:

| Knob to vary | Values | Metric to watch |
| --- | --- | --- |
| `tb-size` | 1024 / 2048 on x86-64 (4096 / 8192 only differ on aarch64 hosts, where there is no 2 GiB cap — §3) | `boot_to_home`, `tap_latency_ms`, `app_launch_s` |
| `--smp` (+ guest `cpus=N`) | 1 / 2 | `boot_to_home`, `scroll_fps` |
| `thread=` | default / `multi` (explicit) | no change expected; confirms the default |
| `split-wx` (Windows) | on / off | `boot_to_home` |

- Metrics come from `tools/sweet-metrics.py` (`metrics.json`:
  `boot_to_home`, `tap_latency_ms`, `app_launch_s`, `scroll_fps`).
- The baseline is `docs/metrics-baseline.json` (boot 2280 s, tap
  9700 ms, app launch 18.9 s — `docs/PERFORMANCE.md`).
- A change that regresses any metric by > 20% fails the gate
  (`tools/sweet-metric-gate.py`, `metric-gate.yml`); a change that
  improves boot by ≥ 10% with no metric regressing is the new default,
  recorded here and in `docs/PERFORMANCE.md` §2.
- **Do not tune against a stalled boot.** Until the W3 stall fixes land
  (containers, LS pre-seed, gestalt stand-in), boot time is dominated by
  the ~19-minute service stall, and TCG differences drown in it. The
  first honest A/B runs after the stall fixes land.

## 6. What stays for the fork and for S3

- The `ios-sweet-qemu` fork (see `docs/QEMU-FORK.md`) carries the
  vphone TCG work — 16 KiB pages, RAS, indirect-branch cache — which
  attacks the same flush/retranslation cost from the translator side.
  This note's knobs stay as the fork's defaults.
- S3 (`accel/dynarmic`) replaces TCG entirely; when it lands, this note
  becomes the fallback configuration (dynarmic off → TCG with these
  knobs), not the primary path.
- S2 mixed-mode libraries reduce the *amount* of code TCG has to
  translate; a smaller translated footprint means the same `tb-size`
  flushes less often, so re-run the §5 A/B after S2 lands.

## References

- `tools/qemu-sweet.py` `--tb-size` (default 4096), `--smp`, `--cpu`
- `docs/PERFORMANCE.md` §2 (TCG knobs), §7 (stalls dominate boot)
- `docs/metrics-baseline.json` (S1 baseline numbers)
- `docs/QEMU-FORK.md` (vphone TCG work in the fork)
- QEMU `qemu-options.hx` (`tb-size`, `thread=single|multi`)
- QEMU 11.1.3 source: `tcg/x86_64/tcg-target.h:57`
  (`MAX_CODE_GEN_BUFFER_SIZE (2 * GiB)`), `tcg/aarch64/tcg-target.h:30`
  (unlimited), `tcg/region.c:1445-1449` (silent clamp in
  `tcg_region_init`), `accel/tcg/tcg-all.c:408-430` (`tcg_set_tb_size`
  stores the value unvalidated)
- QEMU commit `600e17b26` ("accel/tcg: increase default code gen buffer
  size for 64 bit", QEMU 5.0)
