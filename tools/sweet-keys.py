#!/usr/bin/env python3
"""Host keyboard passthrough: type text or press keys in the SWEET guest.

  sweet-keys.py [--mon tcp:127.0.0.1:PORT] --type "hello world"
  sweet-keys.py [--mon ...] KEY [KEY ...]
  sweet-keys.py [--mon ...] --stdin

Keys are friendly names (up, down, left, right, ret, backspace, tab,
esc, home, end, pgup, pgdn, space, a-z, 0-9, f1-f12, shift, ctrl, alt)
or raw QEMU qcodes. --type maps each character to the right qcode,
holding shift for capitals and shifted symbols. --stdin reads one key
name per line, so a host key listener can pipe into it later.

This is the W5 host-keyboard-passthrough step: it reuses the QMP
session from sweet-input.py (same monitor endpoint, same
send-key call) and adds the mapping and typing on top. Without --mon
the endpoint is read from OUTDIR/mon.txt (default D:\\ios\\run\\out).
"""
import argparse, importlib.util, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))


def load_sweet_input():
    spec = importlib.util.spec_from_file_location('sweet_input', os.path.join(HERE, 'sweet-input.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Friendly name -> QEMU qcode. Single letters and digits map to
# themselves; everything else is listed here.
# Delay after each typed character (QEMU's hold-time plus guest drain time).
FIRMWARE_KEY_MS = 250

KEYMAP = {
    'up': 'up', 'down': 'down', 'left': 'left', 'right': 'right',
    'enter': 'ret', 'ret': 'ret', 'return': 'ret',
    'backspace': 'backspace', 'bs': 'backspace',
    'tab': 'tab', 'esc': 'esc', 'escape': 'esc',
    'home': 'home', 'end': 'end',
    'pageup': 'pgup', 'pgup': 'pgup', 'pagedown': 'pgdn', 'pgdn': 'pgdn',
    'delete': 'delete', 'del': 'delete',
    # QEMU's qcode for the space bar is 'spc' (Q_KEY_CODE_SPC); 'space'
    # is rejected: "Parameter 'data' does not accept value 'space'"
    # (run 47595559993, where cmd+space for Spotlight failed).
    'space': 'spc', 'shift': 'shift', 'ctrl': 'ctrl', 'alt': 'alt',
    'meta': 'meta_l', 'cmd': 'meta_l',
    'minus': 'minus', 'dash': 'minus', 'equal': 'equal', 'equals': 'equal',
    'bracket_left': 'bracket_left', 'bracket_right': 'bracket_right',
    'semicolon': 'semicolon', 'apostrophe': 'apostrophe',
    'comma': 'comma', 'dot': 'dot', 'period': 'dot',
    'slash': 'slash', 'backslash': 'backslash',
    'grave': 'grave_accent', 'backtick': 'grave_accent',
}
for i in range(1, 13):
    KEYMAP[f'f{i}'] = f'f{i}'

# Character -> (qcode, needs_shift). US layout.
TYPEMAP = {}
for c in 'abcdefghijklmnopqrstuvwxyz0123456789':
    TYPEMAP[c] = (c, False)
TYPEMAP.update({
    ' ': ('spc', False), '-': ('minus', False), '=': ('equal', False),
    '[': ('bracket_left', False), ']': ('bracket_right', False),
    ';': ('semicolon', False), "'": ('apostrophe', False),
    ',': ('comma', False), '.': ('dot', False), '/': ('slash', False),
    '\\': ('backslash', False), '`': ('grave_accent', False),
    '!': ('1', True), '@': ('2', True), '#': ('3', True),
    '$': ('4', True), '%': ('5', True), '^': ('6', True),
    '&': ('7', True), '*': ('8', True), '(': ('9', True),
    ')': ('0', True), '_': ('minus', True), '+': ('equal', True),
    '{': ('bracket_left', True), '}': ('bracket_right', True),
    ':': ('semicolon', True), '"': ('apostrophe', True),
    '<': ('comma', True), '>': ('dot', True), '?': ('slash', True),
    '|': ('backslash', True), '~': ('grave_accent', True),
    '\n': ('ret', False),
})
for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
    TYPEMAP[c] = (c.lower(), True)


class Keys:
    def __init__(self, touch):
        self.touch = touch

    def send(self, qcodes):
        r = self.touch.sess[1]('send-key',
                               keys=[{'type': 'qcode', 'data': q} for q in qcodes],
                               **{'hold-time': 100})
        if 'error' in r:
            sys.exit(f'send-key {qcodes}: {r["error"]}')

    def resolve_key(self, part):
        """One key part -> (qcode, needs_shift) or (None, False).

        Resolution order: a single character from TYPEMAP first (so
        'A' means shift+a and '!' means shift+1, never the lowercase
        key), then the friendly KEYMAP, then a bare letter/digit.
        """
        if len(part) == 1 and part in TYPEMAP:
            return TYPEMAP[part]
        q = KEYMAP.get(part.lower())
        if q is not None:
            return q, False
        if re.fullmatch(r'[a-z0-9]', part.lower()):
            return part.lower(), False
        return None, False

    def press(self, name):
        # One line from --stdin: a single key ('a', 'ret', '!', 'A',
        # '+'), or an explicit combo ('shift+a', 'ctrl+c'). Every qcode
        # in the combo goes in ONE send-key call, so shift is held
        # while the other key is pressed — the same code --type
        # already uses. (Before this, a capital letter via --stdin
        # silently typed the lowercase letter, and '!' was rejected
        # as unknown. '+' must not be split on: it is a key itself.)
        if len(name) == 1 and name in TYPEMAP:
            q, shift = TYPEMAP[name]
            qcodes = ['shift', q] if shift else [q]
        else:
            qcodes = []
            for part in name.split('+'):
                q, shift = self.resolve_key(part)
                if q is None:
                    sys.exit(f'unknown key: {name}')
                if shift and 'shift' not in qcodes:
                    qcodes.append('shift')
                if q not in qcodes:
                    qcodes.append(q)
        self.send(qcodes)
        print(f'key {name} -> {"+".join(qcodes)}')

    def type_text(self, text):
        for ch in text:
            if ch not in TYPEMAP:
                sys.exit(f'cannot type character: {ch!r}')
            q, shift = TYPEMAP[ch]
            self.send(['shift', q] if shift else [q])
            # TCG guests drain the virtio keyboard slowly; back-to-back
            # send-key calls lost the tail of "Safari" in run 47607494337
            # (only S a f a r reached the HID service). One event per
            # FIRMWARE_KEY_MS keeps the queue short.
            time.sleep(FIRMWARE_KEY_MS / 1000.0)
        print(f'typed {len(text)} characters')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=r'D:\ios\run\out')
    ap.add_argument('--type', dest='text', help='text to type into the guest')
    ap.add_argument('--stdin', action='store_true',
                    help='read one key name per line from stdin')
    ap.add_argument('keys', nargs='*', help='key names to press in order')
    a = ap.parse_args()
    if not a.text and not a.stdin and not a.keys:
        ap.error('give --type TEXT, --stdin, or KEY names')

    si = load_sweet_input()
    ep = si.parse_endpoint(a.mon) if a.mon else si.parse_endpoint(
        open(os.path.join(a.outdir, 'mon.txt')).read())
    qs = si.load_qemu_sweet()
    touch = si.Touch(qs, ep)
    keys = Keys(touch)
    if a.text is not None:
        keys.type_text(a.text)
    elif a.stdin:
        for line in sys.stdin:
            name = line.strip()
            if name:
                keys.press(name)
    else:
        for name in a.keys:
            keys.press(name)
    return 0


if __name__ == '__main__':
    sys.exit(main())
