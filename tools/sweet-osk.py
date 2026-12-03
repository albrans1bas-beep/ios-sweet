#!/usr/bin/env python3
"""On-screen keyboard: type into the SWEET guest from a panel of buttons.

  sweet-osk.py [--mon tcp:127.0.0.1:PORT] [--outdir DIR] [--panel WxH]
               [--hide-xy X,Y] [--repeat-ms N] [--dry-run]

This is the W5 on-screen-keyboard step, build order item 1 in
docs/ONSCREEN-KEYBOARD.md: a standalone host-side panel for hosts with
no physical keyboard (or a user who prefers to click). It draws QWERTY
rows, shift, backspace, return, space, a 123 digits/symbols page, a #+=
second symbol page, arrows and a Hide key — and it sends hardware key
events, never taps on the guest's own software keyboard.

How it talks to the guest: every button press becomes one key name on
the exact protocol tools/sweet-keys.py --stdin already speaks (one
friendly name per line: 'a', 'ret', 'backspace', '!', 'A' ...), piped
into a sweet-keys.py --stdin subprocess started next to this panel.
Shift is a latching key (tap once for one capital / shifted symbol,
double-tap for caps lock); a shifted letter is sent as its capital
('A'), a shifted symbol as the symbol itself ('!'), and sweet-keys.py
holds shift for it inside one send-key call. Hold-to-repeat applies
only to Backspace and the arrows, at --repeat-ms (default 100 ms,
~10/s). The Hide key taps outside the text field with
tools/sweet-input.py (default --hide-xy 562,300 on the 1125x2436 panel;
override it — a tap that lands on something tappable is the known
risk, see the design note).

The panel must be the only QMP client while it runs: QMP takes one
client at a time, so do not run it next to the runner/viewer. The
finished version lives inside the runner window (M3 Launcher UI) and
shares the runner's QMP session; this standalone pipe is the fallback.

--dry-run prints the key names to stdout instead of starting
sweet-keys.py, for testing the layout and shift state machine without
a guest. No display is needed for the model tests in test_sweet_osk.py.
"""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HIDE_XY = (562, 300)  # upper area of the 1125x2436 panel

# Layout rows. Each entry is (label, key-name-or-action). A label that
# is a single character types that character; the rest are actions the
# model interprets. Arrow labels use the qcode names sweet-keys knows.
LETTER_ROWS = [
    [('q', 'q'), ('w', 'w'), ('e', 'e'), ('r', 'r'), ('t', 't'),
     ('y', 'y'), ('u', 'u'), ('i', 'i'), ('o', 'o'), ('p', 'p')],
    [('a', 'a'), ('s', 's'), ('d', 'd'), ('f', 'f'), ('g', 'g'),
     ('h', 'h'), ('j', 'j'), ('k', 'k'), ('l', 'l')],
    [('shift', 'shift'), ('z', 'z'), ('x', 'x'), ('c', 'c'), ('v', 'v'),
     ('b', 'b'), ('n', 'n'), ('m', 'm'), ('backspace', 'backspace')],
    [('123', 'page-digits'), ('space', 'space'), ('ret', 'ret')],
    [('left', 'left'), ('right', 'right'), ('up', 'up'), ('down', 'down'),
     ('Hide', 'hide')],
]
DIGIT_ROWS = [
    [('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5'),
     ('6', '6'), ('7', '7'), ('8', '8'), ('9', '9'), ('0', '0')],
    [('-', '-'), ('/', '/'), (':', ':'), (';', ';'), ('(', '('),
     (')', ')'), ('$', '$'), ('&', '&'), ('"', '"')],
    [('#+=', 'page-symbols'), ('.', '.'), (',', ','), ('?', '?'),
     ('!', '!'), ("'", "'"), ('backspace', 'backspace')],
    [('ABC', 'page-letters'), ('space', 'space'), ('ret', 'ret')],
    [('left', 'left'), ('right', 'right'), ('up', 'up'), ('down', 'down'),
     ('Hide', 'hide')],
]
SYMBOL_ROWS = [
    [('[', '['), (']', ']'), ('{', '{'), ('}', '}'), ('#', '#'),
     ('%', '%'), ('^', '^'), ('*', '*'), ('+', '+'), ('=', '=')],
    [('_', '_'), ('\\', '\\'), ('|', '|'), ('~', '~'), ('<', '<'),
     ('>', '>'), ('`', '`')],
    [('123', 'page-digits'), ('.', '.'), (',', ','), ('?', '?'),
     ('!', '!'), ("'", "'"), ('backspace', 'backspace')],
    [('ABC', 'page-letters'), ('space', 'space'), ('ret', 'ret')],
    [('left', 'left'), ('right', 'right'), ('up', 'up'), ('down', 'down'),
     ('Hide', 'hide')],
]
PAGES = {'letters': LETTER_ROWS, 'digits': DIGIT_ROWS, 'symbols': SYMBOL_ROWS}

