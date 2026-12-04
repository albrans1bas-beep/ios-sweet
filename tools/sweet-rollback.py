#!/usr/bin/env python3
"""Roll a Sweet Runner overlay back to an internal snapshot — W7, PLAN-V2 section 6.

    python tools/sweet-rollback.py --rundir run/live list
    python tools/sweet-rollback.py --rundir run/live rollback boot --force
    python tools/sweet-rollback.py --rundir run/live rollback --newest --force
    python tools/sweet-rollback.py --overlay run/live/rootfs-overlay.qcow2 list

The companion of tools/sweet-reset.py and tools/sweet-snap.py:

* sweet-snap.py saves / loads snapshots over QMP — it needs QEMU running.
* sweet-reset.py deletes the overlay outright — the "reset to clean" button.
* This tool rolls the overlay's *disk* back to a snapshot while QEMU is
  stopped, via `qemu-img snapshot -a`. That is the recovery path when the
  VM is wedged or dead (PLAN-V2 R9): a hard-killed QEMU can leave a dirty
  HFS+ volume behind, and rolling back to the last good snapshot is
  cheaper than rebuilding the image.

`qemu-img snapshot -a` restores the disk only. The snapshot also holds
RAM + device state, so the next boot should use `--loadvm NAME` (or
`--resume` for the newest) to come back with SpringBoard already running;
a plain boot starts from the rolled-back disk instead. The snapshot
itself is kept by the rollback, so it can be rolled back to again.

Safety: the tool refuses while QEMU is alive — it probes the QMP monitor
endpoint in <rundir>/mon.txt (same convention as qemu-sweet.py) and
refuses when anything answers; qemu-img's own image lock is the
backstop if the probe cannot tell. Without --force it only prints what
it would do. Snapshot names are single whitespace-free tokens, the same
assumption qemu-sweet.py's newest_snapshot() parser makes.

Exit codes: 0 done, 1 usage / overlay or qemu-img missing, 2 no
snapshots / unknown snapshot name, 3 qemu-img failed, 4 QEMU still
running.
"""
import argparse
import os
import shutil
import socket
import struct
import subprocess
import sys

OVERLAY_NAME = "rootfs-overlay.qcow2"


def qemu_img_install_dirs():
    """The Windows install directories find_qemu_img probes.

    SWEET_QEMU_IMG_DIRS overrides the list (issue #85); an empty
    string means no fallback directories at all. Kept on its own
    so a check can state what the list is without creating files
    at the literal install paths (issue #87): on Windows,
    os.path.join(tempdir, 'C:/Program Files/...') drops the
    tempdir, so a fixture write lands on the real QEMU install.
    """
    override = os.environ.get("SWEET_QEMU_IMG_DIRS")
    if override is None:
        return ("C:/Program Files/QEMU",
                "C:/Program Files/qemu",
                "C:/Program Files (x86)/QEMU")
    if override == "":
        return ()
    return tuple(override.split(os.pathsep))


def find_qemu_img(explicit=None):
    """Locate qemu-img the way the rest of the tools do.

    On Windows the official QEMU build installs to C:/Program Files/QEMU and
    is often *not* on PATH, which made a real rollback impossible on the
    user's machine while the tests still passed (they put a fake qemu-img on
    PATH).  Try PATH in both spellings, then the usual install directories.

    SWEET_QEMU_IMG_DIRS overrides the install-directory list with a
    pathsep-separated list of directories (issue #85): an empty string
    means no fallback directories at all, so a check can state
    "no qemu-img anywhere" on a host that has QEMU installed instead
    of letting the host decide the answer.
    """
    if explicit:
        return explicit
    env = os.environ.get("QEMU_IMG")
    if env:
        return env
    names = ("qemu-img.exe", "qemu-img") if os.name == "nt" else ("qemu-img",)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    if os.name == "nt":
        for directory in qemu_img_install_dirs():
            candidate = os.path.join(directory, "qemu-img.exe")
            if os.path.isfile(candidate):
                return candidate
    return names[0]


