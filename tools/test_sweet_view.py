#!/usr/bin/env python3
"""Tests for tools/sweet-view.py. Runs the viewer against a fake QMP
session — no guest, no QEMU, no tkinter needed. The fake session records
the stop / pmemsave / cont sequence and writes the frame itself, the way
QEMU's pmemsave does, so the grab path (stop, pmemsave, cont even on
error, session closed) and the input scaling (panel pixels to QEMU
tablet axes) are exercised for real. Run:
python3 test_sweet_view.py"""
import argparse
import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))

CHECKS = 0


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def load_view(tmp):
    """Stage sweet-view.py + qemu-sweet.py in a temp dir and import the
    staged tool, so its HERE (where it loads qemu-sweet from) is the
    stage dir and the repo checkout is never touched."""
    stage = os.path.join(tmp, "stage")
    os.makedirs(stage)
    for name in ("sweet-view.py", "qemu-sweet.py"):
        shutil.copy(os.path.join(HERE, name), os.path.join(stage, name))
    spec = importlib.util.spec_from_file_location(
        "sweet_view", os.path.join(stage, "sweet-view.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, stage


class FakeQS:
    """Stand-in for qemu-sweet: framebuffer geometry plus a QMP
    session factory the test controls."""

    FB_BASE, FB_W, FB_H = 0x9C000000, 1125, 2436
    FB_STRIDE = FB_W * 4

    def __init__(self, session=None):
        self.session = session

    def qmp_session(self, ep):
        if isinstance(self.session, Exception):
            raise self.session
        return self.session


class FakeSock:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeSession:
    """A QMP session: records every call, pmemsave writes `frame` to
    the requested file. fail maps an execute name to the exception it
    should raise."""

    def __init__(self, frame=b"", fail=None):
        self.sock = FakeSock()
        self.frame = frame
        self.fail = fail or {}
        self.seen = []  # (execute, kwargs) in call order

    def as_tuple(self):
        return (self.sock, self)

    def __call__(self, execute, **kwargs):
        self.seen.append((execute, kwargs))
        if execute in self.fail:
            raise self.fail[execute]
        if execute == "pmemsave":
            with open(kwargs["filename"], "wb") as fh:
                fh.write(self.frame)
            return {"return": {}}
        return {"return": {}}


def test_parse_endpoint(tmp):
    view, _stage = load_view(tmp)
    check("tcp host:port converts to host;port",
          view.parse_endpoint("tcp:127.0.0.1:4444") == "127.0.0.1;4444")
    check("tcp options after the port are dropped",
          view.parse_endpoint("tcp:10.0.0.5:5555,server,nowait")
          == "10.0.0.5;5555")
    check("tcp localhost converts",
          view.parse_endpoint("tcp:localhost:1234") == "localhost;1234")
    check("surrounding whitespace is stripped",
          view.parse_endpoint("  tcp:127.0.0.1:4444\n") == "127.0.0.1;4444")
    check("unix socket path passes through unchanged",
          view.parse_endpoint("/tmp/mon.sock") == "/tmp/mon.sock")
    check("bare host:port without tcp: passes through",
          view.parse_endpoint("127.0.0.1:4444") == "127.0.0.1:4444")


def test_read_endpoint(tmp):
    view, _stage = load_view(tmp)
    outdir = os.path.join(tmp, "out")
    os.makedirs(outdir)
    with open(os.path.join(outdir, "mon.txt"), "w") as fh:
        fh.write("tcp:127.0.0.1:4444\n")
    a = argparse.Namespace(mon=None, outdir=outdir)
    check("mon.txt tcp endpoint is read and converted",
          view.read_endpoint(a) == "127.0.0.1;4444")
    a = argparse.Namespace(mon="tcp:10.0.0.5:5555", outdir=outdir)
    check("--mon wins over mon.txt",
          view.read_endpoint(a) == "10.0.0.5;5555")
    a = argparse.Namespace(mon="/tmp/mon.sock", outdir=outdir)
    check("--mon unix path passes through",
          view.read_endpoint(a) == "/tmp/mon.sock")
    empty = os.path.join(tmp, "empty")
    os.makedirs(empty)
    a = argparse.Namespace(mon=None, outdir=empty)
    try:
        view.read_endpoint(a)
        check("missing mon.txt exits", False)
    except SystemExit as e:
        check("missing mon.txt exits non-zero", e.code != 0, str(e.code))
        check("missing mon.txt names the path",
              "mon.txt" in str(e), str(e))


def test_grab_happy(tmp):
    view, _stage = load_view(tmp)
    qs = FakeQS()
    frame = bytes(range(256)) * 64
    sess = FakeSession(frame=frame)
    qs.session = sess.as_tuple()
    holder = {"sess": qs.session}
    raw_path = os.path.join(tmp, "view.raw")
    out = view.grab(qs, holder, raw_path)
    check("grab returns the frame bytes", out == frame)
    check("grab calls stop, pmemsave, cont in order",
          [s[0] for s in sess.seen] == ["stop", "pmemsave", "cont"],
          str(sess.seen))
    pmem = sess.seen[1][1]
    check("pmemsave reads the whole framebuffer",
          pmem["val"] == qs.FB_BASE
          and pmem["size"] == qs.FB_STRIDE * qs.FB_H
          and pmem["filename"] == raw_path, str(pmem))
    check("grab closes the session", sess.sock.closed)
    check("grab clears the holder session", holder.get("sess") is None)
    check("grab wrote the raw file", open(raw_path, "rb").read() == frame)


def test_grab_no_session(tmp):
    view, _stage = load_view(tmp)
    qs = FakeQS()
    try:
        view.grab(qs, {}, os.path.join(tmp, "view.raw"))
        check("grab without a session raises", False)
    except OSError as e:
        check("grab without a session raises OSError", True)
        check("grab without a session names the cause",
              "no QMP session" in str(e), str(e))


def test_grab_pmemsave_error(tmp):
    view, _stage = load_view(tmp)
    qs = FakeQS()
    sess = FakeSession(frame=b"x",
                       fail={"pmemsave": RuntimeError("pmemsave boom")})
    qs.session = sess.as_tuple()
    holder = {"sess": qs.session}
    try:
        view.grab(qs, holder, os.path.join(tmp, "view.raw"))
        check("grab with a failing pmemsave raises", False)
    except RuntimeError as e:
        check("grab with a failing pmemsave raises the error",
              "pmemsave boom" in str(e), str(e))
    check("cont still runs when pmemsave fails (guest never left stopped)",
          [s[0] for s in sess.seen] == ["stop", "pmemsave", "cont"],
          str(sess.seen))
    check("session closed after a pmemsave failure", sess.sock.closed)
    check("holder cleared after a pmemsave failure",
          holder.get("sess") is None)


def test_grab_stop_error(tmp):
    view, _stage = load_view(tmp)
    qs = FakeQS()
    sess = FakeSession(frame=b"x",
                       fail={"stop": RuntimeError("stop boom")})
    qs.session = sess.as_tuple()
    holder = {"sess": qs.session}
    try:
        view.grab(qs, holder, os.path.join(tmp, "view.raw"))
        check("grab with a failing stop raises", False)
    except RuntimeError as e:
        check("grab with a failing stop raises the error",
              "stop boom" in str(e), str(e))
    check("cont does not run when stop failed (guest was never stopped)",
          [s[0] for s in sess.seen] == ["stop"], str(sess.seen))
    check("session closed after a stop failure", sess.sock.closed)


def test_input_touch(tmp):
    view, _stage = load_view(tmp)
    qs = FakeQS()
    sess = FakeSession()
    qs.session = sess.as_tuple()
    inp = view.Input(qs, "127.0.0.1;4444")
    inp.touch(0, 0, True)
    check("touch sends one input-send-event call", len(sess.seen) == 1,
          str(sess.seen))
    execute, kwargs = sess.seen[0]
    check("touch uses input-send-event", execute == "input-send-event")
    check("touch targets the gpu console device",
          kwargs.get("device") == "sweetgpu", str(kwargs))
    events = kwargs["events"]
    check("touch down sends x, y and a button event", len(events) == 3,
          str(events))
    check("touch (0,0) maps to axis 0,0",
          events[0]["data"]["value"] == 0
          and events[1]["data"]["value"] == 0, str(events))
    check("touch down sends the left button down",
          events[2] == {"type": "btn",
                        "data": {"down": True, "button": "left"}},
          str(events))
    check("touch down records the down state", inp.down is True)
    sess.seen.clear()
    inp.touch(1124, 2435, False)
    events = sess.seen[0][1]["events"]
    check("touch (max,max) maps to AXIS_MAX,AXIS_MAX",
          events[0]["data"]["value"] == view.AXIS_MAX
          and events[1]["data"]["value"] == view.AXIS_MAX, str(events))
    check("touch up sends the left button up",
          events[2]["data"]["down"] is False, str(events))
    sess.seen.clear()
    inp.touch(562, 1217)
    events = sess.seen[0][1]["events"]
    check("touch with no down sends only the two axis events",
          len(events) == 2, str(events))
    check("touch midpoint scales to (16383, 16376)",
          events[0]["data"]["value"] == 16383
          and events[1]["data"]["value"] == 16376, str(events))
    check("touch with no down leaves the down state alone",
          inp.down is False)


def test_input_key(tmp):
    view, _stage = load_view(tmp)
    qs = FakeQS()
    sess = FakeSession()
    qs.session = sess.as_tuple()
    inp = view.Input(qs, "127.0.0.1;4444")
    inp.key("home")
    check("key sends one send-key call", len(sess.seen) == 1, str(sess.seen))
    execute, kwargs = sess.seen[0]
    check("key uses send-key", execute == "send-key")
    check("key sends the qcode",
          kwargs.get("keys") == [{"type": "qcode", "data": "home"}],
          str(kwargs))
    check("key holds for 100 ms", kwargs.get("hold-time") == 100,
          str(kwargs))


def test_input_call_errors(tmp):
    view, _stage = load_view(tmp)
    qs = FakeQS(session=OSError("connection refused"))
    inp = view.Input(qs, "127.0.0.1;4444")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = inp.call("input-send-event", events=[])
    check("unreachable QMP returns None", r is None)
    check("unreachable QMP says so",
          "cannot reach QMP" in buf.getvalue(), buf.getvalue())
    qs = FakeQS()
    sess = FakeSession(fail={"send-key": RuntimeError("qmp broke")})
    qs.session = sess.as_tuple()
    inp = view.Input(qs, "127.0.0.1;4444")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = inp.key("home")
    check("a failing QMP call returns None", r is None)
    check("a failing QMP call is reported",
          "input failed" in buf.getvalue(), buf.getvalue())
    check("session closed after a failing call", sess.sock.closed)
    qs = FakeQS()
    sess = FakeSession()
    qs.session = sess.as_tuple()
    inp = view.Input(qs, "127.0.0.1;4444")
    sess.fail = {}

    class ErrorSession(FakeSession):
        def __call__(self, execute, **kwargs):
            self.seen.append((execute, kwargs))
            return {"error": {"class": "GenericError", "desc": "nope"}}

    err = ErrorSession()
    qs.session = err.as_tuple()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = inp.key("home")
    check("a QMP error reply is returned, not swallowed",
          r == {"error": {"class": "GenericError", "desc": "nope"}}, str(r))
    check("a QMP error reply is printed",
          "GenericError" in buf.getvalue(), buf.getvalue())


def run_cli(stage, args, cwd):
    return subprocess.run([sys.executable,
                           os.path.join(stage, "sweet-view.py")] + args,
                          cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=60)


def test_cli(tmp):
    _view, stage = load_view(tmp)
    r = run_cli(stage, ["--help"], tmp)
    check("help exits 0", r.returncode == 0, r.stderr)
    check("help names --mon", "--mon" in r.stdout, r.stdout)
    check("help names --fps and --scale",
          "--fps" in r.stdout and "--scale" in r.stdout, r.stdout)
    outdir = os.path.join(tmp, "out")
    r = run_cli(stage, ["--outdir", outdir], tmp)
    check("missing mon.txt exits 1", r.returncode == 1, r.stderr)
    check("missing mon.txt names the path",
          "no monitor endpoint" in r.stderr, r.stderr)


def main():
    tests = [test_parse_endpoint, test_read_endpoint, test_grab_happy,
             test_grab_no_session, test_grab_pmemsave_error,
             test_grab_stop_error, test_input_touch, test_input_key,
             test_input_call_errors, test_cli]
    for t in tests:
        with tempfile.TemporaryDirectory() as tmp:
            t(tmp)
    print("%d checks passed" % CHECKS)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