# Keys that repeat while held (design note: backspace and arrows only;
# letters do not repeat — the guest keyboard shows alternates instead).
REPEAT_KEYS = {'backspace', 'left', 'right', 'up', 'down'}

# Shift states. OFF: no shift. ONCE: shift the next key only, then
# back to OFF. LOCK: caps lock until tapped again.
SHIFT_OFF, SHIFT_ONCE, SHIFT_LOCK = 'off', 'once', 'lock'
DOUBLE_TAP_S = 0.4  # second shift tap inside this window locks caps


class OskModel:
    """The panel's state machine. Pure logic, no tkinter, so the tests
    can drive it without a display. `emit` receives each key name to
    send down the sweet-keys pipe; `hide` is called for the Hide key."""

    def __init__(self, emit, hide):
        self.emit = emit
        self.hide = hide
        self.page = 'letters'
        self.shift = SHIFT_OFF
        self._last_shift_tap = 0.0

    def rows(self):
        return PAGES[self.page]

    def shift_label(self):
        return {'off': 'shift', 'once': 'SHIFT', 'lock': 'CAPS'}[self.shift]

    def press(self, action):
        """One button tap. Returns a short status string for the panel."""
        if action == 'shift':
            return self._tap_shift()
        if action == 'page-letters':
            self.page = 'letters'
            return 'letters'
        if action == 'page-digits':
            self.page = 'digits'
            return '123'
        if action == 'page-symbols':
            self.page = 'symbols'
            return '#+='
        if action == 'hide':
            self.hide()
            return 'hide: tap outside field'
        if len(action) == 1 and action.isalpha():
            key = action.upper() if self.shift in (SHIFT_ONCE, SHIFT_LOCK) else action
            if self.shift == SHIFT_ONCE:
                self.shift = SHIFT_OFF
            self.emit(key)
            return f'key {key}'
        self.emit(action)
        if self.shift == SHIFT_ONCE:
            self.shift = SHIFT_OFF
        return f'key {action}'

    def _tap_shift(self):
        now = time.monotonic()
        if self.shift == SHIFT_LOCK:
            self.shift = SHIFT_OFF
        elif self.shift == SHIFT_ONCE and now - self._last_shift_tap < DOUBLE_TAP_S:
            self.shift = SHIFT_LOCK
        elif self.shift == SHIFT_ONCE:
            self.shift = SHIFT_OFF
        else:
            self.shift = SHIFT_ONCE
        self._last_shift_tap = now
        return f'shift {self.shift}'