def _parse_tcp_listener_table(raw):
    """The ports in LISTEN state in a GetExtendedTcpTable buffer.

    Pure - no ctypes, no WinDLL - so the suite can pin the layout
    on any host with a crafted buffer. Layout: one DWORD with the
    row count, then that many MIB_TCPROW_OWNER_PID rows of six
    DWORDs (24 bytes) each. The first row starts at offset 4, right
    after the count - not at 4 + 24, which skipped row 0 and so
    missed a listener that happened to be first in the table
    (issue #89's review caught it; the merge carried it anyway).
    dwState 2 is MIB_TCP_STATE_LISTEN, dwLocalPort is 2
    network-order bytes in the low half of the third DWORD.
    A short or empty buffer reads as no listeners, never a crash.
    """
    if len(raw) < 4:
        return set()
    count = struct.unpack_from('<I', raw, 0)[0]
    row = 4
    ports = set()
    for _ in range(count):
        if row + 24 > len(raw):
            break
        state, _addr, local = struct.unpack_from('<III', raw, row)
        if state == 2:
            ports.add(((local & 0xFF) << 8) | ((local >> 8) & 0xFF))
        row += 24
    return ports


def _windows_listening_ports():
    """The set of ports in LISTEN state, from the OS table, or None.

    GetExtendedTcpTable answers from the kernel in a fixed layout, so it does
    not depend on how netstat names the state. The text parse matched the
    literal "LISTENING", and a state name that is localized - or a netstat that
    is not there at all - makes the answer None, which the caller reads as
    "cannot tell" and fails closed on: a stopped QEMU then reports as running on
    the product OS, which is #85's defect through a different door.

    MIB_TCPROW_OWNER_PID is six DWORDs; dwState 2 is MIB_TCP_STATE_LISTEN and
    dwLocalPort is 2 network-order bytes in the low half.
    """
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return None
    try:
        iphlpapi = ctypes.WinDLL("iphlpapi.dll")
    except (OSError, AttributeError):
        return None
    AF_INET = 2
    TCP_TABLE_OWNER_PID_LISTENER = 3
    size = wintypes.DWORD(0)
    rc = iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False,
                                      AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0)
    if rc != 122 or size.value == 0:      # 122 = ERROR_INSUFFICIENT_BUFFER
        return None
    buf = ctypes.create_string_buffer(size.value)
    rc = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False,
                                      AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0)
    if rc != 0:
        return None
    return _parse_tcp_listener_table(buf.raw[:size.value])


