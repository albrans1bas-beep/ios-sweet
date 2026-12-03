#!/usr/bin/env python3
"""Tests for tools/sweet-input.py (issue #4: a fast short swipe is
silently ignored by SpringBoard, so the defaults must be the slow
measured values).

The defaults and the home gesture are checked against the module
constants, and the touch methods against a stubbed QMP session — no
guest, no QEMU, so this suite runs on Windows too. The pacing-order
check below makes one TCP loopback connection attempt to a refused
port (127.0.0.1:1, no Unix socket anywhere) to prove a valid interval
gets past validation; the invalid-interval cases exit before any
connection is attempted. The --help text is checked end to end as a
subprocess; --help exits before any QMP connection is attempted. Run:
python3 test_sweet_input.py"""
import importlib.util
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

CHECKS = 0


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def load_input():
    spec = importlib.util.spec_from_file_location(
        "sweet_input", os.path.join(HERE, "sweet-input.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeSession:
    """Records every QMP call instead of talking to QEMU."""

    def __init__(self):
        self.calls = []

    def __call__(self, execute, **args):
        self.calls.append((execute, args))
        return {"return": {}}


def stub_touch(mod, panel=(1125, 2436)):
    """A Touch that never opens a QMP session."""
    t = object.__new__(mod.Touch)
    t.qs = None
    t.sess = (None, FakeSession())
    t.panel_w, t.panel_h = panel
    t.device = None
    return t


def test_defaults(mod):
    check("default swipe delay is 45 ms", mod.SWIPE_MS_DEFAULT == 45,
          str(mod.SWIPE_MS_DEFAULT))
    check("default step minimum is 12", mod.SWIPE_STEPS_MIN == 12)
    check("home drag (1980 px) scales to 79 steps",
          mod.default_steps(562, 2380, 562, 400) == 79)
    check("1200 px drag scales to 48 steps",
          mod.default_steps(0, 0, 0, 1200) == 48)
    check("short drag keeps the 12-step minimum",
          mod.default_steps(0, 0, 100, 0) == 12)
    check("zero-distance swipe keeps the 12-step minimum",
          mod.default_steps(100, 100, 100, 100) == 12)
    check("resolve_swipe with no flags gives slow defaults",
          mod.resolve_swipe(None, None, 562, 2380, 562, 400) == (79, 45))
    check("resolve_swipe respects explicit steps",
          mod.resolve_swipe(5, None, 562, 2380, 562, 400) == (5, 45))
    check("resolve_swipe respects explicit ms",
          mod.resolve_swipe(None, mod.SWIPE_MS_MIN, 562, 2380, 562, 400)
          == (79, mod.SWIPE_MS_MIN))
    # issue #30 item 4: below the floor is a refusal, not a clamp. usb-kbd
    # polls at 10 ms with a 16-entry queue, so injection faster than that is
    # dropped or coalesced and the guest sees one jump, not a drag - which is
    # how 16- and 30-step swipes were silently ignored in #4 while the 60-step
    # 45 ms drag worked.
    check("the floor is the usb-kbd poll plus a margin", mod.SWIPE_MS_MIN == 12,
          str(mod.SWIPE_MS_MIN))
    try:
        mod.resolve_swipe(None, 10, 562, 2380, 562, 400)
        refused, why = False, 'accepted 10 ms'
    except SystemExit as e:
        refused, why = True, str(e)
    check("a --ms below the floor exits instead of clamping", refused, why)
    check("the refusal names the queue and the poll, not just the flag",
          refused and 'usb-kbd' in why and '16-entry' in why and '--ms 10' in why,
          why[:80])
    check("the refusal does not silently produce the floor",
          refused and 'is 12' not in why.replace('--ms 12', ''), why[:80])
    check("home gesture is the measured one",
          mod.HOME_GESTURE == (562, 2380, 562, 400, 60, 45))


class RecordingTouch:
    """A Touch stand-in that records swipe calls instead of sending."""

    def __init__(self, panel_h=2436):
        self.panel_h = panel_h
        self.swipes = []

    def swipe(self, x1, y1, x2, y2, steps, ms):
        self.swipes.append((x1, y1, x2, y2, steps, ms))


def test_home_and_back(mod):
    rec = RecordingTouch()
    mod.Touch.home(rec)
    check("home sends the measured gesture",
          rec.swipes == [(562, 2380, 562, 400, 60, 45)],
          str(rec.swipes))
    rec = RecordingTouch()
    mod.Touch.back(rec)
    check("back defaults to the slow values, not 12x16",
          rec.swipes == [(0, 1218, 300, 1218, 12, 45)],
          str(rec.swipes))
    rec = RecordingTouch()
    mod.Touch.back(rec, steps=20, ms=30)
    check("back respects explicit steps/ms",
          rec.swipes == [(0, 1218, 300, 1218, 20, 30)],
          str(rec.swipes))


def test_swipe_events(mod):
    t = stub_touch(mod)
    t.swipe(0, 0, 300, 0, 3, 0)
    calls = t.sess[1].calls
    check("swipe sends down + steps moves + up",
          len(calls) == 5, str(len(calls)))
    check("every swipe call is input-send-event",
          all(c[0] == "input-send-event" for c in calls))
    first = calls[0][1]["events"]
    check("first call presses the button down at the start point",
          first[-1] == {"type": "btn", "data": {"down": True, "button": "left"}}
          and first[0]["data"]["value"] == 0)
    last = calls[-1][1]["events"]
    check("last call releases the button",
          last == [{"type": "btn", "data": {"down": False, "button": "left"}}])
    check("middle calls carry only absolute moves",
          all(set(e["type"] for e in c[1]["events"]) == {"abs"}
              for c in calls[1:-1]))
    # The last move lands at the end point: x maps 300/1124 of the axis.
    end_x = calls[-2][1]["events"][0]["data"]["value"]
    check("last move reaches the end point",
          end_x == int(300 * 0x7FFF / 1124), str(end_x))


def test_tap_events(mod):
    t = stub_touch(mod)
    t.tap(562, 1200)
    calls = t.sess[1].calls
    check("tap sends down then up",
          len(calls) == 2
          and calls[0][1]["events"][-1]["data"]["down"] is True
          and calls[1][1]["events"][0]["data"]["down"] is False)


def test_pacing_validated_before_monitor(mod):
    # issue #77: a --ms below the floor is a local argument error and
    # must fail with the pacing diagnostic before mon.txt is read or the
    # QMP monitor is contacted, so a missing monitor cannot mask it with
    # a connection traceback. Port 1 on loopback is unused, so any
    # connection attempt would refuse; the fixed CLI never gets that far.
    cases = (
        ("swipe", ["--mon", "tcp:127.0.0.1:1", "--ms", "5",
                   "swipe", "0", "0", "100", "0"]),
        ("back", ["--mon", "tcp:127.0.0.1:1", "--ms", "5", "back"]),
    )
    for label, argv in cases:
        r = subprocess.run([sys.executable,
                            os.path.join(HERE, "sweet-input.py")] + argv,
                           encoding='utf-8', errors='replace',
                           capture_output=True, text=True)
        check("invalid --ms fails before the monitor (%s)" % label,
              r.returncode == 1, str(r.returncode))
        check("invalid --ms explains the 12 ms minimum (%s)" % label,
              "12 ms floor" in r.stderr and "--ms 5" in r.stderr,
              r.stderr[:120])
        check("invalid --ms shows no connection traceback (%s)" % label,
              "Traceback" not in r.stderr
              and "ConnectionRefusedError" not in r.stderr, r.stderr[:120])
    # The ordering the other way: a valid interval gets past the pacing
    # check and fails on the genuinely missing monitor instead.
    r = subprocess.run([sys.executable,
                        os.path.join(HERE, "sweet-input.py"),
                        "--mon", "tcp:127.0.0.1:1", "--ms", "45",
                        "swipe", "0", "0", "100", "0"],
                       encoding='utf-8', errors='replace',
                       capture_output=True, text=True)
    check("a valid --ms is not refused by the pacing check",
          r.returncode != 0 and "12 ms floor" not in r.stderr,
          r.stderr[:120])


def test_help(mod):
    r = subprocess.run([sys.executable,
                        os.path.join(HERE, "sweet-input.py"), "--help"],
                       encoding='utf-8', errors='replace', capture_output=True, text=True)
    check("--help exits 0 without a QMP connection", r.returncode == 0,
          r.stderr[:200])
    check("--help names the silent-ignore failure mode",
          "silently ignored" in r.stdout)
    check("--help documents the home subcommand",
          "{tap,swipe,long-press,back,home,key}" in r.stdout
          and "562,2380" in r.stdout)
    check("--help documents the slow defaults",
          "--ms 45" in r.stdout and "max(12, distance // 25)" in r.stdout)


def main():
    mod = load_input()
    test_defaults(mod)
    test_home_and_back(mod)
    test_swipe_events(mod)
    test_tap_events(mod)
    test_pacing_validated_before_monitor(mod)
    test_help(mod)
    print("test_sweet_input: %d checks passed" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
