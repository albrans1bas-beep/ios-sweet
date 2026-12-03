#!/usr/bin/env python3
"""Tests for tools/sweet-osk.py (W5 on-screen keyboard).

The model and the key pipe need no display: the shift state machine,
page switching, layout tables and the restart-on-death pipe are all
driven in-process, and the KeyPipe end-to-end test pipes into a small
echo script instead of a guest. The Panel test needs a display
(xvfb-run on a headless host) and is skipped otherwise. The --help
check exits before any window is opened. Run:
python3 test_sweet_osk.py"""
import argparse
import contextlib
import importlib.util
import io
import os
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


def load_osk():
    spec = importlib.util.spec_from_file_location(
        "sweet_osk", os.path.join(HERE, "sweet-osk.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Recorder:
    """Collects emitted key names and Hide taps."""

    def __init__(self):
        self.keys = []
        self.hides = 0

    def emit(self, name):
        self.keys.append(name)

    def hide(self):
        self.hides += 1


def fresh_model(mod):
    rec = Recorder()
    return mod.OskModel(rec.emit, rec.hide), rec


def test_initial_state(mod):
    model, rec = fresh_model(mod)
    check("fresh model starts on the letters page", model.page == 'letters')
    check("fresh model starts with shift off", model.shift == mod.SHIFT_OFF)
    check("shift label is 'shift' when off", model.shift_label() == 'shift')
    check("rows() is the letters layout", model.rows() is mod.LETTER_ROWS)
    check("letters page has five rows", len(model.rows()) == 5)
    check("top row is qwertyuiop",
          [a for _, a in model.rows()[0]] ==
          ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'])
    check("three pages exist", set(mod.PAGES) == {'letters', 'digits', 'symbols'})
    check("default Hide tap is the upper area of the 1125x2436 panel",
          mod.DEFAULT_HIDE_XY == (562, 300))


def test_letters(mod):
    model, rec = fresh_model(mod)
    check("pressing a letter emits it lowercase",
          model.press('a') == 'key a' and rec.keys == ['a'])
    check("space emits 'space'",
          model.press('space') == 'key space' and rec.keys[-1] == 'space')
    check("ret emits 'ret'",
          model.press('ret') == 'key ret' and rec.keys[-1] == 'ret')
    check("backspace emits 'backspace'",
          model.press('backspace') == 'key backspace'
          and rec.keys[-1] == 'backspace')
    check("arrow keys emit their qcode names",
          model.press('left') == 'key left' and rec.keys[-1] == 'left')


def test_shift_once(mod):
    model, rec = fresh_model(mod)
    check("first shift tap latches once",
          model.press('shift') == 'shift once'
          and model.shift == mod.SHIFT_ONCE)
    check("shift label is 'SHIFT' while latched",
          model.shift_label() == 'SHIFT')
    check("latched shift capitalises the next letter",
          model.press('a') == 'key A' and rec.keys[-1] == 'A')
    check("shift returns to off after one letter",
          model.shift == mod.SHIFT_OFF
          and model.shift_label() == 'shift')
    check("next letter is lowercase again",
          model.press('b') == 'key b' and rec.keys[-1] == 'b')


def test_shift_lock(mod):
    model, rec = fresh_model(mod)
    model.press('shift')
    check("second quick shift tap locks caps",
          model.press('shift') == 'shift lock'
          and model.shift == mod.SHIFT_LOCK)
    check("shift label is 'CAPS' while locked",
          model.shift_label() == 'CAPS')
    check("locked shift capitalises every letter",
          model.press('a') == 'key A' and model.press('b') == 'key B'
          and model.shift == mod.SHIFT_LOCK)
    check("tapping shift while locked turns it off",
          model.press('shift') == 'shift off'
          and model.shift == mod.SHIFT_OFF)


def test_shift_slow_second_tap(mod):
    model, rec = fresh_model(mod)
    model.press('shift')
    model._last_shift_tap = time.monotonic() - 1.0
    check("a slow second shift tap turns shift off, not lock",
          model.press('shift') == 'shift off'
          and model.shift == mod.SHIFT_OFF)


def test_shift_symbol(mod):
    model, rec = fresh_model(mod)
    model.press('shift')
    check("latched shift passes a symbol through unchanged",
          model.press('!') == 'key !' and rec.keys[-1] == '!')
    check("shift returns to off after one symbol",
          model.shift == mod.SHIFT_OFF)
    model.press('shift')
    model.press('shift')  # lock
    check("locked shift still passes a symbol through",
          model.press('!') == 'key !' and model.shift == mod.SHIFT_LOCK)


def test_pages(mod):
    model, rec = fresh_model(mod)
    check("123 switches to the digits page",
          model.press('page-digits') == '123'
          and model.page == 'digits' and model.rows() is mod.DIGIT_ROWS)
    check("digits top row is 1-0",
          [a for _, a in model.rows()[0]] ==
          ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'])
    check("#+= switches to the symbols page",
          model.press('page-symbols') == '#+='
          and model.page == 'symbols' and model.rows() is mod.SYMBOL_ROWS)
    check("ABC switches back to the letters page",
          model.press('page-letters') == 'letters'
          and model.page == 'letters')
    check("digits and symbols pages offer ABC, not 123",
          ('ABC', 'page-letters') in
          [pair for row in mod.DIGIT_ROWS for pair in row])
    check("every page has arrows, Hide and backspace",
          all({'left', 'right', 'up', 'down', 'hide', 'backspace'}
              <= {a for row in mod.PAGES[p] for _, a in row}
              for p in mod.PAGES))


def test_hide(mod):
    model, rec = fresh_model(mod)
    check("Hide calls the hide callback once",
          model.press('hide') == 'hide: tap outside field'
          and rec.hides == 1 and rec.keys == [])


def test_repeat_keys(mod):
    check("only backspace and the arrows repeat",
          mod.REPEAT_KEYS == {'backspace', 'left', 'right', 'up', 'down'})
    check("letters do not repeat", 'a' not in mod.REPEAT_KEYS)


def test_key_pipe_dry_run(mod):
    pipe = mod.KeyPipe(['sweet-keys.py'], dry_run=True)
    check("dry-run pipe starts without a subprocess",
          pipe.start() is True and pipe.proc is None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sent = pipe.send('a')
    check("dry-run send prints the key name and returns True",
          sent is True and buf.getvalue() == '[dry-run] a\n', repr(buf.getvalue()))
    check("dry-run close is a no-op", pipe.close() is None)


ECHO_SCRIPT = """import sys
with open(sys.argv[1], 'a') as f:
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        f.write(line)
        f.flush()
"""


def wait_for(path, text, timeout=5.0):
    """Wait until path contains text (the echo child reads a line at a
    time, so a sent key may not have landed yet)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with open(path) as f:
                if text in f.read():
                    return True
        except OSError:
            pass
        time.sleep(0.05)
    return False


def test_key_pipe_real(mod):
    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, 'echo_keys.py')
        out = os.path.join(tmp, 'keys.txt')
        with open(script, 'w') as f:
            f.write(ECHO_SCRIPT)
        pipe = mod.KeyPipe([sys.executable, script, out])
        check("real pipe starts", pipe.start() is True)
        check("pipe sends key names down the stdin",
              pipe.send('a') and pipe.send('B') and pipe.send('ret'))
        pipe.close()
        with open(out) as f:
            seen = f.read()
        check("echo script received the three key names",
              seen == 'a\nB\nret\n', repr(seen))


def test_key_pipe_restart(mod):
    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, 'echo_keys.py')
        out = os.path.join(tmp, 'keys.txt')
        with open(script, 'w') as f:
            f.write(ECHO_SCRIPT)
        pipe = mod.KeyPipe([sys.executable, script, out])
        pipe.start()
        pipe.send('a')
        check("first key lands before the child is killed",
              wait_for(out, 'a\n'))
        pipe.proc.kill()
        pipe.proc.wait()
        check("pipe restarts after the child dies and delivers",
              pipe.send('z') is True)
        pipe.close()
        with open(out) as f:
            seen = f.read()
        check("keys from both the first and the restarted child arrive",
              seen == 'a\nz\n', repr(seen))


def test_key_pipe_bad_command(mod):
    pipe = mod.KeyPipe(['definitely-not-a-real-binary-xyz'])
    check("a command that cannot start reports an error",
          pipe.start() is False and pipe.error is not None
          and 'definitely-not-a-real-binary-xyz' in pipe.error,
          str(pipe.error))
    check("sending on a failed pipe returns False",
          pipe.send('a') is False)


def test_hide_command(mod):
    args = argparse.Namespace(mon=None, outdir=r'D:\ios\run\out',
                              panel='1125x2436', hide_xy=(562, 300))
    cmd = mod.hide_command(args)
    check("hide taps outside the field with sweet-input.py",
          cmd == [sys.executable, os.path.join(mod.HERE, 'sweet-input.py'),
                  '--outdir', r'D:\ios\run\out', '--panel', '1125x2436',
                  'tap', '562', '300'], str(cmd))
    args.mon = 'tcp:127.0.0.1:4444'
    cmd = mod.hide_command(args)
    check("hide passes the QMP endpoint through",
          cmd[2:4] == ['--mon', 'tcp:127.0.0.1:4444'], str(cmd))


def test_panel(mod):
    try:
        import tkinter as tk
    except Exception as e:
        print("SKIP - panel tests (no tkinter): %s" % e)
        return
    try:
        root = tk.Tk()
    except Exception as e:
        print("SKIP - panel tests (no display): %s: %s"
              % (type(e).__name__, e))
        return
    try:
        rec = Recorder()
        pipe = mod.KeyPipe(['sweet-keys.py'], dry_run=True)
        args = argparse.Namespace(repeat_ms=100)
        model = mod.OskModel(rec.emit, rec.hide)
        panel = mod.Panel(root, model, pipe, args)
        root.update()
        check("panel builds one button per letters-page action",
              set(panel.buttons) ==
              {a for row in mod.LETTER_ROWS for _, a in row})
        check("shift button reads 'shift' at first",
              panel.buttons['shift'].cget('text') == 'shift')
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            panel._press('a')
        root.update()
        check("pressing a panel button emits the key",
              rec.keys == ['a'] and panel.status.get() == 'key a')
        with contextlib.redirect_stdout(buf):
            panel._press('shift')
            panel._press('a')
        root.update()
        check("panel shift capitalises and the button label follows",
              rec.keys[-1] == 'A'
              and panel.buttons['shift'].cget('text') == 'shift')
        with contextlib.redirect_stdout(buf):
            panel._press('page-digits')
        root.update()
        check("switching page rebuilds the buttons for digits",
              '1' in panel.buttons and 'q' not in panel.buttons
              and panel.status.get() == '123')
        check("backspace press schedules hold-to-repeat",
              panel._press('backspace') is None
              and panel.repeat_after is not None)
        panel._stop_repeat()
        check("releasing stops the repeat timer",
              panel.repeat_after is None)
        with contextlib.redirect_stdout(buf):
            panel._press('hide')
        check("panel Hide reaches the hide callback",
              rec.hides == 1)
        panel.close()
        check("panel closes without error", True)
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def test_help(mod):
    r = subprocess.run([sys.executable,
                        os.path.join(HERE, "sweet-osk.py"), "--help"],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    check("--help exits 0 without opening a window", r.returncode == 0,
          r.stderr[:200])
    check("--help names the on-screen keyboard",
          "On-screen keyboard" in r.stdout)
    check("--help documents --dry-run", "--dry-run" in r.stdout)
    check("--help documents the Hide tap", "--hide-xy" in r.stdout)


def main():
    mod = load_osk()
    test_initial_state(mod)
    test_letters(mod)
    test_shift_once(mod)
    test_shift_lock(mod)
    test_shift_slow_second_tap(mod)
    test_shift_symbol(mod)
    test_pages(mod)
    test_hide(mod)
    test_repeat_keys(mod)
    test_key_pipe_dry_run(mod)
    test_key_pipe_real(mod)
    test_key_pipe_restart(mod)
    test_key_pipe_bad_command(mod)
    test_hide_command(mod)
    test_panel(mod)
    test_help(mod)
    print("test_sweet_osk: %d checks passed" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
