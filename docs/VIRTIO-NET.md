# W2: networking — virtio-net → `vnet0` + host NAT

Design note for PLAN-V2 W2. Exit: no hardware-query timeouts in the
first 5 minutes; Safari loads a page; `NSURLSession` does not hang.

## Current state (2026-12-04)

- **The virtio-net path is in progress and unproven.** The host side is
  staged: `tools/qemu-sweet.py --net-virtio` attaches
  `-netdev user,id=net0` + `-device virtio-net-device,netdev=net0`
  (the `virt` board has no PCI bus, so it is never `virtio-net-pci`),
  records `network: virtio-net` in `result.json`, and silences the
  no-NIC notice. `rootfs.yml`'s `net: virtio` choice bakes
  `sweetnet=1` into the payload cmdline, writes `/etc/resolv.conf`
  with `nameserver 10.0.2.3` into the image, installs a
  `com.sweet.vnet` LaunchDaemon that runs the `sweet-vnet-up` helper
  (built from `tools/sweet-vnet-up.c`) as the userland fallback. The
  driver itself sets `vnet0` to 10.0.2.15/24 with `SIOCAIFADDR`
  (`ifnet_ioctl`, PF_INET) and installs the default route via
  `rtrequest` at attach, because the staged image ships no `ifconfig`
  or `route` (the driver attaches the link but owns no address, and
  iOS has no DHCP client for a raw KPI ifnet), and runs the smoke with
  `--net-virtio`. `tools/sweet-net-accept.py
  --mode virtio` takes the driver's `SWEET VNET: vnet0 up` readiness
  line as its first rung (any `SWEET VNET:` line used to count, including
  failure diagnostics — #97 fixed that: probe and failure lines share
  the prefix and never count). #98 fixed the same shape in the guest
  script itself: a failed `route add` used to be swallowed and the
  script still printed "configured" — now it only reports configured
  on a successful add or after verifying the gateway and interface
  are already there, and exits 1 otherwise.
  **No booted guest has run this path, and no result here proves
  networking works.**
- **Approach 1 (`--net`: `qemu-xhci` + `usb-net`) is dead as staged.**
  Patch `xnu/patches/0075-sweet-usb-ecm.patch` (`bsd/dev/sweet_usb.c`)
  implements the **phone as a USB device**: the DWC device controller
  presents a CDC-ECM function and a `ue0` / 192.168.7.2/24 interface to
  a USB **host**. QEMU's `usb-net` needs the opposite: the guest would
  have to be a USB **host** with an xHCI controller driver and a
  CDC-ECM class driver. 0075 adds neither, so it cannot make `--net`
  bind. The `--net` device lines remain only as an experiment.
- `tools/qemu-sweet.py --extra-args '...'` still appends raw QEMU
  arguments for one-off device work; it is an escape hatch, not a
  network path by itself.
- The old note "iOS ships no virtio-net driver" is why the virtio path
  needs guest code at all. The in-progress kernel patch is that driver;
  its contract is the `sweetnet=1` boot arg and the `vnet0` interface
  name (as documented by the launcher). Treat that as the intended
  interface, not as a measured one.
- W2 in `docs/PROGRESS.md`: battery/thermal/power stubs and the silent
  audio sink are still open alongside the network work.

## The idea

There were two directions: give the guest a device it already knows
(USB Ethernet), or write a small virtio-net driver and use QEMU's
native virtio-mmio transport. The first is dead as staged (above); the
second is in progress. Both use QEMU's user NAT (slirp): guest
10.0.2.15, gateway 10.0.2.2, DNS 10.0.2.3, no host setup and no admin
rights.

## Approach 1 (dead as staged): QEMU `usb-net` + user NAT

The original plan was zero guest code: attach a USB CDC-Ethernet
adapter that iOS's `AppleUSBEthernet` would bind as `ue0`.

```text
-device qemu-xhci,id=xhci
-device usb-net,netdev=net0
-netdev user,id=net0
```

