#!/usr/bin/env python3
"""Runner window skeleton: Play/Pause, Reset, Screenshot over the CLI tools.

  sweet-runner-ui.py [--mon tcp:127.0.0.1:PORT] [--outdir DIR] [--rundir DIR]
                     [--settings FILE] [--panel WxH] [--hide-xy X,Y]
                     [--dry-run]

This is the M3 `ios-sweet-runner` skeleton, build-order steps 1, 2, 3,
4, 5 and 6 from docs/LAUNCHER-UI.md: a window shell + transport bar over
the existing tools, a Settings panel over `sweet-settings.py`, a
Snapshots panel over `sweet-runner.py snapshot-*`, a one-click
log bundle export, an on-screen keyboard panel folded in from
`tools/sweet-osk.py`, and a Files panel over `sweetctl.py file-put` /
`clip-set` / `clip-get` (drag-and-drop + clipboard, gated on the
`sweetbridge` helper answering `ping`). It is a host-side prototype in Tkinter
(the same approach as tools/sweet-osk.py); the v1.0 Windows window is
WinUI 3, but the button-to-tool mapping, the status line and the log
pane are the same either way, so this prototype proves them without a
Windows host. The window never talks QMP itself and never
re-implements a tool: every button shells out to the tool and shows
its stdout/stderr in the log pane. If a tool is missing or exits
non-zero, the button shows the error, it does not guess.

Transport bar (docs/LAUNCHER-UI.md):
- Play/Pause = `sweet-runner.py pause` / `resume` (QMP stop/cont).
  The button label follows the model: it reads Pause while the guest
  runs and Play while it is paused.
- Reset = `sweet-reset.py --force` on the run dir (overlay deleted,
  clean root untouched — the tool enforces that). The window asks for
  confirmation first, and re-booting from the clean image is still a
  `qemu-sweet.py` step the user runs next; the log pane says so.
- Screenshot = `sweet-shot.py` (QMP stop/grab/resume); the lit-pixel
  fraction it prints lands in the status line, and a blank frame warns
  instead of pretending the shot worked.
- Log bundle = `sweet-log-bundle.py` (LAUNCHER-UI.md build-order step 4:
  ring dump, QEMU log, screenshots, metrics.json, MANIFEST.txt — disk
  images excluded). The zip lands in --outdir as `log-bundle.zip` and
  the file count it prints lands in the status line; a run with no log
  files at all (exit 2) is reported, not hidden.
- Status = `sweet-runner.py status`, polled on demand (no background
  polling yet — step 1 keeps the QMP session single-client and short).

Settings panel (docs/LAUNCHER-UI.md build-order step 2): a "Settings"
button opens a panel with one row per key `sweet-settings.py` owns —
RAM, vCPUs, panel, scale, tb-size, GPU, input, display, CPU. The
panel reads the file through `sweet-settings.py show`, saves each
changed key through `sweet-settings.py set` (the tool validates before
an atomic write — the window never re-implements validation, so a bad
value fails the save and the log pane shows the tool's error), and
shows the `qemu-args` line the next boot will use. Changing RAM,
vCPUs or panel needs a restart; the panel says so and re-booting stays
a `qemu-sweet.py` step, as with Reset.

Snapshots panel (docs/LAUNCHER-UI.md build-order step 3): a
"Snapshots" button opens a panel listing `sweet-runner.py
snapshot-list` output, with Save (name typed in the panel), Load,
Delete and Rollback. Save/load pause the guest first — the tool
already does that — so the panel never offers a save while paused
twice. Rollback loads the newest snapshot, which the panel labels
"last known good" automatically. Load, Delete and Rollback ask first:
loading replaces the guest's current state, and deleting a snapshot
cannot be undone. Snapshot names are single tokens (no spaces); the
panel refuses a bad name without calling the tool.

Keyboard panel (docs/LAUNCHER-UI.md build-order step 5, design note
docs/ONSCREEN-KEYBOARD.md): a "Keyboard" button opens a panel with the
QWERTY rows, shift, backspace, return, space, a 123 digits/symbols
page, a #+= second symbol page, arrows and a Hide key. The panel
reuses `tools/sweet-osk.py`'s `OskModel` state machine (latching shift,
double-tap caps lock, page switches) — it does not re-implement it —
and every key press is one short-lived `sweet-keys.py KEY` call on the
runner's own `--mon` endpoint, so the panel never holds a second QMP
client open while the runner polls status or pauses (QMP takes one
client at a time; the standalone panel's `--stdin` pipe would fight
the runner for the monitor). The Hide key taps outside the text field
with `sweet-input.py` (default 562,300 on the 1125x2436 panel) — the
same gesture a user makes, and the same known risk if the tap lands
on something tappable.

The Files area from the design note is build-order step 6, and it is
in this skeleton as a "Files" button: a panel over `sweetctl.py`
`file-put` / `clip-set` / `clip-get` on the runner's own `--mon` /
`--outdir`, so the file send and the clipboard share the one bridge
channel (`docs/CLIPBOARD-DRAGDROP.md`) and the one gate — the panel
pings first, and while the `sweetbridge` helper does not answer, the
panel says "guest helper not installed yet" and the Send / Copy /
Paste buttons stay disabled instead of failing one call at a time.
A file send reports the guest destination `sweetctl` prints
(`/var/mobile/Media` for photos and video, `/var/mobile/Media/Downloads`
for everything else); the clipboard text travels in the frame header,
and `clip-get` prints it, so the panel's paste loses leading/trailing
whitespace — the exact-bytes form is `sweetctl clip-get --out FILE`.

--dry-run prints the command each button would run instead of running
it, for testing the wiring without a guest. No display is needed for
the model tests in test_sweet_runner_ui.py.
"""
import argparse
import importlib.util
import json
import ntpath
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Display order for the Settings panel, and the choice lists for the
# keys that take one of a fixed set. The tool still validates on save,
# so these lists are presentation only — a drift shows up as a failed
# save, never as a silently written bad value.
SETTINGS_ORDER = ('ram_gib', 'smp', 'panel', 'scale', 'tb_size', 'gpu',
                  'input', 'display', 'cpu')