class KeyPipe:
    """Feeds key names into a sweet-keys.py --stdin subprocess, and
    restarts it once if it dies (a stale QMP endpoint kills the first
    connection attempt). In --dry-run it prints instead."""

    def __init__(self, cmd, dry_run=False):
        self.cmd = cmd
        self.dry_run = dry_run
        self.proc = None
        self.error = None

    def start(self):
        if self.dry_run:
            return True
        try:
            self.proc = subprocess.Popen(
                self.cmd, encoding='utf-8', errors='replace', stdin=subprocess.PIPE, text=True, bufsize=1)
        except OSError as e:
            self.error = f'cannot start {" ".join(self.cmd)}: {e}'
            return False
        self.error = None
        return True

    def send(self, name):
        if self.dry_run:
            print(f'[dry-run] {name}', flush=True)
            return True
        if self.proc is None or self.proc.poll() is not None:
            if not self.start():
                return False
        try:
            self.proc.stdin.write(name + '\n')
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            self.error = f'key pipe broke: {e}'
            self.proc = None
            return False
        return True

    def close(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            self.proc.wait(timeout=5)


def hide_command(args):
    """The sweet-input.py tap that dismisses the guest keyboard."""
    cmd = [sys.executable, os.path.join(HERE, 'sweet-input.py')]
    if args.mon:
        cmd += ['--mon', args.mon]
    cmd += ['--outdir', args.outdir, '--panel', args.panel,
            'tap', str(args.hide_xy[0]), str(args.hide_xy[1])]
    return cmd


class Panel:
    """The tkinter view. Thin: every button delegates to OskModel."""

    def __init__(self, root, model, pipe, args):
        import tkinter as tk
        self.tk = tk
        self.root = root
        self.model = model
        self.pipe = pipe
        self.args = args
        self.buttons = {}  # action -> button widget
        self.status = tk.StringVar(value='ready')
        self.repeat_after = None
        self._build()
        root.title('Sweet on-screen keyboard')
        root.protocol('WM_DELETE_WINDOW', self.close)

    def _build(self):
        tk = self.tk
        frame = tk.Frame(self.root)
        frame.pack(fill='both', expand=True, padx=6, pady=6)
        for row in self.model.rows():
            rowf = tk.Frame(frame)
            rowf.pack(fill='x')
            for label, action in row:
                self._button(rowf, label, action)
        self._status_bar(frame)

    def _button(self, parent, label, action):
        tk = self.tk
        width = 9 if action == 'space' else 4
        btn = tk.Button(parent, text=self._label(label, action), width=width,
                        height=2)
        btn.pack(side='left', padx=2, pady=2)
        btn.bind('<ButtonPress-1>', lambda e, a=action: self._press(a))
        btn.bind('<ButtonRelease-1>', lambda e: self._stop_repeat())
        self.buttons[action] = btn

    def _label(self, label, action):
        if action == 'shift':
            return self.model.shift_label()
        if action == 'left':
            return '◀'
        if action == 'right':
            return '▶'
        if action == 'up':
            return '▲'
        if action == 'down':
            return '▼'
        if action == 'backspace':
            return '⌫'
        if action == 'ret':
            return '⏎'
        return label

    def _status_bar(self, parent):
        tk = self.tk
        tk.Label(parent, textvariable=self.status, anchor='w').pack(
            fill='x', pady=(6, 0))

    def _press(self, action):
        status = self.model.press(action)
        self._refresh()
        self.status.set(status)
        if self.pipe.error:
            self.status.set(f'error: {self.pipe.error}')
        if action in REPEAT_KEYS:
            self._schedule_repeat(action)

    def _schedule_repeat(self, action):
        self.repeat_after = self.root.after(
            500, lambda: self._repeat(action))

    def _repeat(self, action):
        if action not in REPEAT_KEYS:
            return
        self.model.press(action)
        self._refresh()
        self.repeat_after = self.root.after(self.args.repeat_ms,
                                            lambda: self._repeat(action))

    def _stop_repeat(self):
        if self.repeat_after is not None:
            self.root.after_cancel(self.repeat_after)
            self.repeat_after = None

    def _refresh(self):
        # Rebuild the rows when the page changed; update the shift key.
        current = [a for row in self.model.rows() for _, a in row]
        if set(current) != set(self.buttons):
            for widget in self.root.winfo_children():
                widget.destroy()
            self.buttons = {}
            self._build()
            return
        shift_btn = self.buttons.get('shift')
        if shift_btn is not None:
            shift_btn.config(text=self.model.shift_label())

    def close(self):
        self._stop_repeat()
        self.pipe.close()
        self.root.destroy()


def main():
    ap = argparse.ArgumentParser(
        description="On-screen keyboard: type into the SWEET guest "
                    "from a panel of buttons.")
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=r'D:\ios\run\out')
    ap.add_argument('--panel', metavar='WxH', default='1125x2436',
                    help='panel geometry, must match the sweetpanel boot-arg')
    ap.add_argument('--hide-xy', metavar='X,Y', default='562,300',
                    help='where Hide taps, in panel pixels (default 562,300)')
    ap.add_argument('--repeat-ms', type=int, default=100,
                    help='hold-to-repeat interval in ms (default 100)')
    ap.add_argument('--dry-run', action='store_true',
                    help='print key names instead of starting sweet-keys.py')
    ap.add_argument('--keys-cmd', default=os.path.join(HERE, 'sweet-keys.py'),
                    help='sweet-keys.py to pipe into (default: next to this script)')
    a = ap.parse_args()
    try:
        a.hide_xy = tuple(int(v) for v in a.hide_xy.split(','))
        assert len(a.hide_xy) == 2
    except (ValueError, AssertionError):
        ap.error('--hide-xy must be X,Y')

    keys_cmd = [sys.executable, a.keys_cmd]
    if a.mon:
        keys_cmd += ['--mon', a.mon]
    keys_cmd += ['--outdir', a.outdir, '--stdin']

    pipe = KeyPipe(keys_cmd, dry_run=a.dry_run)
    if not pipe.start():
        sys.exit(pipe.error)

    def do_hide():
        if a.dry_run:
            print(f'[dry-run] hide: {" ".join(hide_command(a))}', flush=True)
            return
        try:
            subprocess.run(hide_command(a), check=True, timeout=30)
        except (subprocess.CalledProcessError, OSError) as e:
            print(f'hide tap failed: {e}', file=sys.stderr)

    model = OskModel(pipe.send, do_hide)
    import tkinter as tk
    root = tk.Tk()
    Panel(root, model, pipe, a)
    root.mainloop()
    return 0


if __name__ == '__main__':
    sys.exit(main())
