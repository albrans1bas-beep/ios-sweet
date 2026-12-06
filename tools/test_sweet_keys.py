#!/usr/bin/env python3
"""Tests for tools/sweet-keys.py. Runs the tool against a fake QMP
server over TCP loopback — no guest, no QEMU needed. The key mapping
(KEYMAP/TYPEMAP) and the press/type_text logic are checked against a
fake Touch first, then the CLI end to end as a subprocess, so the real
send-key frames (qcodes + hold-time) are verified against the fake
server.

TCP loopback on purpose, not a unix socket (issue #9, pattern A, the
way test_sweet_shot.py already does it): AF_UNIX does not exist on
Windows, and the old server waited for the socket file to exist before
letting a test connect — on Windows no socket file ever appears, so
__enter__ raised before the first check and the suite died as a bare
EXIT1, which is the test_sweet_keys::EXIT1 baseline entry. This server
binds AND listens in __init__, so it is accepting before any test can
connect. Run: python3 test_sweet_keys.py"""
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import redirect_stdout
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))

CHECKS = 0


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def load_keys(tmp):
    """Stage sweet-keys.py + sweet-input.py + qemu-sweet.py in a temp
    dir and import the staged tool, so its HERE (where it loads
    sweet-input from) is the stage dir and the repo checkout is never
    touched."""
    stage = os.path.join(tmp, "stage")
    os.makedirs(stage)
    for name in ("sweet-keys.py", "sweet-input.py", "qemu-sweet.py"):
        shutil.copy(os.path.join(HERE, name), os.path.join(stage, name))
    spec = importlib.util.spec_from_file_location(
        "sweet_keys", os.path.join(stage, "sweet-keys.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, stage


class FakeTouch:
    """A Touch stand-in: records every send-key call instead of
    talking QMP. fail maps an execute name to the error dict it
    should return."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}
        self.sess = (None, self._call)

    def _call(self, execute, **args):
        self.calls.append((execute, args))
        if execute in self.fail:
            return {"error": self.fail[execute]}
        return {"return": {}}


def qcodes_of(call):
    """['shift', 'a'] for one recorded send-key call."""
    return [k["data"] for k in call[1]["keys"]]


def test_resolve_key(tmp):
    keys, _ = load_keys(tmp)
    touch = FakeTouch()
    k = keys.Keys(touch)
    check("lowercase letter maps to itself",
          k.resolve_key("a") == ("a", False))
    check("capital letter maps to shift+lowercase",
          k.resolve_key("A") == ("a", True))
    check("digit maps to itself", k.resolve_key("5") == ("5", False))
    check("bang maps to shift+1", k.resolve_key("!") == ("1", True))
    check("question maps to shift+slash",
          k.resolve_key("?") == ("slash", True))
    check("tilde maps to shift+grave",
          k.resolve_key("~") == ("grave_accent", True))
    check("plus maps to shift+equal",
          k.resolve_key("+") == ("equal", True))
    check("space maps to QEMU's spc qcode",
          k.resolve_key(" ") == ("spc", False))
    check("ret is a friendly name", k.resolve_key("ret") == ("ret", False))
    check("enter is an alias for ret",
          k.resolve_key("enter") == ("ret", False))
    check("esc is a friendly name", k.resolve_key("esc") == ("esc", False))
    check("f5 is a friendly name", k.resolve_key("f5") == ("f5", False))
    check("delete is a friendly name",
          k.resolve_key("delete") == ("delete", False))
    check("del is an alias for delete",
          k.resolve_key("del") == ("delete", False))
    check("unknown name resolves to None",
          k.resolve_key("foobar") == (None, False))


def test_press(tmp):
    keys, _ = load_keys(tmp)
    touch = FakeTouch()
    k = keys.Keys(touch)
    with redirect_stdout(io.StringIO()):
        k.press("a")
    check("one key is one send-key call", len(touch.calls) == 1)
    check("send-key names the qcode",
          touch.calls[0][0] == "send-key"
          and qcodes_of(touch.calls[0]) == ["a"], str(touch.calls))
    check("send-key holds the key 100 ms",
          touch.calls[0][1].get("hold-time") == 100, str(touch.calls))
    with redirect_stdout(io.StringIO()):
        k.press("A")
    check("capital holds shift with the letter",
          qcodes_of(touch.calls[1]) == ["shift", "a"], str(touch.calls))
    with redirect_stdout(io.StringIO()):
        k.press("!")
    check("bang holds shift with 1",
          qcodes_of(touch.calls[2]) == ["shift", "1"], str(touch.calls))
    with redirect_stdout(io.StringIO()):
        k.press("ret")
    check("ret sends the ret qcode",
          qcodes_of(touch.calls[3]) == ["ret"], str(touch.calls))
    with redirect_stdout(io.StringIO()):
        k.press("ctrl+c")
    check("combo is one send-key call, not two",
          len(touch.calls) == 5, str(len(touch.calls)))
    check("combo holds ctrl with c",
          qcodes_of(touch.calls[4]) == ["ctrl", "c"], str(touch.calls))
    with redirect_stdout(io.StringIO()):
        k.press("shift+a")
    check("shift+a does not send shift twice",
          qcodes_of(touch.calls[5]) == ["shift", "a"], str(touch.calls))
    with redirect_stdout(io.StringIO()):
        k.press("+")
    check("plus is a key itself, not a combo split",
          qcodes_of(touch.calls[6]) == ["shift", "equal"],
          str(touch.calls))
    try:
        with redirect_stdout(io.StringIO()):
            k.press("foobar")
        raised = None
    except SystemExit as e:
        raised = str(e)
    check("unknown key exits naming the key",
          raised is not None and "unknown key: foobar" in raised,
          str(raised))


def test_type_text(tmp):
    keys, _ = load_keys(tmp)
    touch = FakeTouch()
    k = keys.Keys(touch)
    buf = io.StringIO()
    with redirect_stdout(buf):
        k.type_text("Hi!")
    check("one send-key per character", len(touch.calls) == 3,
          str(len(touch.calls)))
    check("capital H holds shift",
          qcodes_of(touch.calls[0]) == ["shift", "h"], str(touch.calls))
    check("lowercase i sends bare",
          qcodes_of(touch.calls[1]) == ["i"], str(touch.calls))
    check("bang holds shift with 1",
          qcodes_of(touch.calls[2]) == ["shift", "1"], str(touch.calls))
    check("type_text reports the count",
          "typed 3 characters" in buf.getvalue(), buf.getvalue())
    touch = FakeTouch()
    k = keys.Keys(touch)
    with redirect_stdout(io.StringIO()):
        k.type_text("a b")
    check("space types as QEMU's spc qcode",
          qcodes_of(touch.calls[1]) == ["spc"], str(touch.calls))
    try:
        with redirect_stdout(io.StringIO()):
            k.type_text("caf\u20ac")
        raised = None
    except SystemExit as e:
        raised = str(e)
    check("untypable character exits naming it",
          raised is not None and "cannot type character" in raised,
          str(raised))


def test_send_error(tmp):
    keys, _ = load_keys(tmp)
    fail = {"send-key": {"class": "GenericError",
                         "desc": "Device not found"}}
    touch = FakeTouch(fail=fail)
    k = keys.Keys(touch)
    try:
        with redirect_stdout(io.StringIO()):
            k.press("a")
        raised = None
    except SystemExit as e:
        raised = str(e)
    check("send-key error exits naming the call",
          raised is not None and "send-key ['a']" in raised, str(raised))


class FakeQMP:
    """A minimal QMP server: greeting, then one JSON reply per command.
    Records every execute name and its arguments. fail maps an execute
    name to the error dict it should return."""

    def __init__(self, tmp, fail=None):
        # TCP loopback: works on Windows (no AF_UNIX there) and the
        # socket is listening before __enter__ returns, so no test can
        # connect before listen() the way the unix-socket version could.
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.endpoint = "tcp:127.0.0.1:%d" % self.port
        self.fail = fail or {}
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
            self.seen.append((ex, cmd.get("arguments", {})))
            if ex in self.fail:
                f.write(json.dumps({"error": self.fail[ex]}) + "\n")
            else:
                f.write(json.dumps({"return": {}}) + "\n")
            f.flush()


def run_cli(stage, args, cwd, stdin=None):
    return subprocess.run([sys.executable,
                           os.path.join(stage, "sweet-keys.py")] + args,
                          encoding='utf-8', errors='replace', cwd=cwd, capture_output=True, text=True,
                          timeout=60, input=stdin)


def cli_qcodes(qmp):
    return [[k["data"] for k in args["keys"]]
            for ex, args in qmp.seen if ex == "send-key"]


def test_cli_type(tmp):
    keys, stage = load_keys(tmp)
    with FakeQMP(tmp) as qmp:
        r = run_cli(stage, ["--mon", qmp.endpoint, "--type", "Hi"], tmp)
    check("--type exits 0", r.returncode == 0, r.stderr)
    check("--type reports the count", "typed 2 characters" in r.stdout,
          r.stdout)
    check("--type sends one send-key per character",
          cli_qcodes(qmp) == [["shift", "h"], ["i"]],
          str(cli_qcodes(qmp)))
    check("every send-key holds 100 ms",
          all(args.get("hold-time") == 100
              for ex, args in qmp.seen if ex == "send-key"),
          str(qmp.seen))


def test_cli_stdin(tmp):
    keys, stage = load_keys(tmp)
    with FakeQMP(tmp) as qmp:
        r = run_cli(stage, ["--mon", qmp.endpoint, "--stdin"], tmp,
                    stdin="ret\nctrl+c\n")
    check("--stdin exits 0", r.returncode == 0, r.stderr)
    check("--stdin sends one line per send-key",
          cli_qcodes(qmp) == [["ret"], ["ctrl", "c"]],
          str(cli_qcodes(qmp)))
    check("--stdin reports each key",
          "key ret -> ret" in r.stdout and "key ctrl+c -> ctrl+c" in r.stdout,
          r.stdout)


def test_cli_keys(tmp):
    keys, stage = load_keys(tmp)
    with FakeQMP(tmp) as qmp:
        r = run_cli(stage, ["--mon", qmp.endpoint,
                            "a", "ret", "delete"], tmp)
    check("positional keys exit 0", r.returncode == 0, r.stderr)
    check("positional keys send in order",
          cli_qcodes(qmp) == [["a"], ["ret"], ["delete"]],
          str(cli_qcodes(qmp)))


def test_smoke_keyboard_trace(tmp):
    root = Path(HERE).parent
    workflow = (root / ".github/workflows/rootfs.yml").read_text(encoding="utf-8")
    patch = (root / "xnu/patches/0100-sweet-virtio-keyboard-hid.patch").read_text(
        encoding="utf-8")
    _, stage = load_keys(tmp)
    with FakeQMP(tmp) as qmp:
        for line in workflow.split(" --out qemu-out/safari.png", 1)[0].splitlines():
            if not line.lstrip().startswith("python3 tools/sweet-keys.py "):
                continue
            args = shlex.split(line)[2:]
            if args[-2:] == ["||", "true"]:
                args = args[:-2]
            args[args.index("$MON")] = qmp.endpoint
            result = run_cli(stage, args, tmp)
            check("workflow key command succeeds", result.returncode == 0, result.stderr)

    chords = cli_qcodes(qmp)
    expected = ([["meta_l", "spc"], ["shift", "s"]] + [[ch] for ch in "afari"]
                + [["ret"], ["meta_l", "l"]] + [[ch] for ch in "example"]
                + [["dot"], ["c"], ["o"], ["m"], ["ret"]])
    check("Spotlight and Safari drive reaches URL Return", chords == expected, str(chords))

    # Each qcode in a QMP chord generates a press and a release in the guest.
    transitions = 2 * sum(len(chord) for chord in chords)
    limit = re.search(r"if \(logged < (\d+)\) \{\s*\+\s*logged\+\+;", patch)
    check("guest trace covers every transition through URL Return",
          limit and transitions <= int(limit[1]),
          f"{transitions} transitions, limit {limit[1] if limit else 'missing'}")


def test_cli_errors(tmp):
    keys, stage = load_keys(tmp)
    with FakeQMP(tmp) as qmp:
        r = run_cli(stage, ["--mon", qmp.endpoint, "foobar"], tmp)
        check("unknown key exits 1", r.returncode == 1, r.stderr)
        check("unknown key names the key",
              "unknown key: foobar" in r.stderr, r.stderr)
        r = run_cli(stage, ["--mon", qmp.endpoint,
                            "--type", "caf\u20ac"], tmp)
        check("untypable character exits 1", r.returncode == 1, r.stderr)
        check("untypable character names the problem",
              "cannot type character" in r.stderr, r.stderr)
    # No --mon and no mon.txt: exit 1 naming the missing endpoint file.
    r = run_cli(stage, ["--outdir", os.path.join(tmp, "out"),
                        "--type", "a"], tmp)
    check("missing mon.txt exits 1", r.returncode == 1, r.stderr)
    check("missing mon.txt names the path",
          "mon.txt" in r.stderr, r.stderr)
    # No action at all: argparse exits 2.
    r = run_cli(stage, [], tmp)
    check("no action exits 2", r.returncode == 2, r.stderr)
    r = run_cli(stage, ["--help"], tmp)
    check("help exits 0", r.returncode == 0, r.stderr)
    check("help names --type", "--type" in r.stdout, r.stdout)


def test_no_af_unix(tmp):
    # Regression check for the Windows EXIT1 (issue #9): the fake QMP
    # server used to bind AF_UNIX and wait for the socket file, which
    # never appears on Windows, so the suite died before the first
    # check. The server is TCP loopback now. The needle is built from
    # parts so this check does not trip on its own source, and the
    # check name stays free of it for the same reason.
    needle = "socket." + "AF_UNIX"
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    check("fake QMP server is TCP loopback, not a unix socket",
          needle not in src)


def main():
    tests = [test_resolve_key, test_press, test_type_text,
             test_send_error, test_cli_type, test_cli_stdin,
             test_cli_keys, test_smoke_keyboard_trace, test_cli_errors, test_no_af_unix]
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