SETTINGS_CHOICES = {
    'panel': ('1125x2436', '750x1334', '563x1218'),
    'input': ('both', 'tablet', 'keyboard'),
    'display': ('sdl', 'gtk', 'egl-headless', 'none'),
}


def tool(name):
    return os.path.join(HERE, name)


def load_osk():
    """Load tools/sweet-osk.py's state machine (OskModel, layout rows,
    repeat keys) without starting its panel. Returns the module, or
    None when the file is not next to the tools — the keyboard button
    then says so instead of crashing. Same importlib pattern
    sweet-keys.py uses to load sweet-input.py."""
    path = tool('sweet-osk.py')
    if not os.path.exists(path):
        return None
    spec = importlib.util.spec_from_file_location('sweet_osk', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RunnerModel:
    """The window's state machine. Pure logic, no tkinter, so the tests
    can drive it without a display. `run` receives a command list and
    returns (returncode, stdout, stderr); `log` receives each line for
    the log pane. `confirm` is called before the destructive Reset,
    snapshot Load, Delete and Rollback, and must return True to
    proceed."""

    def __init__(self, run=None, log=None, confirm=None, mon=None,
                 outdir=r'D:\ios\run\out', rundir=None,
                 settings_file=None, panel='1125x2436',
                 hide_xy=(562, 300)):
        self.run = run or self._run
        self.log = log or (lambda line: None)
        self.confirm = confirm or (lambda msg: True)
        self.mon = mon
        self.outdir = outdir
        self.rundir = rundir or outdir
        self.settings_file = settings_file or os.path.join(
            HERE, 'sweet-settings.json')
        self.panel = panel
        self.hide_xy = hide_xy
        self.paused = False
        self.last_shot = None
        self.last_bundle = None
        # Files panel (LAUNCHER-UI.md build-order step 6): the bridge
        # gate state from the last ping, and the last file / clipboard
        # results. bridge_ok is None until the first ping — the panel
        # pings on open, so it never assumes the helper is there.
        self.bridge_ok = None
        self.bridge_line = ''
        self.last_file = None
        self.last_clip = None
        self.snapshots = []
        self.last_known_good = None
        # The on-screen keyboard state machine, from sweet-osk.py.
        # emit = one short-lived sweet-keys.py call per key (below);
        # hide = the sweet-input.py tap that dismisses the guest
        # keyboard. _key_ok is reset on every press so a failed key
        # surfaces in that press's status, never a stale one.
        self._osk_mod = load_osk()
        self._key_ok = True
        if self._osk_mod is not None:
            self.osk = self._osk_mod.OskModel(self.keyboard_key,
                                              self.keyboard_hide)
        else:
            self.osk = None
            self.log('on-screen keyboard unavailable: sweet-osk.py '
                     'not found next to the tools')

    def _run(self, cmd):
        p = subprocess.run(cmd, capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def _base(self, name):
        cmd = [sys.executable, tool(name)]
        if self.mon:
            cmd += ['--mon', self.mon]
        return cmd

    def _call(self, cmd, label):
        """Run one tool, log its output, return (ok, output)."""
        rc, out, err = self.run(cmd)
        text = (out + err).strip()
        self.log(f'$ {" ".join(cmd)}')
        self.log(text if text else f'({label} finished, no output)')
        if rc != 0:
            self.log(f'{label} failed (exit {rc}) — see the tool output above')
            return False, text
        return True, text

    def play_pause(self):
        """Toggle Pause/Resume. Returns the new button label."""
        if self.paused:
            ok, _ = self._call(self._base('sweet-runner.py') + ['resume'],
                               'resume')
            if ok:
                self.paused = False
        else:
            ok, _ = self._call(self._base('sweet-runner.py') + ['pause'],
                               'pause')
            if ok:
                self.paused = True
        return 'Play' if self.paused else 'Pause'

    def status(self):
        """One status poll. Returns the status line for the window."""
        ok, text = self._call(self._base('sweet-runner.py') + ['status'],
                              'status')
        if not ok:
            return 'status: unknown (guest not answering?)'
        m = re.search(r'status:\s*(\S+)', text)
        if m:
            self.paused = (m.group(1) == 'paused')
        return text.splitlines()[0] if text else 'status: (empty)'

    def screenshot(self):
        """One shot. Returns the status line (lit fraction included)."""
        cmd = self._base('sweet-shot.py') + ['--outdir', self.outdir]
        ok, text = self._call(cmd, 'screenshot')
        if not ok:
            return 'screenshot failed — see the log pane'
        m = re.search(r'shot\s+(\S+)\s+\S+\s+lit=([\d.]+)%', text)
        if m:
            self.last_shot = m.group(1)
            # The path is a Windows path even on a Linux dev host, so
            # ntpath (not os.path) splits it.
            return f'shot {ntpath.basename(m.group(1))} lit={m.group(2)}%'
        if 'blank' in text.lower():
            return 'screenshot saved but the frame looks blank'
        return 'screenshot saved'

    def log_bundle(self):
        """One-click log bundle. Returns the status line."""
        # The bundle collects from the run dir and is written next to
        # the screenshots in --outdir. ntpath, not os.path: the outdir
        # is a Windows path even on a Linux dev host (see screenshot()).
        out = ntpath.join(self.outdir, 'log-bundle.zip')
        cmd = [sys.executable, tool('sweet-log-bundle.py'),
               '--rundir', self.rundir, '--out', out]
        ok, text = self._call(cmd, 'log bundle')
        if not ok:
            return 'log bundle failed — see the log pane'
        m = re.search(r'log-bundle:\s+(\S+)\s+\((\d+) files\)', text)
        if m:
            self.last_bundle = m.group(1)
            return (f'log bundle: {m.group(2)} files → '
                    f'{ntpath.basename(m.group(1))}')
        return 'log bundle saved'

    def reset(self):
        """Reset to clean. Asks first; returns the status line."""
        if not self.confirm(
                'Reset deletes the QEMU overlay and the run outputs '
                '(screenshots, metrics) in %s.\n'
                'The clean root image is untouched, but you will need '
                'to re-boot with qemu-sweet.py afterwards.\n\n'
                'Reset now?' % self.rundir):
            self.log('reset cancelled')
            return 'reset cancelled'
        ok, _ = self._call(
            [sys.executable, tool('sweet-reset.py'),
             '--rundir', self.rundir, '--force'], 'reset')
        if not ok:
            return 'reset failed — see the log pane'
        self.paused = False
        return 'reset done — re-boot with qemu-sweet.py to start clean'

    def _settings_base(self):
        return [sys.executable, tool('sweet-settings.py'),
                '--file', self.settings_file]

    def settings_show(self):
        """Read the settings file via the tool. Returns the dict, or
        None when the tool fails or its output is not JSON."""
        ok, text = self._call(self._settings_base() + ['show'],
                              'settings')
        if not ok:
            return None
        try:
            settings = json.loads(text)
        except json.JSONDecodeError:
            self.log('settings show returned non-JSON output — see above')
            return None
        if not isinstance(settings, dict):
            self.log('settings show returned a non-object — see above')
            return None
        return settings

    def settings_set(self, key, value):
        """Save one key via the tool (it validates before writing).
        Returns (ok, tool output)."""
        return self._call(
            self._settings_base() + ['set', key, str(value)],
            'settings set')

    def settings_qemu_args(self):
        """The qemu-sweet.py flags for the current settings, one line.
        Returns '' when the tool fails."""
        ok, text = self._call(self._settings_base() + ['qemu-args'],
                              'settings qemu-args')
        if not ok:
            return ''
        return ' '.join(text.split())

    def settings_reset(self):
        """Restore all settings to defaults via the tool."""
        ok, _ = self._call(self._settings_base() + ['reset'],
                           'settings reset')
        return ok

    @staticmethod
    def _parse_snapshot_list(text):
        """Snapshot names from `info snapshots` output, oldest first.

        QEMU prints a header line starting with `ID` and then one row
        per snapshot, the TAG in the second column; IDs rise with
        creation, so the newest snapshot is last. No snapshots prints
        `There is no snapshot available.` (or the tool's own
        `(no snapshots)`)."""
        names = []
        rows = False
        for line in text.splitlines():
            if not rows:
                if line.startswith('ID'):
                    rows = True
                continue
            fields = line.split()
            if len(fields) >= 2:
                names.append(fields[1])
        return names

    def snapshots_list(self):
        """Refresh the snapshot list via the tool. Returns the names,
        oldest first, [] when there are none, or None when the tool
        fails (the failure is in the log pane)."""
        ok, text = self._call(self._base('sweet-runner.py')
                              + ['snapshot-list'], 'snapshot list')
        if not ok:
            self.snapshots = []
            self.last_known_good = None
            return None
        self.snapshots = self._parse_snapshot_list(text)
        self.last_known_good = self.snapshots[-1] if self.snapshots else None
        return self.snapshots

    def snapshot_save(self, name):
        """Save a snapshot. Returns the status line. A blank name or
        one with spaces never reaches the tool — QEMU snapshot names
        are single tokens."""
        name = (name or '').strip()
        if not name or any(c.isspace() for c in name):
            self.log('snapshot save refused: name must be one word, '
                     'no spaces')
            return 'snapshot name must be one word, no spaces'
        ok, _ = self._call(self._base('sweet-runner.py')
                           + ['snapshot-save', name], 'snapshot save')
        if not ok:
            return 'snapshot save failed — see the log pane'
        self.snapshots_list()
        return f'snapshot saved: {name}'

    def _snapshot_load(self, name):
        """Load a snapshot via the tool (no confirmation here — the
        callers ask first). Returns the status line."""
        ok, _ = self._call(self._base('sweet-runner.py')
                           + ['snapshot-load', name], 'snapshot load')
        if not ok:
            return 'snapshot load failed — see the log pane'
        # The tool pauses the guest to load, then resumes it.
        self.paused = False
        return f'snapshot loaded: {name}'

    def snapshot_load(self, name):
        """Load a snapshot. Asks first: the guest's current state is
        replaced. Returns the status line."""
        if not self.confirm(
                f'Load snapshot {name}? The guest\'s current state is '
                'replaced — save a snapshot first if you need it.\n\n'
                'Load now?'):
            self.log('snapshot load cancelled')
            return 'snapshot load cancelled'
        return self._snapshot_load(name)

    def snapshot_delete(self, name):
        """Delete a snapshot. Asks first: it cannot be undone.
        Returns the status line."""
        if not self.confirm(
                f'Delete snapshot {name}? This cannot be undone.\n\n'
                'Delete now?'):
            self.log('snapshot delete cancelled')
            return 'snapshot delete cancelled'
        ok, _ = self._call(self._base('sweet-runner.py')
                           + ['snapshot-delete', name], 'snapshot delete')
        if not ok:
            return 'snapshot delete failed — see the log pane'
        self.snapshots_list()
        return f'snapshot deleted: {name}'

    def snapshot_rollback(self):
        """Roll back to the newest snapshot — the panel's "last known
        good". Asks first, like Load. Returns the status line."""
        if not self.snapshots:
            self.snapshots_list()
        if not self.last_known_good:
            return 'no snapshots to roll back to'
        name = self.last_known_good
        if not self.confirm(
                f'Roll back to the last known good snapshot {name}? '
                'The guest\'s current state is replaced — save a '
                'snapshot first if you need it.\n\nRoll back now?'):
            self.log('rollback cancelled')
            return 'rollback cancelled'
        return self._snapshot_load(name)

    # -- On-screen keyboard (LAUNCHER-UI.md build-order step 5) --

    def _keys_base(self):
        """sweet-keys.py on the runner's own --mon endpoint, falling
        back to OUTDIR/mon.txt like the other QMP tools."""
        cmd = [sys.executable, tool('sweet-keys.py')]
        if self.mon:
            cmd += ['--mon', self.mon]
        return cmd + ['--outdir', self.outdir]

    def keyboard_key(self, name):
        """Send one key via a short-lived `sweet-keys.py KEY` call.
        Returns True when the tool ran clean. One call per key on
        purpose: the standalone panel's persistent `--stdin` pipe
        would hold a second QMP client open while the runner polls
        status or pauses, and QMP takes one client at a time. The
        key name is whatever OskModel emitted ('a', 'A', '!', 'ret',
        'backspace', 'left' ...) — sweet-keys.py resolves it to the
        qcode(s) and holds shift inside the one send-key call."""
        ok, _ = self._call(self._keys_base() + [name], 'keyboard key')
        self._key_ok = ok
        return ok

    def keyboard_hide(self):
        """Hide key: tap outside the text field with sweet-input.py,
        the same gesture a user makes (see docs/ONSCREEN-KEYBOARD.md).
        The tap coordinates are the panel default from sweet-osk.py;
        a tap that lands on something tappable is the known risk."""
        cmd = [sys.executable, tool('sweet-input.py')]
        if self.mon:
            cmd += ['--mon', self.mon]
        cmd += ['--outdir', self.outdir, '--panel', self.panel,
                'tap', str(self.hide_xy[0]), str(self.hide_xy[1])]
        ok, _ = self._call(cmd, 'keyboard hide')
        self._key_ok = ok
        return ok

    def keyboard_press(self, action):
        """One tap on the on-screen keyboard. Returns the status line
        for the panel. Shift/page taps never touch the guest, so they
        report the state machine's string; a failed key send reports
        the failure instead."""
        if self.osk is None:
            return 'keyboard unavailable — sweet-osk.py not found'
        self._key_ok = True
        status = self.osk.press(action)
        if not self._key_ok:
            return 'key failed — see the log pane'
        return status

    def osk_rows(self):
        """The keyboard rows for the current page, or [] when the
        keyboard is unavailable. Each row is (label, action) pairs."""
        return self.osk.rows() if self.osk is not None else []

    def osk_shift_label(self):
        """The shift key's label for the current shift state."""
        return self.osk.shift_label() if self.osk is not None else 'shift'

    def osk_repeat_keys(self):
        """Keys that repeat while held (backspace, arrows)."""
        if self._osk_mod is not None:
            return self._osk_mod.REPEAT_KEYS
        return {'backspace', 'left', 'right', 'up', 'down'}

    # -- Files + clipboard (LAUNCHER-UI.md build-order step 6) --

    def _ctl_base(self):
        """sweetctl.py on the runner's own --mon / --outdir, so the
        file send and the clipboard share the runner's QMP session —
        no second monitor client, and the bridge socket defaults to
        OUTDIR/bridge.sock like every sibling tool."""
        cmd = [sys.executable, tool('sweetctl.py')]
        if self.mon:
            cmd += ['--mon', self.mon]
        return cmd + ['--outdir', self.outdir]

    def bridge_status(self):
        """Ping the guest bridge. Returns (answered, line). The panel
        calls this on open and on Refresh: while the sweetbridge
        helper does not answer, send / copy / paste stay disabled and
        the line says so in plain words instead of failing one call
        at a time."""
        ok, text = self._call(self._ctl_base() + ['ping'], 'bridge ping')
        self.bridge_ok = ok
        if not ok:
            self.bridge_line = ('guest helper not installed yet — '
                                'file send and clipboard are disabled')
            return False, self.bridge_line
        m = re.search(r'guest bridge ok \(version ([^)]+)\)', text)
        self.bridge_line = (f'guest bridge ok (version {m.group(1)})'
                            if m else 'guest bridge ok')
        return True, self.bridge_line

    def _bridge_gate(self):
        """The ping-first gate every Files action uses: (True, '') when
        the helper answers, (False, gate message) when it does not.
        file-put / clip-set / clip-get would ping internally and exit
        2 anyway — the panel pings once up front so the gate is one
        message, not one failure per button."""
        ok, line = self.bridge_status()
        return ok, '' if ok else line

    def files_send(self, path):
        """Send one host file to the guest. Returns the status line.
        A blank path, a missing file or a directory never reaches the
        tool — sweetctl would refuse those too, but the panel says so
        before the bridge ping. On success the line carries the guest
        destination sweetctl prints."""
        path = (path or '').strip()
        if not path:
            self.log('file send refused: pick a file first')
            return 'pick a file to send first'
        if not os.path.isfile(path):
            self.log(f'file send refused: not a file: {path}')
            return f'not a file: {path}'
        ok, gate = self._bridge_gate()
        if not ok:
            return gate
        ok, text = self._call(self._ctl_base() + ['file-put', path],
                              'file send')
        if not ok:
            return 'file send failed — see the log pane'
        m = re.search(r'file-put (\S+) -> (\S+) \((\d+) bytes', text)
        if m:
            self.last_file = m.group(2)
            return (f'sent {m.group(1)} → {m.group(2)} '
                    f'({m.group(3)} bytes)')
        return 'file sent (see the log pane for the destination)'

    def clip_set(self, text):
        """Copy host text onto the guest pasteboard. Returns the
        status line. Blank text never reaches the tool."""
        text = text or ''
        if not text.strip():
            self.log('clipboard copy refused: type text first')
            return 'type text to copy first'
        ok, gate = self._bridge_gate()
        if not ok:
            return gate
        ok, _ = self._call(self._ctl_base() + ['clip-set', text],
                           'clipboard copy')
        if not ok:
            return 'clipboard copy failed — see the log pane'
        return 'clipboard set on guest'

    def clip_get(self):
        """Paste from the guest pasteboard. Returns the status line
        and stores the text in last_clip (None on failure). The tool
        prints the text, so leading/trailing whitespace is lost —
        the exact-bytes form is `sweetctl clip-get --out FILE`."""
        ok, gate = self._bridge_gate()
        if not ok:
            self.last_clip = None
            return gate
        ok, text = self._call(self._ctl_base() + ['clip-get'],
                              'clipboard paste')
        if not ok:
            self.last_clip = None
            return 'clipboard paste failed — see the log pane'
        self.last_clip = text
        if not text:
            return 'guest clipboard is empty'
        return 'pasted from guest'


def build_window(model):
    """Tkinter window over a RunnerModel. Imported lazily so the model
    tests never need a display."""
    import tkinter as tk
    from tkinter import messagebox, scrolledtext

    root = tk.Tk()
    root.title('Sweet Runner')
    status_var = tk.StringVar(value='guest status unknown — press Status')

    def log_line(line):
        pane.configure(state='normal')
        pane.insert('end', line + '\n')
        pane.see('end')
        pane.configure(state='disabled')

    model.log = log_line
    model.confirm = lambda msg: messagebox.askyesno('Sweet Runner', msg)

    bar = tk.Frame(root)
    bar.pack(fill='x', padx=8, pady=8)
    play_btn = tk.Button(bar, text='Pause', width=8)

    def do_play_pause():
        play_btn.configure(text=model.play_pause())
        status_var.set('paused' if model.paused else 'running')

    def do_reset():
        status_var.set(model.reset())

    def do_shot():
        status_var.set(model.screenshot())

    def do_status():
        status_var.set(model.status())
        play_btn.configure(text='Play' if model.paused else 'Pause')

    def do_bundle():
        status_var.set(model.log_bundle())

    def do_snapshots():
        names = model.snapshots_list()
        if names is None:
            status_var.set('snapshots failed — see the log pane')
            return
        win = tk.Toplevel(root)
        win.title('Snapshots')
        tk.Label(win, text='Newest snapshot is the last known good. '
                 'Load / Rollback replace the guest\'s current state.',
                 anchor='w').pack(fill='x', padx=8, pady=(8, 4))
        listbox = tk.Listbox(win, height=8, width=48)
        listbox.pack(fill='x', padx=8, pady=4)

        def refresh_list():
            listbox.delete(0, 'end')
            for name in model.snapshots:
                label = name
                if name == model.last_known_good:
                    label += ' (last known good)'
                listbox.insert('end', label)

        def selected():
            sel = listbox.curselection()
            if not sel:
                return None
            return listbox.get(sel[0]).replace(
                ' (last known good)', '')

        def do_refresh():
            model.snapshots_list()
            refresh_list()
            status_var.set(f'{len(model.snapshots)} snapshot(s)')

        def do_save():
            name = name_var.get().strip()
            status_var.set(model.snapshot_save(name))
            refresh_list()

        def do_load():
            name = selected()
            if name is None:
                status_var.set('pick a snapshot to load')
                return
            status_var.set(model.snapshot_load(name))
            play_btn.configure(text='Play' if model.paused else 'Pause')
            refresh_list()

        def do_delete():
            name = selected()
            if name is None:
                status_var.set('pick a snapshot to delete')
                return
            status_var.set(model.snapshot_delete(name))
            refresh_list()

        def do_rollback():
            status_var.set(model.snapshot_rollback())
            play_btn.configure(text='Play' if model.paused else 'Pause')
            refresh_list()

        refresh_list()
        save_row = tk.Frame(win)
        save_row.pack(fill='x', padx=8, pady=4)
        tk.Label(save_row, text='New snapshot:', anchor='w').pack(
            side='left')
        name_var = tk.StringVar()
        tk.Entry(save_row, textvariable=name_var, width=20).pack(
            side='left', padx=4)
        tk.Button(save_row, text='Save', width=8,
                  command=do_save).pack(side='left', padx=2)
        btns = tk.Frame(win)
        btns.pack(fill='x', padx=8, pady=(4, 8))
        tk.Button(btns, text='Load', width=8,
                  command=do_load).pack(side='left', padx=2)
        tk.Button(btns, text='Delete', width=8,
                  command=do_delete).pack(side='left', padx=2)
        tk.Button(btns, text='Rollback to last known good', width=26,
                  command=do_rollback).pack(side='left', padx=2)
        tk.Button(btns, text='Refresh', width=8,
                  command=do_refresh).pack(side='left', padx=2)

    def do_keyboard():
        if model.osk is None:
            status_var.set('keyboard unavailable — sweet-osk.py not found')
            return
        win = tk.Toplevel(root)
        win.title('Keyboard')
        tk.Label(win, text='Hardware key events via sweet-keys.py — '
                 'the guest keyboard is never tapped.',
                 anchor='w').pack(fill='x', padx=8, pady=(8, 4))
        key_status = tk.StringVar(value='ready')
        tk.Label(win, textvariable=key_status, anchor='w').pack(
            fill='x', padx=8, pady=(0, 4))
        frame = tk.Frame(win)
        frame.pack(fill='both', expand=True, padx=6, pady=6)
        buttons = {}  # action -> button widget
        repeat_after = {'id': None}

        def label_for(label, action):
            return {'left': '◀', 'right': '▶', 'up': '▲', 'down': '▼',
                    'backspace': '⌫', 'ret': '⏎'}.get(action, label)

        def refresh():
            # Rebuild the rows when the page changed; otherwise just
            # update the shift key's label.
            current = [a for row in model.osk_rows() for _, a in row]
            if set(current) != set(buttons):
                for widget in frame.winfo_children():
                    widget.destroy()
                buttons.clear()
                build_rows()
                return
            shift_btn = buttons.get('shift')
            if shift_btn is not None:
                shift_btn.config(text=model.osk_shift_label())

        def build_rows():
            for row in model.osk_rows():
                rowf = tk.Frame(frame)
                rowf.pack(fill='x')
                for label, action in row:
                    width = 9 if action == 'space' else 4
                    btn = tk.Button(rowf,
                                    text=model.osk_shift_label()
                                    if action == 'shift'
                                    else label_for(label, action),
                                    width=width, height=2)
                    btn.pack(side='left', padx=2, pady=2)
                    btn.bind('<ButtonPress-1>',
                             lambda e, a=action: press(a))
                    btn.bind('<ButtonRelease-1>',
                             lambda e: stop_repeat())
                    buttons[action] = btn

        def stop_repeat():
            if repeat_after['id'] is not None:
                win.after_cancel(repeat_after['id'])
                repeat_after['id'] = None

        def repeat(action):
            key_status.set(model.keyboard_press(action))
            refresh()
            repeat_after['id'] = win.after(
                100, lambda: repeat(action))

        def press(action):
            key_status.set(model.keyboard_press(action))
            status_var.set(key_status.get())
            refresh()
            if action in model.osk_repeat_keys():
                repeat_after['id'] = win.after(
                    500, lambda: repeat(action))

        build_rows()
        win.protocol('WM_DELETE_WINDOW',
                     lambda: (stop_repeat(), win.destroy()))

    def do_settings():
        settings = model.settings_show()
        if settings is None:
            status_var.set('settings failed — see the log pane')
            return
        win = tk.Toplevel(root)
        win.title('Settings')
        tk.Label(win, text='RAM, vCPUs and panel need a restart — '
                 're-boot with qemu-sweet.py after saving.',
                 anchor='w').pack(fill='x', padx=8, pady=(8, 4))
        args_var = tk.StringVar(value='qemu-args: …')
        tk.Label(win, textvariable=args_var, anchor='w',
                 wraplength=480, justify='left').pack(
                     fill='x', padx=8, pady=(0, 4))
        vars_ = {}
        grid = tk.Frame(win)
        grid.pack(fill='x', padx=8, pady=4)
        for row, key in enumerate(SETTINGS_ORDER):
            tk.Label(grid, text=key, anchor='w', width=10).grid(
                row=row, column=0, sticky='w')
            value = settings.get(key)
            if key == 'gpu':
                var = tk.BooleanVar(value=bool(value))
                tk.Checkbutton(grid, variable=var).grid(
                    row=row, column=1, sticky='w')
            elif key in SETTINGS_CHOICES:
                var = tk.StringVar(value=str(value))
                tk.OptionMenu(grid, var, *SETTINGS_CHOICES[key]).grid(
                    row=row, column=1, sticky='w')
            else:
                var = tk.StringVar(value=str(value))
                tk.Entry(grid, textvariable=var, width=16).grid(
                    row=row, column=1, sticky='w')
            vars_[key] = var

        def refresh_args():
            args_var.set('qemu-args: ' + model.settings_qemu_args())

        def do_save():
            changed, failed = [], []
            for key, var in vars_.items():
                if key == 'gpu':
                    new = bool(var.get())
                    if new == bool(settings.get(key)):
                        continue
                    ok, _ = model.settings_set(
                        key, 'true' if new else 'false')
                else:
                    if str(settings.get(key)) == var.get():
                        continue
                    ok, _ = model.settings_set(key, var.get())
                if ok:
                    changed.append(key)
                else:
                    failed.append(key)
            if failed:
                status_var.set('settings: failed to save '
                               + ', '.join(failed)
                               + ' — see the log pane')
            elif changed:
                status_var.set('settings saved: ' + ', '.join(changed)
                               + ' — RAM/vCPUs/panel need a re-boot')
                refresh_args()
            else:
                status_var.set('settings unchanged')
            if not failed:
                win.destroy()

        def do_reset_settings():
            if model.settings_reset():
                status_var.set('settings reset to defaults — '
                               'RAM/vCPUs/panel need a re-boot')
                win.destroy()
            else:
                status_var.set('settings reset failed — see the log pane')

        btns = tk.Frame(win)
        btns.pack(fill='x', padx=8, pady=(4, 8))
        tk.Button(btns, text='Save', width=8,
                  command=do_save).pack(side='left', padx=2)
        tk.Button(btns, text='Reset to defaults', width=16,
                  command=do_reset_settings).pack(side='left', padx=2)
        tk.Button(btns, text='Cancel', width=8,
                  command=win.destroy).pack(side='left', padx=2)
        refresh_args()

    def do_files():
        win = tk.Toplevel(root)
        win.title('Files')
        tk.Label(win, text='Files and clipboard go to the guest over the '
                 'bridge channel (sweetctl.py) — the helper must answer '
                 'ping first.', anchor='w').pack(
                     fill='x', padx=8, pady=(8, 4))
        bridge_var = tk.StringVar(value='checking the guest bridge…')
        tk.Label(win, textvariable=bridge_var, anchor='w').pack(
            fill='x', padx=8, pady=(0, 4))
        file_var = tk.StringVar()
        clip_var = tk.StringVar()
        file_status = tk.StringVar(value='ready')

        def refresh_bridge():
            ok, line = model.bridge_status()
            bridge_var.set(line)
            state = 'normal' if ok else 'disabled'
            for btn in (send_btn, copy_btn, paste_btn):
                btn.configure(state=state)
            if not ok:
                file_status.set('guest helper not installed yet')

        send_row = tk.Frame(win)
        send_row.pack(fill='x', padx=8, pady=4)
        tk.Label(send_row, text='Host file:', anchor='w').pack(side='left')
        tk.Entry(send_row, textvariable=file_var, width=40).pack(
            side='left', padx=4)

        def do_browse():
            from tkinter import filedialog
            picked = filedialog.askopenfilename(title='Send a file to the guest')
            if picked:
                file_var.set(picked)

        def do_send():
            file_status.set(model.files_send(file_var.get()))

        def do_copy():
            file_status.set(model.clip_set(clip_var.get()))

        def do_paste():
            status = model.clip_get()
            file_status.set(status)
            if model.last_clip is not None:
                clip_var.set(model.last_clip)

        tk.Button(send_row, text='Browse…', width=9,
                  command=do_browse).pack(side='left', padx=2)
        send_btn = tk.Button(send_row, text='Send to guest', width=13,
                             command=do_send)
        send_btn.pack(side='left', padx=2)
        clip_row = tk.Frame(win)
        clip_row.pack(fill='x', padx=8, pady=4)
        tk.Label(clip_row, text='Clipboard:', anchor='w').pack(side='left')
        tk.Entry(clip_row, textvariable=clip_var, width=40).pack(
            side='left', padx=4)
        copy_btn = tk.Button(clip_row, text='Copy to guest', width=13,
                             command=do_copy)
        copy_btn.pack(side='left', padx=2)
        paste_btn = tk.Button(clip_row, text='Paste from guest', width=15,
                              command=do_paste)
        paste_btn.pack(side='left', padx=2)
        tk.Label(win, textvariable=file_status, anchor='w').pack(
            fill='x', padx=8, pady=(0, 4))
        tk.Button(win, text='Refresh bridge', width=14,
                  command=refresh_bridge).pack(anchor='w', padx=8, pady=(0, 8))
        refresh_bridge()

    play_btn.configure(command=do_play_pause)
    play_btn.pack(side='left', padx=2)
    tk.Button(bar, text='Reset', width=8, command=do_reset).pack(side='left', padx=2)
    tk.Button(bar, text='Screenshot', width=10, command=do_shot).pack(side='left', padx=2)
    tk.Button(bar, text='Status', width=8, command=do_status).pack(side='left', padx=2)
    tk.Button(bar, text='Log bundle', width=10, command=do_bundle).pack(side='left', padx=2)
    tk.Button(bar, text='Snapshots', width=10, command=do_snapshots).pack(side='left', padx=2)
    tk.Button(bar, text='Keyboard', width=9, command=do_keyboard).pack(side='left', padx=2)
    tk.Button(bar, text='Files', width=8, command=do_files).pack(side='left', padx=2)
    tk.Button(bar, text='Settings', width=8, command=do_settings).pack(side='left', padx=2)

    tk.Label(root, textvariable=status_var, anchor='w').pack(
        fill='x', padx=8, pady=(0, 4))
    pane = scrolledtext.ScrolledText(root, state='disabled', height=20, width=90)
    pane.pack(fill='both', expand=True, padx=8, pady=(0, 8))
    log_line('Sweet Runner — transport bar over sweet-runner.py, '
             'sweet-reset.py, sweet-shot.py, sweet-log-bundle.py.')
    log_line('Settings panel over sweet-settings.py; Snapshots panel '
             'over sweet-runner.py snapshot-*; Keyboard panel over '
             'sweet-keys.py via sweet-osk.py; Files panel over '
             'sweetctl.py file-put / clip-set / clip-get, gated on the '
             'guest bridge answering ping.')
    return root


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=r'D:\ios\run\out')
    ap.add_argument('--rundir', help='run dir for Reset (default: --outdir)')
    ap.add_argument('--settings', help='settings file (default: '
                    'sweet-settings.json next to the tools)')
    ap.add_argument('--panel', metavar='WxH', default='1125x2436',
                    help='panel geometry for the keyboard Hide tap '
                    '(default 1125x2436)')
    ap.add_argument('--hide-xy', metavar='X,Y', default='562,300',
                    help='where the keyboard Hide key taps, in panel '
                    'pixels (default 562,300)')
    ap.add_argument('--dry-run', action='store_true',
                    help='print each command instead of running it')
    a = ap.parse_args()
    try:
        hide_xy = tuple(int(v) for v in a.hide_xy.split(','))
        assert len(hide_xy) == 2
    except (ValueError, AssertionError):
        ap.error('--hide-xy must be X,Y')

    if a.dry_run:
        def dry(cmd):
            return 0, '(dry-run)', ''
        model = RunnerModel(run=dry, log=print, mon=a.mon,
                            outdir=a.outdir, rundir=a.rundir,
                            settings_file=a.settings, panel=a.panel,
                            hide_xy=hide_xy)
    else:
        model = RunnerModel(mon=a.mon, outdir=a.outdir, rundir=a.rundir,
                            settings_file=a.settings, panel=a.panel,
                            hide_xy=hide_xy)

    if a.dry_run:
        # Exercise the wiring once without a display or a guest.
        print('play/pause ->', model.play_pause())
        print('status ->', model.status())
        print('screenshot ->', model.screenshot())
        print('log bundle ->', model.log_bundle())
        print('snapshots list ->', model.snapshots_list())
        print('keyboard a ->', model.keyboard_press('a'))
        print('keyboard shift+a ->', model.keyboard_press('shift'),
              model.keyboard_press('a'))
        print('keyboard hide ->', model.keyboard_press('hide'))
        print('bridge ping ->', model.bridge_status())
        print('file send ->', model.files_send(__file__))
        print('clipboard copy ->', model.clip_set('hello from the runner'))
        print('clipboard paste ->', model.clip_get(), repr(model.last_clip))
        print('settings show ->', model.settings_show())
        print('settings qemu-args ->', model.settings_qemu_args())
        print('reset ->', model.reset())
        return 0

    root = build_window(model)
    root.mainloop()
    return 0


if __name__ == '__main__':
    sys.exit(main())
