# W2: networking — virtio-net → `ue0` + host NAT

Design note for PLAN-V2 W2. Exit: no hardware-query timeouts in the
first 5 minutes; Safari loads a page; `NSURLSession` does not hang.

## Current state (2026-12-02)

- Update: `tools/qemu-sweet.py --net` now attaches the approach-1 device
  (`qemu-xhci` + `usb-net` on `-netdev user`); tested locally with a
  stubbed QEMU (the three device lines appear with `--net`, absent
  without it). Still unverified in a booted guest: whether
  `AppleUSBEthernet` binds it as `ue0` and Safari loads a page.
- Update: `tools/qemu-sweet.py --extra-args '...'` appends extra QEMU
  arguments verbatim (issue #5) — the escape hatch for one-off device
  variants, so experiments keep the launcher plumbing (`mon.txt`,
  `fb.png`, `qemu.log`) instead of a hand-built QEMU line. The exact
  test from issue #5 (`qemu-xhci` + `usb-net` on user NAT) is already
  `--net`, so no new flag was needed for that test itself.
- Update: the rootfs job now logs the ethernet drivers in the staged
  image while it is mounted (`ls /System/Library/Extensions` for a
  kext, `grep -r USBEthernet /System/Library/DriverExtensions` for a
  DEXT) — that answers "is there a driver at all" on the next run,
  and the booted test only has to answer the binding question.
- Before that, `tools/qemu-sweet.py` attached no network device at all:
  no `-netdev`, no `virtio-net`, no USB bus. The guest had no NIC.
- Safari opens but stays blank. iOS ships no virtio-net driver, so
  attaching a virtio-net device alone changes nothing: nothing in the
  guest would bind to it.
- W2 in `docs/PROGRESS.md`: virtio-blk / gpu / input done; virtio-net →
  `ue0` + host NAT, reachability stub, battery/thermal/power stubs and
  the silent audio sink are all still open.

## The idea

Do not write a network driver. Give the guest a device iOS already
knows: a USB CDC-Ethernet adapter. iOS's `AppleUSBEthernet` binds CDC-ECM
devices and names the interface `ue0`. QEMU can emulate exactly that
device, so the guest side needs no new code at all.

## Approach 1 (first): QEMU `usb-net` + user NAT

Add a `--net` flag to `tools/qemu-sweet.py`, following the same pattern
as the existing `--gpu` / `--input` device lines:

```text
-device qemu-xhci,id=xhci
-device usb-net,netdev=net0
-netdev user,id=net0
```

- `qemu-xhci` is needed because the `virt` machine has no USB bus by
  default.
- `-netdev user` is QEMU's built-in NAT (slirp): the guest gets
  10.0.2.15, gateway 10.0.2.2, DNS 10.0.2.3. No host setup, no admin
  rights, works on the Windows host exactly as on Linux CI.
- Outbound traffic is what the emulator needs (Safari, the local
  "Sweet App Store" catalog, software-update stubs). Inbound connections
  are not needed; do not add `hostfwd` until something asks for it.

Why this wins: zero guest code, zero host setup, and the same three
lines work in CI and on the user's Windows machine.

## Approach 2 (fallback): reachability stub only

If `AppleUSBEthernet` refuses to bind QEMU's emulated adapter, stub
`SCNetworkReachability` to always report "online" so `NSURLSession`
does not hang, and accept that real fetches fail. This unblocks app
launch and UI flows that gate on reachability, but Safari stays blank.
It is a stopgap, not a network.

## Approach 3 (last resort): write a virtio-net driver for XNU

A new IOKit networking kext mapping virtio-net rings to an iOS
interface. Months of work, a new kernel patch series, and it still
needs the NAT side from approach 1. Only if approach 1 provably
cannot bind. Do not start this without a booted-guest test showing
approach 1 failing.

## Battery / thermal / power stubs

Same pattern as the gestalt stand-in: daemons (`powerd`, `thermalmonitord`)
query IOKit for values that do not exist on `virt` and block or spin.
The fix is a small set of fixed answers (battery 100% / charging,
thermal nominal, power source AC) returned from the existing device
stubs, not a real sensor model. Measure first: run 5 minutes with the
ring dump and count hardware-query timeouts before and after.

## Silent audio sink

QEMU `-audio none` already exists as a backend; wire it as the default
in `qemu-sweet.py` so the guest audio stack has a sink that accepts
samples and drops them, instead of blocking on a missing device.

## Verify in a booted guest (first test)

1. Boot with `--net`, wait for SpringBoard.
2. `ifconfig ue0` — the interface exists and has 10.0.2.15.
3. `ping -c 2 10.0.2.2` — the NAT gateway answers.
4. Safari loads `http://example.com` — a page renders.
5. Ring dump for the first 5 minutes shows no hardware-query timeouts.

## Open questions (need a booted guest)

- Does `AppleUSBEthernet` bind QEMU's `usb-net` adapter (vendor
  0x0525, product 0xa4a2)? The CDC-ECM class match says it should, but
  only a booted guest proves it.
- Does the `virt` machine's `qemu-xhci` sit on a bus the iOS USB stack
  enumerates, or does the guest need a USB controller patch?
- Does iOS need a DHCP offer with a specific option set before it
  marks `ue0` up? slirp's DHCP is minimal; watch for the interface
  staying down.

## Stop rule

If approach 1 does not produce a bound `ue0` after two booted-guest
attempts with different USB controller placements (xhci on the PCIe
root vs. a second controller), stop and switch to approach 2 for the
milestone, then revisit with the DSC-patch fallback in mind.
