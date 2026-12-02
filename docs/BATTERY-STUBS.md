# W2: battery / thermal / power-source stubs

Design note for PLAN-V2 W2. Exit: no hardware-query timeouts in the
first 5 minutes; SpringBoard shows a sane battery state; `powerd` and
`thermalmonitord` stay quiet instead of spinning on missing hardware.

## Current state (2026-12-02)

- The QEMU `virt` machine has no battery, no PMIC, no thermal sensor
  and no power adapter. The guest has no device that answers power or
  thermal queries at all.
- iOS still asks. `powerd` queries the IORegistry for an
  `IOPMPowerSource` (battery state, charger state); `thermalmonitord`
  queries thermal sensors / thermal pressure; SpringBoard and Settings
  read both to draw the battery icon, the Battery settings page and Low
  Power Mode state.
- With nothing answering, the daemons log errors, retry, and in the
  worst case spin. This is the same class of problem as the gestalt
  stand-in (M0): a delivered request with no reply. The stall
  hypothesis is closed for gestalt, but the power/thermal queries are
  still unmeasured — run 5 minutes with the ring dump and count them
  before and after (see "Verify").
- W2 in `docs/PROGRESS.md`: virtio-blk / gpu / input done; virtio-net
  and the reachability stub have design notes; battery / thermal /
  power-source stubs and the silent audio sink are still open.

## The idea

Do not model a battery. Return fixed, boring answers: battery 100%,
charging, on AC power, thermal nominal. An emulator does not need a
discharge curve; it needs the daemons to stop asking and the UI to
stop showing 0% / "Service" warnings. Same pattern as the gestalt
stand-in: a small set of fixed answers, not a real sensor model.

## Approach 1 (first): a tiny kernel patch publishing a fake power source

Add one small patch to the existing XNU patch series (same style as
the SweetFramebuffer / `sweet_panel` patches), registering a
pseudo-device that publishes an `IOPMPowerSource` in the IORegistry
with fixed properties:

```text
ExternalConnected     = true      (AC adapter present)
IsCharging            = true
CurrentCapacity       = 100
MaxCapacity           = 100
DesignCapacity        = 100
CycleCount            = 0
Voltage               = 4200 mV   (full-charge voltage, nominal)
Amperage              = 0 mA      (full: no net current)
Temperature           = 2500      (25.0 C, in 0.01 C units)
BatteryInstalled      = true
```

- `powerd` finds the power source it expects, SpringBoard draws 100%
  with a charging bolt, Settings > Battery shows 100% with no
  "Service" warning, and nothing auto-engages Low Power Mode.
- Thermal: publish the same pseudo-device (or a second one) answering
  thermal pressure as nominal (level 0, no mitigation). On real
  hardware `thermalmonitord` reads SMC keys / the `AppleThermal`
  entry; on `virt` there is neither, so a fixed "nominal" answer is
  the whole stub.
- Why a kernel patch and not a device-tree node: a DT node still needs
  a driver to bind to it (`AppleSmartBattery` expects a real PMIC
  behind it). A pseudo-device in the patch series needs no new
  hardware model and no QEMU-side device, and it follows the pattern
  the series already uses.

## Approach 2 (fallback): DSC-patch the client daemons

If publishing a fake `IOPMPowerSource` does not quiet the daemons
(they may also want `AppleSmartBattery`-specific properties such as
`ManufacturerData` or a serial number), patch the client side the way
the gestalt stand-in does: patch `powerd` / `thermalmonitord` (or
their IOKit client stubs in the DSC) to return the same fixed values
without blocking. This is the same technique as
`docs/GESTALT-STANDIN.md` and `docs/REACHABILITY-STUB.md`. It is a
fallback, not the first try, because it touches one daemon per patch
instead of answering once in the kernel.

## Approach 3 (not now): a QEMU-side device

A QEMU `virt` device emulating a PMIC / fuel gauge with a real
register model (voltage sag under load, discharge over time). Real
hardware behaviour, but months of work for a number nobody needs: the
emulator is always on wall power. Only if approach 1 provably cannot
publish a power source that the daemons accept. Do not start this
without a booted-guest test showing approach 1 failing.

## What "fixed answers" must not break

- **Low Power Mode must stay off.** A 0% / discharging answer would
  let the guest throttle itself and dim the display. 100% + charging
  + AC keeps every power-gated path (background refresh, display
  brightness, performance management) in its normal state.
- **No thermal mitigation.** A "hot" answer would throttle the guest
  CPU and skew every performance measurement (S1 baselines, metric
  gates). Nominal is the only correct fixed answer.
- **Do not fake a discharge curve.** If anything ever needs a
  draining battery (a battery-life test), that is a separate feature
  with a `--battery-drain` flag, not part of this stub.

## Verify in a booted guest (first test)

1. Boot, wait for SpringBoard, take a ring dump after 5 minutes.
   Count `powerd` / `thermalmonitord` error, retry and timeout lines
   before and after the stub. The stub passes when the count drops to
   zero (or to the pre-existing baseline, if some lines are unrelated).
2. `ioreg -l | grep -i IOPMPowerSource` — the published power source
   exists with `CurrentCapacity = 100`, `IsCharging`, `ExternalConnected`.
3. Status bar shows 100% with the charging bolt; Settings > Battery
   shows 100% and no "Service" warning.
4. `thermalmonitord` reports nominal thermal pressure; no thermal
   mitigation lines in the ring dump over 5 minutes.
5. `powerd` does not restart in a loop (no repeated launchd respawn
   lines for `powerd` / `thermalmonitord` in the ring dump).
6. Re-run the S1 metric baseline afterwards: `boot_to_home`,
   `tap_latency_ms` and `app_launch_s` must not regress — the stub
   removes daemon spin, it must not add any.

## Open questions (need a booted guest)

- Does `powerd` accept a bare `IOPMPowerSource`, or does it also
  require `AppleSmartBattery` properties (serial, manufacturer data)
  before it stops retrying? Only a booted guest proves it.
- On iOS 16, does `thermalmonitord` read thermal pressure from the
  IORegistry, from SMC keys, or from a Mach service? The answer
  decides whether the kernel stub or the DSC patch is the right
  layer.
- Does SpringBoard cache the first power-source reading, so the stub
  has to be present before SpringBoard starts, or does it re-read on
  `IOPMPowerSource` change notifications?

## Stop rule

If approach 1 does not quiet `powerd` / `thermalmonitord` after two
booted-guest attempts (bare `IOPMPowerSource`, then with the
`AppleSmartBattery` properties added), stop and switch to approach 2
for the milestone, then revisit with the QEMU-side device in mind.
