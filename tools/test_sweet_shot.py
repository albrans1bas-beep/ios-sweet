#!/usr/bin/env python3
"""Tests for tools/sweet-shot.py. Runs the tool against a fake QMP
server over TCP loopback — no guest, no QEMU needed. The fake server
answers qmp_capabilities / stop / pmemsave / cont and writes the frame
itself, the way QEMU's pmemsave does, so the grab path (stop, pmemsave,
cont, resume-even-on-error) is exercised for real.

TCP loopback on purpose, not a unix socket: AF_UNIX does not exist on
Windows, where this suite has to run too (issue #9, pattern A), and the
old unix-socket server only waited for the socket file to exist before
letting a test connect — the file appears at bind(), before listen(),
so a connect in that window failed with ConnectionRefusedError and
crashed the suite. That is the host-tools flake at run 46947035663:
the last check printed was "guest is resumed after a truncated
frame", then the next test died in t(tmp) with a bare traceback.
This server binds AND listens in __init__, so it is accepting before
any test can connect, the way test_sweet_snap.py already does.
Run: python3 test_sweet_shot.py"""
import importlib.util
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))

CHECKS = 0


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def load_shot(tmp):
    """Stage sweet-shot.py and its dependencies in a temp dir and import the
    staged tool, so its HERE (where it loads qemu-sweet from) is the
    stage dir and the repo checkout is never touched."""
    stage = os.path.join(tmp, "stage")
    os.makedirs(stage)
    for name in ("sweet-shot.py", "qemu-sweet.py", "sweet_brightness.py"):
        shutil.copy(os.path.join(HERE, name), os.path.join(stage, name))
    spec = importlib.util.spec_from_file_location(
        "sweet_shot", os.path.join(stage, "sweet-shot.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, stage


class FakeQMP:
    """A minimal QMP server: greeting, then one JSON reply per command.
    pmemsave writes `size` bytes of frame to the requested filename.
    fail maps an execute name to the error dict it should return;
    close_after closes the connection right after replying to that
    command; short_by makes pmemsave write that many fewer bytes."""

    def __init__(self, tmp, frame=b"", fail=None, close_after=None,
                 short_by=0):
        # TCP loopback: works on Windows (no AF_UNIX there) and the
        # socket is listening before __enter__ returns, so no test can
        # connect before listen() the way the unix-socket version could.
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.endpoint = "tcp:127.0.0.1:%d" % self.port
        self.frame = frame
        self.fail = fail or {}
        self.close_after = close_after
        self.short_by = short_by
        self.seen = []
        self._thread = None
        self._stop = threading.Event()

    def __enter__(self):
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=10)
        try:
            self.srv.close()
        except OSError:
            pass
        return False

    def _serve(self):
        srv = self.srv
        srv.settimeout(0.5)
        try:
            while not self._stop.is_set():
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    self._handle(conn)
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass
        finally:
            srv.close()

    def _handle(self, conn):
        f = conn.makefile("rw")
        f.write(json.dumps({"QMP": {"version": {"qemu": {"micro": 0,
                        "minor": 0, "major": 11}, "package": "fake"}}})
                + "\n")
        f.flush()
        for line in f:
            try:
                cmd = json.loads(line)
            except ValueError:
                continue
            ex = cmd.get("execute")
            self.seen.append(ex)
            args = cmd.get("arguments", {})
            if ex == "pmemsave":
                want = args.get("size", len(self.frame))
                data = (self.frame * (want // max(1, len(self.frame))
                        + 1))[:want]
                if self.short_by:
                    data = data[:max(0, want - self.short_by)]
                with open(args["filename"], "wb") as fh:
                    fh.write(data)
            if ex in self.fail:
                f.write(json.dumps({"error": self.fail[ex]}) + "\n")
            else:
                f.write(json.dumps({"return": {}}) + "\n")
            f.flush()
            if self.close_after == ex:
                # Drain the client's next command first: closing a
                # socket with unread received data sends RST instead
                # of a clean EOF, so the client would see
                # ConnectionResetError rather than the EOF that a
                # real QEMU close produces.
                try:
                    conn.settimeout(2)
                    f.readline()
                except (OSError, ValueError):
                    pass
                break


def frame_bytes(panel_w=16, panel_h=2, lit_pixels=()):
    """A BGRA frame for panel_w x panel_h; lit_pixels are (x, y) pixels
    set to opaque blue (B=255), everything else black."""
    raw = bytearray(panel_w * panel_h * 4)
    for x, y in lit_pixels:
        off = (y * panel_w + x) * 4
        raw[off] = 0xFF
        raw[off + 3] = 0xFF
    return bytes(raw)


def test_parse_endpoint(tmp):
    shot, _ = load_shot(tmp)
    check("tcp endpoint",
          shot.parse_endpoint("tcp:127.0.0.1:4444") == "127.0.0.1;4444")
    check("tcp endpoint drops options",
          shot.parse_endpoint("tcp:127.0.0.1:4444,server,nowait")
          == "127.0.0.1;4444")
    check("tcp host kept",
          shot.parse_endpoint("tcp:10.0.2.2:5555") == "10.0.2.2;5555")
    check("unix endpoint drops options",
          shot.parse_endpoint("unix:/tmp/mon.sock,server,nowait")
          == "/tmp/mon.sock")
    check("bare path kept",
          shot.parse_endpoint("/tmp/mon.sock") == "/tmp/mon.sock")


def test_lit_fraction(tmp):
    shot, _ = load_shot(tmp)
    check("all black is 0.0",
          shot.lit_fraction(b"\x00" * 512) == 0.0)
    check("all white is 1.0",
          shot.lit_fraction(b"\xff" * 512) == 1.0)
    check("empty frame is 0.0", shot.lit_fraction(b"") == 0.0)
    # 64x2 frame: 512 bytes, 8 samples (every 64th byte); light one.
    raw = bytearray(512)
    raw[0] = 0xFF
    check("one of eight samples lit",
          abs(shot.lit_fraction(bytes(raw)) - 0.125) < 1e-9)
    # A lit green channel counts too, not just blue.
    raw = bytearray(512)
    raw[1] = 0xFF
    check("green channel counts as lit",
          abs(shot.lit_fraction(bytes(raw)) - 0.125) < 1e-9)
    # A dim wallpaper sets a small nonzero value in every byte. Counting
    # that as lit made a nearly black lock screen read 100 % (run
    # 47621812614) and destroyed the 20-45 % home band, so require a
    # visible brightness (channels sum >= 24, mean >= 8).
    raw = bytes([6, 5, 5, 0xFF]) * 128
    check("a dim wallpaper is not lit",
          shot.lit_fraction(raw) == 0.0)


def test_grab_happy(tmp):
    shot, _ = load_shot(tmp)
    qs = shot.load_qemu_sweet()
    qs.FB_W, qs.FB_H, qs.FB_STRIDE = 16, 2, 64
    frame = frame_bytes(16, 2, lit_pixels=[(0, 0)])
    raw_path = os.path.join(tmp, "fb.raw")
    with FakeQMP(tmp, frame=frame) as qmp:
        check("fake QMP is TCP loopback, not a unix socket",
              qmp.endpoint.startswith("tcp:127.0.0.1:"),
              qmp.endpoint)
        raw = shot.grab(qs, shot.parse_endpoint(qmp.endpoint), raw_path)
    check("grab returns the frame bytes", raw == frame)
    check("grab writes the raw file",
          open(raw_path, "rb").read() == frame)
    check("grab order is stop, pmemsave, cont",
          qmp.seen == ["qmp_capabilities", "stop", "pmemsave", "cont"],
          str(qmp.seen))


def test_grab_pmemsave_error(tmp):
    shot, _ = load_shot(tmp)
    qs = shot.load_qemu_sweet()
    qs.FB_W, qs.FB_H, qs.FB_STRIDE = 16, 2, 64
    raw_path = os.path.join(tmp, "fb.raw")
    fail = {"pmemsave": {"class": "GenericError",
                         "desc": "Could not open file"}}
    with FakeQMP(tmp, frame=frame_bytes(16, 2), fail=fail) as qmp:
        try:
            shot.grab(qs, shot.parse_endpoint(qmp.endpoint), raw_path)
            raised = None
        except RuntimeError as e:
            raised = str(e)
    check("pmemsave error raises RuntimeError",
          raised is not None and "pmemsave failed" in raised, str(raised))
    check("guest is resumed after pmemsave error",
          qmp.seen == ["qmp_capabilities", "stop", "pmemsave", "cont"],
          str(qmp.seen))


def test_grab_stop_error(tmp):
    shot, _ = load_shot(tmp)
    qs = shot.load_qemu_sweet()
    qs.FB_W, qs.FB_H, qs.FB_STRIDE = 16, 2, 64
    raw_path = os.path.join(tmp, "fb.raw")
    fail = {"stop": {"class": "GenericError", "desc": "already stopped"}}
    with FakeQMP(tmp, frame=frame_bytes(16, 2), fail=fail) as qmp:
        try:
            shot.grab(qs, shot.parse_endpoint(qmp.endpoint), raw_path)
            raised = None
        except RuntimeError as e:
            raised = str(e)
    check("stop error raises RuntimeError",
          raised is not None and "stop failed" in raised, str(raised))
    check("no cont after a failed stop",
          "cont" not in qmp.seen, str(qmp.seen))


def test_grab_truncated(tmp):
    shot, _ = load_shot(tmp)
    qs = shot.load_qemu_sweet()
    qs.FB_W, qs.FB_H, qs.FB_STRIDE = 16, 2, 64
    raw_path = os.path.join(tmp, "fb.raw")
    with FakeQMP(tmp, frame=frame_bytes(16, 2), short_by=10) as qmp:
        try:
            shot.grab(qs, shot.parse_endpoint(qmp.endpoint), raw_path)
            raised = None
        except RuntimeError as e:
            raised = str(e)
    check("truncated frame raises RuntimeError",
          raised is not None and "truncated frame" in raised, str(raised))
    check("guest is resumed after a truncated frame",
          qmp.seen == ["qmp_capabilities", "stop", "pmemsave", "cont"],
          str(qmp.seen))


def test_grab_qmp_closed(tmp):
    shot, _ = load_shot(tmp)
    qs = shot.load_qemu_sweet()
    qs.FB_W, qs.FB_H, qs.FB_STRIDE = 16, 2, 64
    raw_path = os.path.join(tmp, "fb.raw")
    with FakeQMP(tmp, frame=frame_bytes(16, 2),
                 close_after="stop") as qmp:
        try:
            shot.grab(qs, shot.parse_endpoint(qmp.endpoint), raw_path)
            raised = None
        except TimeoutError as e:
            raised = str(e)
    check("QMP closing mid-grab raises TimeoutError",
          raised is not None and "QMP closed" in raised, str(raised))


def run_cli(stage, args, cwd):
    return subprocess.run([sys.executable, "-I", "-B",
                           os.path.join(stage, "sweet-shot.py")] + args,
                          encoding='utf-8', errors='replace', cwd=cwd, capture_output=True, text=True,
                          timeout=60)


def png_size(path):
    """(width, height) from the PNG IHDR, or None if not a PNG."""
    with open(path, "rb") as fh:
        data = fh.read(33)
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    if data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def test_cli_lit(tmp):
    shot, stage = load_shot(tmp)
    outdir = os.path.join(tmp, "out")
    os.makedirs(outdir)
    # 16x2 frame, pixel (0,0) lit: 2 samples, 1 lit -> 50.0%.
    frame = frame_bytes(16, 2, lit_pixels=[(0, 0)])
    out = os.path.join(outdir, "shot.png")
    with FakeQMP(tmp, frame=frame) as qmp:
        with open(os.path.join(outdir, "mon.txt"), "w") as fh:
            fh.write(qmp.endpoint)
        r = run_cli(stage, ["--outdir", outdir, "--out", out,
                            "--panel", "16x2"], tmp)
    check("lit shot exits 0", r.returncode == 0, r.stderr)
    check("lit shot writes a PNG", png_size(out) == (16, 2),
          str(png_size(out)) if os.path.exists(out) else "no file")
    check("lit shot reports the lit fraction",
          "lit=50.0%" in r.stdout, r.stdout)
    check("raw frame removed by default",
          not os.path.exists(os.path.join(outdir, "shot.raw")))


def test_cli_keep_raw(tmp):
    shot, stage = load_shot(tmp)
    outdir = os.path.join(tmp, "out")
    os.makedirs(outdir)
    frame = frame_bytes(16, 2, lit_pixels=[(0, 0), (15, 1)])
    out = os.path.join(outdir, "shot.png")
    with FakeQMP(tmp, frame=frame) as qmp:
        with open(os.path.join(outdir, "mon.txt"), "w") as fh:
            fh.write(qmp.endpoint)
        r = run_cli(stage, ["--outdir", outdir, "--out", out,
                            "--panel", "16x2", "--keep-raw"], tmp)
    check("keep-raw exits 0", r.returncode == 0, r.stderr)
    check("keep-raw keeps the frame byte-identical",
          open(os.path.join(outdir, "shot.raw"), "rb").read() == frame)


def test_cli_blank(tmp):
    shot, stage = load_shot(tmp)
    outdir = os.path.join(tmp, "out")
    os.makedirs(outdir)
    frame = frame_bytes(16, 2)  # all black
    out = os.path.join(outdir, "shot.png")
    with FakeQMP(tmp, frame=frame) as qmp:
        with open(os.path.join(outdir, "mon.txt"), "w") as fh:
            fh.write(qmp.endpoint)
        r = run_cli(stage, ["--outdir", outdir, "--out", out,
                            "--panel", "16x2"], tmp)
        check("blank shot exits 0 without the flag", r.returncode == 0,
              r.stderr)
        check("blank shot warns on stderr",
              "frame is blank" in r.stderr, r.stderr)
        r = run_cli(stage, ["--outdir", outdir, "--out", out,
                            "--panel", "16x2", "--fail-on-blank"], tmp)
        check("blank shot exits 3 with --fail-on-blank",
              r.returncode == 3, r.stderr)
        check("blank shot still writes the PNG",
              png_size(out) == (16, 2))


def test_cli_min_lit(tmp):
    shot, stage = load_shot(tmp)
    outdir = os.path.join(tmp, "out")
    os.makedirs(outdir)
    frame = frame_bytes(16, 2, lit_pixels=[(0, 0)])  # 50.0% lit
    out = os.path.join(outdir, "shot.png")
    with FakeQMP(tmp, frame=frame) as qmp:
        with open(os.path.join(outdir, "mon.txt"), "w") as fh:
            fh.write(qmp.endpoint)
        r = run_cli(stage, ["--outdir", outdir, "--out", out,
                            "--panel", "16x2", "--min-lit", "60",
                            "--fail-on-blank"], tmp)
    check("50% lit fails a 60% bar", r.returncode == 3, r.stderr)
    with FakeQMP(tmp, frame=frame) as qmp:
        with open(os.path.join(outdir, "mon.txt"), "w") as fh:
            fh.write(qmp.endpoint)
        r = run_cli(stage, ["--outdir", outdir, "--out", out,
                            "--panel", "16x2", "--min-lit", "40",
                            "--fail-on-blank"], tmp)
    check("50% lit passes a 40% bar", r.returncode == 0, r.stderr)


def test_cli_errors(tmp):
    shot, stage = load_shot(tmp)
    outdir = os.path.join(tmp, "out")
    os.makedirs(outdir)
    out = os.path.join(outdir, "shot.png")
    # No mon.txt and no --mon: exit 1 naming the missing endpoint.
    r = run_cli(stage, ["--outdir", outdir, "--out", out,
                        "--panel", "16x2"], tmp)
    check("missing mon.txt exits 1", r.returncode == 1, r.stderr)
    check("missing mon.txt names the path",
          "no monitor endpoint" in r.stderr, r.stderr)
    # Bad --panel spelling: exit 1.
    frame = frame_bytes(16, 2, lit_pixels=[(0, 0)])
    with FakeQMP(tmp, frame=frame) as qmp:
        with open(os.path.join(outdir, "mon.txt"), "w") as fh:
            fh.write(qmp.endpoint)
        r = run_cli(stage, ["--outdir", outdir, "--out", out,
                            "--panel", "16x"], tmp)
        check("bad --panel exits 1", r.returncode == 1, r.stderr)
        check("bad --panel names the value",
              "bad --panel" in r.stderr, r.stderr)
        # --mon works with no mon.txt at all.
        os.unlink(os.path.join(outdir, "mon.txt"))
        r = run_cli(stage, ["--outdir", outdir, "--out", out,
                            "--panel", "16x2",
                            "--mon", qmp.endpoint], tmp)
        check("--mon endpoint works without mon.txt",
              r.returncode == 0, r.stderr)
    r = run_cli(stage, ["--help"], tmp)
    check("help exits 0", r.returncode == 0, r.stderr)
    check("help names --fail-on-blank", "--fail-on-blank" in r.stdout,
          r.stdout)


def main():
    tests = [test_parse_endpoint, test_lit_fraction, test_grab_happy,
             test_grab_pmemsave_error, test_grab_stop_error,
             test_grab_truncated, test_grab_qmp_closed, test_cli_lit,
             test_cli_keep_raw, test_cli_blank, test_cli_min_lit,
             test_cli_errors]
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
