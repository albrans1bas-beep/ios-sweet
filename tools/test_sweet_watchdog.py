#!/usr/bin/env python3
"""Tests for tools/sweet-watchdog.py. Runs the tool against fake run
dirs — no guest, no QEMU needed. The watched-file selection
(newest_mtime) is checked in-process first, then the CLI end to end
as a subprocess, including the --kill path against a real Python
sleeper process standing in for QEMU, so a SIGTERM that never lands
would fail the suite. The sleeper is a Python one-liner, not `sleep`,
so the suite is not Linux-only. Run:
python3 test_sweet_watchdog.py"""
import contextlib
import importlib.util
import io
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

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


def load_watchdog(tmp):
    """Stage sweet-watchdog.py in a temp dir and import it, so the
    suite never touches the repo checkout."""
    stage = os.path.join(tmp, "stage")
    os.makedirs(stage)
    shutil.copy(os.path.join(HERE, "sweet-watchdog.py"),
                os.path.join(stage, "sweet-watchdog.py"))
    spec = importlib.util.spec_from_file_location(
        "sweet_watchdog", os.path.join(stage, "sweet-watchdog.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, stage


def touch(path, age=0):
    with open(path, "w") as f:
        f.write("x\n")
    if age:
        old = time.time() - age
        os.utime(path, (old, old))


def run_cli(stage, args, tmp):
    return subprocess.run(
        [sys.executable, os.path.join(stage, "sweet-watchdog.py")] + args,
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)


def sleeper_proc():
    """A stand-in QEMU: a Python process that sleeps, so the suite
    works on Windows too — no `sleep` binary, no POSIX-only test."""
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"])


def killed_by_sigterm(proc):
    """True when proc died from the SIGTERM we sent: -SIGTERM on
    POSIX, exit code 15 on Windows — os.kill(pid, SIGTERM) there
    calls TerminateProcess with the signal number as the exit code
    (CPython issue 31863: os.kill gives 15, proc.terminate() gives
    1). The old check expected 1, which would have failed every
    Windows run; both 1 and 15 count, 0 means it exited cleanly."""
    if sys.platform == "win32":
        return proc.returncode in (1, 15)
    return proc.returncode == -signal.SIGTERM


class _FakeProc:
    def __init__(self, returncode):
        self.returncode = returncode


def test_killed_by_sigterm_win32(tmp):
    # The win32 branch never runs on Linux CI, so pin it here by
    # faking the platform: 15 is what os.kill(pid, SIGTERM) gives
    # (TerminateProcess exit code = the signal number), 1 is what
    # proc.terminate() gives, 0/None mean it was never killed.
    real_platform = sys.platform
    try:
        sys.platform = "win32"
        check("win32: os.kill SIGTERM exit 15 counts as killed",
              killed_by_sigterm(_FakeProc(15)))
        check("win32: terminate() exit 1 counts as killed",
              killed_by_sigterm(_FakeProc(1)))
        check("win32: clean exit 0 does not count as killed",
              not killed_by_sigterm(_FakeProc(0)))
        check("win32: still-running (None) does not count as killed",
              not killed_by_sigterm(_FakeProc(None)))
    finally:
        sys.platform = real_platform


def test_newest_mtime(tmp):
    mod, _ = load_watchdog(tmp)
    rundir = os.path.join(tmp, "run")
    os.makedirs(rundir)
    check("empty rundir has no newest mtime",
          mod.newest_mtime(rundir) is None)
    touch(os.path.join(rundir, "result.json"))
    touch(os.path.join(rundir, "notes.txt"))
    check("non-watched files are ignored",
          mod.newest_mtime(rundir) is None)
    # Each watched name on its own counts.
    for name in ("serial.txt", "qemu.log", "metrics.json", "mon.txt"):
        d = os.path.join(tmp, "run-" + name)
        os.makedirs(d)
        touch(os.path.join(d, name))
        check("%s is watched" % name,
              mod.newest_mtime(d) is not None)
    # Framebuffer dumps: the fb- prefix and the image extensions.
    for name in ("fb-1.png", "fb.png", "shot.ppm", "frame.png"):
        d = os.path.join(tmp, "run-" + name)
        os.makedirs(d)
        touch(os.path.join(d, name))
        check("%s is watched" % name,
              mod.newest_mtime(d) is not None)
    check("fb- prefix watches any suffix",
          mod.newest_mtime(
              os.path.join(tmp, "run-fb-1.png")) is not None)
    # A directory named like a watched file is not a file.
    d = os.path.join(tmp, "run-dir")
    os.makedirs(os.path.join(d, "serial.txt"))
    check("a directory named serial.txt is ignored",
          mod.newest_mtime(d) is None)
    # Newest wins, and it is the newest mtime, not the first file.
    now = time.time()
    touch(os.path.join(rundir, "serial.txt"), age=100)
    touch(os.path.join(rundir, "qemu.log"), age=10)
    newest = mod.newest_mtime(rundir)
    check("newest mtime is the newest file",
          newest is not None and abs(newest - (now - 10)) < 2,
          "newest=%r" % (newest,))
    touch(os.path.join(rundir, "fb-2.png"), age=1)
    newest = mod.newest_mtime(rundir)
    check("a newer framebuffer dump takes over",
          newest is not None and abs(newest - (now - 1)) < 2,
          "newest=%r" % (newest,))


def test_cli_progressing_and_hung(tmp):
    _, stage = load_watchdog(tmp)
    rundir = os.path.join(tmp, "run")
    os.makedirs(rundir)
    touch(os.path.join(rundir, "serial.txt"), age=2)
    r = run_cli(stage, ["--rundir", rundir, "--timeout", "10"], tmp)
    check("fresh output exits 0", r.returncode == 0, r.stdout + r.stderr)
    check("fresh output says progressing",
          "progressing" in r.stdout, r.stdout)
    check("fresh output reports the idle seconds",
          any("%ds ago" % n in r.stdout for n in (1, 2, 3)), r.stdout)
    touch(os.path.join(rundir, "serial.txt"), age=20)
    r = run_cli(stage, ["--rundir", rundir, "--timeout", "10"], tmp)
    check("stale output exits 1", r.returncode == 1, r.stdout + r.stderr)
    check("stale output says HUNG", "HUNG" in r.stdout, r.stdout)
    check("stale output names the timeout",
          "timeout 10s" in r.stdout, r.stdout)


def test_cli_no_progress_files(tmp):
    _, stage = load_watchdog(tmp)
    rundir = os.path.join(tmp, "run")
    os.makedirs(rundir)
    touch(os.path.join(rundir, "result.json"), age=500)
    r = run_cli(stage, ["--rundir", rundir, "--timeout", "10"], tmp)
    check("no progress files exits 2", r.returncode == 2,
          r.stdout + r.stderr)
    check("no progress files says so",
          "no progress files" in r.stdout, r.stdout)
    r = run_cli(stage, ["--rundir", os.path.join(tmp, "missing"),
                        "--timeout", "10"], tmp)
    check("missing rundir exits 2", r.returncode == 2,
          r.stdout + r.stderr)
    check("missing rundir names the path",
          "rundir not found" in r.stderr, r.stderr)


def test_cli_kill(tmp):
    _, stage = load_watchdog(tmp)
    rundir = os.path.join(tmp, "run")
    os.makedirs(rundir)
    touch(os.path.join(rundir, "serial.txt"), age=20)
    # --kill without --pid: hung, but nothing is killed.
    r = run_cli(stage, ["--rundir", rundir, "--timeout", "10",
                        "--kill"], tmp)
    check("hung --kill without --pid exits 1",
          r.returncode == 1, r.stdout + r.stderr)
    check("--kill without --pid says so",
          "--kill needs --pid" in r.stderr, r.stderr)
    # --kill with a live pid: the stand-in QEMU actually dies.
    victim = sleeper_proc()
    try:
        r = run_cli(stage, ["--rundir", rundir, "--timeout", "10",
                            "--kill", "--pid", str(victim.pid)], tmp)
        check("hung --kill exits 1", r.returncode == 1,
              r.stdout + r.stderr)
        check("--kill reports the SIGTERM",
              "sent SIGTERM to pid %d" % victim.pid in r.stdout, r.stdout)
        try:
            victim.wait(timeout=10)
        except subprocess.TimeoutExpired:
            check("SIGTERM actually kills the process", False,
                  "sleeper %d still alive" % victim.pid)
            victim.kill()
            return
        check("SIGTERM actually kills the process",
              killed_by_sigterm(victim),
              "returncode=%r" % (victim.returncode,))
    finally:
        if victim.poll() is None:
            victim.kill()
    # --kill with an already-dead pid: reported, not a crash.
    gone = sleeper_proc()
    gone.kill()
    gone.wait()
    r = run_cli(stage, ["--rundir", rundir, "--timeout", "10",
                        "--kill", "--pid", str(gone.pid)], tmp)
    check("hung --kill on a gone pid exits 1",
          r.returncode == 1, r.stdout + r.stderr)
    check("gone pid is reported as already gone",
          "already gone" in r.stdout, r.stdout)
    # Progressing + --kill: the process must survive.
    touch(os.path.join(rundir, "serial.txt"), age=1)
    alive = sleeper_proc()
    try:
        r = run_cli(stage, ["--rundir", rundir, "--timeout", "10",
                            "--kill", "--pid", str(alive.pid)], tmp)
        check("progressing --kill exits 0",
              r.returncode == 0, r.stdout + r.stderr)
        check("progressing --kill does not kill",
              alive.poll() is None)
    finally:
        if alive.poll() is None:
            alive.kill()
            alive.wait()


def test_cli_kill_gone_pid_windows(tmp):
    # The windows-latest runs at d12cc8c5 and f369b1cb both went red
    # on "gone pid is reported as already gone": on Windows,
    # os.kill(dead_pid, SIGTERM) raises PermissionError
    # (TerminateProcess on a dead process is ERROR_ACCESS_DENIED),
    # not ProcessLookupError, so the tool printed "no permission"
    # for a pid that was simply gone. Linux CI never sees this —
    # kill() there raises ESRCH — so pin the Windows path here by
    # faking os.kill with Windows semantics and calling main()
    # in-process against a hung rundir.
    #
    # The first fix (032c3663) re-probed with os.kill(pid, 0), but
    # the runs at 032c3663 / 06f31421 went red on the same check:
    # a terminated process whose handle the parent still holds (the
    # suite's sleeper after kill() + wait(), or the runner's Popen
    # for QEMU) still answers to OpenProcess, so the signal-0 probe
    # says "live" for a dead pid. The exit-code query is the only
    # discriminator, so fake that too: kill(pid, 0) succeeds for
    # both pids here, and _pid_exited_windows answers from the exit
    # code.
    mod, _ = load_watchdog(tmp)
    rundir = os.path.join(tmp, "run")
    os.makedirs(rundir)
    touch(os.path.join(rundir, "serial.txt"), age=20)
    gone_pid, live_pid, unknown_pid = 999991, 999992, 999993

    def fake_kill(pid, sig):
        if sig == 0:
            # Dead-but-held: OpenProcess still succeeds, so the
            # signal-0 probe says "live" for every pid.
            return None
        # Windows SIGTERM on either pid is refused; the difference
        # is only what the exit-code query says afterwards.
        raise PermissionError(13, "Access is denied")

    def fake_exited(pid):
        if pid == gone_pid:
            return True
        if pid == live_pid:
            return False
        return None  # the query itself is unavailable

    def run_main(pid):
        out, err = io.StringIO(), io.StringIO()
        argv = ["sweet-watchdog.py", "--rundir", rundir,
                "--timeout", "10", "--kill", "--pid", str(pid)]
        real_argv, real_kill = sys.argv, os.kill
        real_platform = sys.platform
        # The pre-fix tool has no _pid_exited_windows at all; leave
        # it absent there so the check fails cleanly on the old
        # code instead of crashing the suite in setup.
        real_exited = getattr(mod, "_pid_exited_windows", None)
        try:
            sys.argv, os.kill = argv, fake_kill
            sys.platform = "win32"
            if real_exited is not None:
                mod._pid_exited_windows = fake_exited
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                rc = mod.main()
        finally:
            sys.argv, os.kill = real_argv, real_kill
            sys.platform = real_platform
            if real_exited is not None:
                mod._pid_exited_windows = real_exited
        return rc, out.getvalue(), err.getvalue()

    rc, out, err = run_main(gone_pid)
    check("windows: dead-but-held pid is reported already gone",
          "already gone" in out, out + err)
    check("windows: dead-but-held pid --kill still exits 1",
          rc == 1, "rc=%r %s" % (rc, out + err))
    rc, out, err = run_main(live_pid)
    check("windows: live pid SIGTERM-denied says no permission",
          "no permission" in err, out + err)
    check("windows: live pid --kill still exits 1",
          rc == 1, "rc=%r %s" % (rc, out + err))
    rc, out, err = run_main(unknown_pid)
    check("windows: unanswerable exit-code query falls back to the probe",
          "no permission" in err, out + err)
    check("windows: unanswerable query --kill still exits 1",
          rc == 1, "rc=%r %s" % (rc, out + err))


def main():
    tests = [test_newest_mtime, test_cli_progressing_and_hung,
             test_cli_no_progress_files, test_cli_kill,
             test_cli_kill_gone_pid_windows,
             test_killed_by_sigterm_win32]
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
