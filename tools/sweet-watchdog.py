#!/usr/bin/env python3
"""Guest-hang watchdog — W1, PLAN-V2 section 6.

    python tools/sweet-watchdog.py --rundir run/live --timeout 300
    python tools/sweet-watchdog.py --rundir run/live --timeout 300 --kill --pid 1234

A QEMU run is "progressing" while any of its outputs keep changing:
serial.txt, qemu.log, the framebuffer dumps (fb.png / fb-*.png) and
metrics.json. If none of them has changed for --timeout seconds the
guest is hung — typically a deadlocked boot or a wedged SpringBoard,
the failure PLAN-V2 R9 (recover from a wedged VM) is about.

Default mode only reports: exit 0 progressing, 1 hung, 2 rundir
missing or no progress files yet (a run that has not started).
With --kill and --pid, a hung run also SIGTERMs the QEMU process so
the runner can restart it from the newest snapshot (--resume).

The timeout is deliberately long by default (300 s): a cold boot
takes minutes and the guest can sit quiet for a while between
milestones, so a short timeout would kill healthy boots.
"""
import argparse
import os
import signal
import sys
import time

WATCH_NAMES = ("serial.txt", "qemu.log", "metrics.json", "mon.txt")
WATCH_PREFIXES = ("fb-",)
WATCH_EXTS = (".png", ".ppm")


def newest_mtime(rundir):
    newest = None
    for name in os.listdir(rundir):
        path = os.path.join(rundir, name)
        if not os.path.isfile(path):
            continue
        if name in WATCH_NAMES or name.startswith(WATCH_PREFIXES) \
                or name.endswith(WATCH_EXTS):
            mtime = os.path.getmtime(path)
            if newest is None or mtime > newest:
                newest = mtime
    return newest


def _pid_exited_windows(pid):
    """True when pid is a terminated Windows process, False when it is
    still running, None when the question cannot be answered.

    os.kill(pid, 0) cannot answer this: a terminated process whose
    handle the parent still holds (the runner's Popen for QEMU, or
    the suite's sleeper after kill() + wait()) still answers to
    OpenProcess, so the signal-0 probe says "live" for a dead pid —
    the windows-latest runs at 032c3663 / 06f31421 went red on
    exactly this. The exit code does not lie: GetExitCodeProcess
    returns STILL_ACTIVE (259) only while the process runs, and its
    real exit code once it has exited, handle held or not.
    """
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return True  # no such process at all
        try:
            code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return None
            return code.value != 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rundir", required=True)
    ap.add_argument("--timeout", type=float, default=300,
                    help="seconds with no output change before the guest counts as hung (default 300)")
    ap.add_argument("--kill", action="store_true",
                    help="SIGTERM the QEMU process (needs --pid) when hung")
    ap.add_argument("--pid", type=int, default=None,
                    help="QEMU process id to kill when hung")
    a = ap.parse_args()
    if not os.path.isdir(a.rundir):
        print("sweet-watchdog: rundir not found: %s" % a.rundir, file=sys.stderr)
        return 2
    newest = newest_mtime(a.rundir)
    if newest is None:
        print("sweet-watchdog: no progress files in %s yet" % a.rundir)
        return 2
    idle = time.time() - newest
    if idle < a.timeout:
        print("sweet-watchdog: progressing (last output %.0fs ago)" % idle)
        return 0
    print("sweet-watchdog: HUNG — no output for %.0fs (timeout %.0fs)" % (idle, a.timeout))
    if a.kill:
        if not a.pid:
            print("sweet-watchdog: --kill needs --pid; not killing", file=sys.stderr)
            return 1
        try:
            os.kill(a.pid, signal.SIGTERM)
        except ProcessLookupError:
            print("sweet-watchdog: pid %d already gone" % a.pid)
        except OSError:
            # Windows: TerminateProcess on an already-dead process
            # fails with ERROR_ACCESS_DENIED, so a dead pid looks
            # like a permission problem. Ask the kernel for the exit
            # code first (see _pid_exited_windows); fall back to
            # the signal-0 probe when that question cannot be
            # answered (not Windows, or ctypes unavailable).
            gone = None
            if sys.platform == "win32":
                gone = _pid_exited_windows(a.pid)
            if gone is None:
                try:
                    os.kill(a.pid, 0)
                except ProcessLookupError:
                    gone = True
                except OSError:
                    gone = False
                else:
                    gone = False
            if gone:
                print("sweet-watchdog: pid %d already gone" % a.pid)
            else:
                print("sweet-watchdog: no permission to kill pid %d" % a.pid, file=sys.stderr)
        else:
            print("sweet-watchdog: sent SIGTERM to pid %d" % a.pid)
    return 1


if __name__ == "__main__":
    sys.exit(main())