`qemu-xhci` is needed because the `virt` machine has no USB bus by
default. The device lines are still what `--net` emits, and they are
valid QEMU arguments, but that is all they are: they do not give the
guest a USB host stack or a CDC-ECM host driver. Patch 0075 puts the
phone on the **device** side of a USB link (it makes a PC see the
phone as Ethernet), which is the wrong side for this test and cannot
make QEMU's emulated adapter bind. Do not cite `--net` as a networking
path until a booted guest shows `ue0` up and a page load; as staged it
has no route to that.

## Approach 2 (fallback): reachability stub only

If no NIC can bind, stub `SCNetworkReachability` to always report
"online" so `NSURLSession` does not hang, and accept that real fetches
fail. This unblocks app launch and UI flows that gate on reachability,
but Safari stays blank. It is a stopgap, not a network.

## Approach 3 (current, in progress): virtio-net driver for XNU

A small IOKit networking driver mapping virtio-net rings to an iOS
interface, gated by `sweetnet=1` and naming it `vnet0`. The QEMU side
is already the standard virtio-mmio transport:

```text
-netdev user,id=net0
-device virtio-net-device,netdev=net0
```

The launcher also keeps `-global virtio-mmio.force-legacy=false`, the
same modern-transport setting every other virtio device on this guest
uses. The guest patch is another worker's change and is not in this
note's scope.

What exists on the host/rootfs side today:

- `tools/qemu-sweet.py --net-virtio`: the two device lines above,
  `network: virtio-net` in `result.json`, a launch note, mutual
  exclusion with `--net`, and no no-NIC notice.
- `.github/workflows/rootfs.yml` `net: virtio`: adds `sweetnet=1` to
  the baked payload cmdline, runs `sweet-root-tweaks.py
  --resolv-conf --pin-host example.com=<current A records>
  --install-vnet-up` while the image is mounted (`/etc/resolv.conf`,
  `nameserver 10.0.2.3`; an `/etc/hosts` block; the helper and the
  `com.sweet.vnet` job), and launches the smoke with `--net-virtio`.
  The helper is built by `xnu.yml` from `tools/sweet-vnet-up.c` and
  published to `kernel-latest`; `net=virtio` fails loudly if it is
  not there, instead of staging a half-configured image.