def port_listening(host, port):
    """True when the OS reports something LISTENING on port, False
    when it reports nothing there, None when it cannot tell.

    netstat on Windows, ss on POSIX; both are already on the machine,
    no new dependency. A missing tool, a failed run, or output that
    does not parse is None, and the caller fails closed on that.
    A listener on 0.0.0.0 counts: it answers on 127.0.0.1 too.
    """
    if os.name == "nt":
        # The kernel table first: no text, no state-name localization. netstat
        # stays as the fallback for a stack where the table call is refused,
        # and still answers None rather than "nothing is there".
        ports = _windows_listening_ports()
        if ports is not None:
            return int(port) in ports
        cmd = ["netstat", "-ano"]
    else:
        cmd = ["ss", "-ltn"]
    try:
        r = subprocess.run(cmd, encoding='utf-8', errors='replace',
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    suffix = ":%d" % port
    for line in r.stdout.splitlines():
        parts = line.split()
        if os.name == "nt":
            # TCP  127.0.0.1:57622  0.0.0.0:0  LISTENING  1234
            if (len(parts) >= 4 and parts[0] == "TCP"
                    and parts[1].endswith(suffix)
                    and parts[3] == "LISTENING"):
                return True
        else:
            # LISTEN  0  4096  127.0.0.1:57622  0.0.0.0:*
            if (len(parts) >= 4 and parts[0] == "LISTEN"
                    and parts[3].endswith(suffix)):
                return True
    return False


def resolve_overlay(args):
    """Return the overlay path, or exit 1 when it cannot be found."""
    if args.overlay:
        overlay = args.overlay
    else:
        if not os.path.isdir(args.rundir):
            print("sweet-rollback: rundir not found: %s" % args.rundir,
                  file=sys.stderr)
            sys.exit(1)
        overlay = os.path.join(args.rundir, OVERLAY_NAME)
    if not os.path.isfile(overlay):
        print("sweet-rollback: overlay not found: %s" % overlay,
              file=sys.stderr)
        sys.exit(1)
    return overlay


def qemu_running(rundir):
    """True when the QMP monitor in <rundir>/mon.txt answers.

    mon.txt holds the endpoint qemu-sweet.py wrote: tcp:HOST:PORT on
    Windows, unix:PATH elsewhere. A refused / missing socket means no
    QEMU; an unparseable mon.txt warns and lets qemu-img's image lock
    decide instead. A connect that times out is ambiguous on its own:
    on Windows a closed loopback port reports TimeoutError, not
    ConnectionRefusedError, so a stopped QEMU looks exactly like a
    wedged one (issue #85). Before deciding, ask the OS whether
    anything is LISTENING on the port: nothing there means QEMU is
    gone and the rollback may proceed (the qemu-img lock is still the
    backstop); LISTENING means wedged, fail closed; an answer the OS
    cannot give keeps the old fail-closed behaviour.
    """
    if not rundir:
        return False
    mon_file = os.path.join(rundir, "mon.txt")
    if not os.path.isfile(mon_file):
        return False
    try:
        endpoint = open(mon_file, encoding="utf-8").read().strip()
    except OSError as e:
        print("sweet-rollback: cannot read %s: %s" % (mon_file, e),
              file=sys.stderr)
        return False
    host = port = None
    try:
        if endpoint.startswith("tcp:"):
            host, port = endpoint[4:].rsplit(":", 1)
            port = int(port)
            sock = socket.create_connection((host, port), timeout=2)
        elif endpoint.startswith("unix:"):
            sock = socket.socket(socket.AF_UNIX)
            sock.settimeout(2)
            sock.connect(endpoint[5:])
        else:
            raise ValueError("unknown endpoint %r" % endpoint)
    except (FileNotFoundError, ConnectionRefusedError):
        # No listener: QEMU is stopped (the normal case — mon.txt
        # outlives the run that wrote it).
        return False
    except socket.timeout:
        # Something holds the socket but never accepts, or nothing is
        # there at all and this stack reports that as a timeout
        # instead of a refusal. Only a positive "nothing LISTENING"
        # from the OS flips the verdict; anything else fails closed.
        if host is not None and port_listening(host, port) is False:
            return False
        print("sweet-rollback: QMP endpoint %s answers too slowly to "
              "prove QEMU is gone; assuming it is still running"
              % endpoint, file=sys.stderr)
        return True
    except (OSError, ValueError) as e:
        print("sweet-rollback: QMP probe inconclusive (%s); relying on "
              "the qemu-img lock" % e, file=sys.stderr)
        return False
    sock.close()
    return True


def list_snapshots(qemu_img, overlay):
    """Return [(name, vm_size, date, clock)] or exit 1/2 on failure.

    `qemu-img snapshot -l` prints a two-line header, then one row per
    snapshot in creation order; the last row is the newest. Same
    parsing as qemu-sweet.py's newest_snapshot().
    """
    try:
        r = subprocess.run([qemu_img, "snapshot", "-l", overlay],
                           encoding='utf-8', errors='replace', capture_output=True, text=True)
    except OSError as e:
        print("sweet-rollback: cannot run %s: %s" % (qemu_img, e),
              file=sys.stderr)
        sys.exit(1)
    if r.returncode != 0:
        print("sweet-rollback: qemu-img snapshot -l failed:\n%s"
              % (r.stderr or r.stdout), file=sys.stderr)
        sys.exit(3)
    rows = []
    for line in r.stdout.splitlines()[2:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        # ID TAG VM_SIZE DATE TIME VM_CLOCK
        rows.append((parts[1], parts[2], parts[3] + " " + parts[4],
                     " ".join(parts[5:])))
    return rows


def cmd_list(args, qemu_img, overlay):
    rows = list_snapshots(qemu_img, overlay)
    if not rows:
        print("sweet-rollback: %s holds no snapshots" % overlay)
        return 2
    print("%-24s %-10s %-19s %s" % ("NAME", "VM SIZE", "DATE", "VM CLOCK"))
    for name, size, date, clock in rows:
        print("%-24s %-10s %-19s %s" % (name, size, date, clock))
    return 0


def cmd_rollback(args, qemu_img, overlay):
    if qemu_running(args.rundir):
        print("sweet-rollback: QEMU is still running for %s — stop it "
              "first (sweet-runner.py shutdown, or kill the QEMU process); "
              "rolling back a live image corrupts it" % args.rundir,
              file=sys.stderr)
        return 4
    rows = list_snapshots(qemu_img, overlay)
    if not rows:
        print("sweet-rollback: %s holds no snapshots" % overlay)
        return 2
    names = [r[0] for r in rows]
    target = rows[-1][0] if args.newest else args.name
    if not target:
        print("sweet-rollback: give a snapshot name or --newest",
              file=sys.stderr)
        return 1
    if target not in names:
        print("sweet-rollback: no snapshot %r in %s (have: %s)"
              % (target, overlay, ", ".join(names)), file=sys.stderr)
        return 2
    print("sweet-rollback: roll %s back to snapshot %r"
          % (overlay, target))
    print("  guest writes after %r are discarded; the snapshot itself "
          "is kept" % target)
    if not args.force:
        print("  dry-run: pass --force to apply it")
        return 0
    r = subprocess.run([qemu_img, "snapshot", "-a", target, overlay],
                       encoding='utf-8', errors='replace', capture_output=True, text=True)
    if r.returncode != 0:
        print("sweet-rollback: qemu-img snapshot -a failed:\n%s"
              % (r.stderr or r.stdout), file=sys.stderr)
        if "lock" in (r.stderr or "").lower():
            print("sweet-rollback: the image is locked — QEMU may still "
                  "be running for this run dir", file=sys.stderr)
        return 3
    print("sweet-rollback: %s is back at %r" % (overlay, target))
    print("  next boot: qemu-sweet.py ... --overlay --loadvm %s "
          "(restores RAM too) or a plain boot from the rolled-back disk"
          % target)
    return 0


def main():
    ap = argparse.ArgumentParser()
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--rundir", help="run dir holding "
                       "rootfs-overlay.qcow2 (and mon.txt)")
    group.add_argument("--overlay", help="qcow2 overlay file directly")
    ap.add_argument("--qemu-img", help="qemu-img binary (default: "
                    "first qemu-img on PATH)")
    sub = ap.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="list internal snapshots in the overlay")
    rb = sub.add_parser("rollback", help="roll the overlay back to a "
                        "snapshot (QEMU must be stopped)")
    rb.add_argument("name", nargs="?", help="snapshot name")
    rb.add_argument("--newest", action="store_true",
                    help="roll back to the newest snapshot")
    rb.add_argument("--force", action="store_true",
                    help="actually roll back; without it, dry-run only")
    a = ap.parse_args()

    qemu_img = find_qemu_img(a.qemu_img)
    if not a.qemu_img and not shutil.which(qemu_img):
        print("sweet-rollback: qemu-img not found on PATH — install QEMU "
              "or pass --qemu-img PATH", file=sys.stderr)
        return 1
    overlay = resolve_overlay(a)
    if a.action == "list":
        return cmd_list(a, qemu_img, overlay)
    return cmd_rollback(a, qemu_img, overlay)


if __name__ == "__main__":
    sys.exit(main())