- `tools/sweet-net-accept.py --mode virtio`: rung 1 is the driver's
  `SWEET VNET: vnet0 up` readiness line in the captured ring/log, not
  `result.json`'s network value; probe and failure lines with the same
  prefix do not count (#97). Rung 2 is the WebKit.Networking exec, rung
  3 is a web flow (`SWEET VNET: TX flow tcp|udp ...:80|443`), and rung 4
  compares an early framebuffer frame to `safari.png`, the screenshot
  taken after the URL drive. A Settings screen that happens to get
  brighter can neither produce the flow line nor the post-drive
  screenshot (#108).

None of those is proof. The missing pieces are the driver binding the
mmio transport, a configured address on `vnet0`, and a real fetch.

### Why /etc/hosts is pinned

iOS does not use `/etc/resolv.conf` for name resolution. `getaddrinfo`
asks mDNSResponder, and mDNSResponder gets unicast DNS servers from
configd (`dns_configuration_copy`), not from the file configd writes on
macOS. A raw KPI ifnet like `vnet0` has no configd network service, so
no DNS server is published for it yet.

mDNSResponder does read `/etc/hosts` as LocalOnly records. `--pin-host`
writes a marked block there, so `example.com` resolves to its real
Cloudflare addresses. The TCP/TLS connection still goes to the real
site - this is static name resolution, not a local page stub - but it
does not prove that configd DNS works. Packet evidence decides that:
a DNS query to 10.0.2.3 means mDNSResponder used the resolver; no query
means the hosts block answered.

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

## Verify in a booted guest (virtio path)

1. Dispatch `rootfs.yml` with `net=virtio` (or boot locally with
   `--net-virtio` and a payload cmdline containing `sweetnet=1`), wait
   for SpringBoard.
2. Ring dump contains `SWEET VNET: vnet0 up` — the acceptance tool's
   first rung. Probe-only lines mean the driver started but never
   brought the interface up; no line means the driver did not reach
   its probe/ring setup, whatever QEMU had attached.
3. Ring dump contains the driver's `SWEET VNET: in_control SIOCAIFADDR
   vnet0 10.0.2.15 rc 0` and the following `SWEET VNET: ifa ... mask
   ...` line. The image has no `ifconfig`; `SIOCAIFADDR` is the address
   path and the driver calls it with `kernproc`. A `configured vnet0`
   line from `sweet-vnet-up` is optional now (launchd has never been
   observed running the new job) and not evidence by itself.
4. `SWEET VNET: default route 10.0.2.2 rc 0 (scope N)` - the default
   route installed after `SIOCAIFADDR` added the connected /24.
5. `SWEET VNET: first RX` and `first TX` lines plus the periodic
   `rx ... tx ... frames` counters - frames are crossing the device.
   `first TX` only names an EtherType, so it cannot prove a DNS query.
   The driver's `SWEET VNET: TX flow` lines can: a `udp ... -> 10.0.2.3:53`
   line means mDNSResponder queried the slirp resolver; no `:53` line
   means the `/etc/hosts` pin answered. The page connection is the
   `tcp ... -> <pinned IP>:443` line (HTTP is 80; QUIC is `udp :443`).
6. Safari loads `http://example.com` - a page renders. The drive taps
   the dock icon, focuses the field with Command-L, types the name and
   presses Return, waits 90 s, then saves `qemu-out/safari.png`. The
   shot must contain dark page content (not a uniform white frame), the
   ring must carry a `SWEET VNET: TX flow ... -> <pinned IP>:80|443`
   line, and `stage-logs` must come back `NET_VERDICT=accepted`.
   After the screenshot, Safari opens a separate per-run page on the slirp
   host. Acceptance requires its load callback in `safari-probe.json`.
   The callback proves a guest-to-host HTTP response. The screenshot
   and pinned TX line remain the evidence for the external navigation.
7. Ring dump for the first 5 minutes shows no hardware-query timeouts.

The usb checks (`ifconfig ue0`) only apply if approach 1 is ever
revived with a guest-side USB host/CDC-ECM driver.

## Open questions (need a booted guest)

- Does the in-progress driver bind the virtio-mmio transport with
  `-global virtio-mmio.force-legacy=false`, or does it assume legacy
  register layout?
- Does the driver configure 10.0.2.15 itself, or does iOS need a DHCP
  client on `vnet0` first? slirp's DHCP is minimal; watch for the
  interface staying down.
- Answered: `/etc/resolv.conf` is not used for iOS name resolution.
  mDNSResponder reads configd's `dns_configuration`, and `vnet0` has
  no configd service. The `net=virtio` image pins `example.com` in
  `/etc/hosts` as the fallback; whether a DNS query reaches 10.0.2.3
  is still unproven and is read from the first TX frames.
- Answered in #97: the driver logs `SWEET VNET:` on probe and on
  failure too, so the acceptance tool now requires the success-only
  marker `SWEET VNET: vnet0 up` — the last line `sweet_vnet_start()`
  prints, after the thread starts. Probe-only and error-only logs
  fail rung 1; a fixture with either failure message now comes back
  refused, verified in `tools/test_sweet_net_accept.py` (30/30).
- Does WebKit.Networking exec and draw a page once the interface is
  up, or does the blank page have a second cause (reachability, TLS
  trust store, entitlement)?

## Stop rule

If two booted-guest attempts with the virtio driver show no
`SWEET VNET:` probe/ring line, stop and switch to approach 2
(reachability stub) for the milestone; record the ring dump as the
evidence. If the lines appear but `vnet0` never configures, try a
static address before touching the driver again. Do not report the
virtio path as working until the acceptance run is `accepted` with
rows 2 and 3 as well, and do not cite host-side device lines as guest
evidence.

SHA: 57ab10e5c069e67962e125da81c4ed7d8c053296
