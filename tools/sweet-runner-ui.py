#!/usr/bin/env python3
"""Runner window skeleton: Play/Pause, Reset, Screenshot over the CLI tools.

  sweet-runner-ui.py [--mon tcp:127.0.0.1:PORT] [--outdir DIR] [--rundir DIR]
                     [--dry-run]

This is the M3 `ios-sweet-runner` skeleton, build-order step 1 from
docs/LAUNCHER-UI.md: a window shell + transport bar over the existing
tools. It is a host-side prototype in Tkinter (the same step-1
approach as tools/sweet-osk.py); the v1.0 Windows window is WinUI 3,
but the button-to-tool mapping, the status line and the log pane are
the same either way, so this prototype proves them without a Windows
host. The window never talks QMP itself and never re-implements a
tool: every button shells out to the tool and shows its stdout/stderr
in the log pane. If a tool is missing or exits non-zero, the button
shows the error, it does not guess.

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

The Settings, Snapshots and Files areas from the design note are
build-order steps 2, 3 and 6 and are not in this skeleton; the buttons
for them are absent rather than dead, so nothing promises what is not
built. The on-screen keyboard (step 5) stays the standalone
tools/sweet-osk.py panel until the window can share one QMP session.

--dry-run prints the command each button would run instead of running
it, for testing the wiring without a guest. No display is needed for
the model tests in test_sweet_runner_ui.py.
"""
import argparse
import ntpath
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def tool(name):
    return os.path.join(HERE, name)


class RunnerModel:
    """The window's state machine. Pure logic, no tkinter, so the tests
    can drive it without a display. `run` receives a command list and
    returns (returncode, stdout, stderr); `log` receives each line for
    the log pane. `confirm` is called before the destructive Reset and
    must return True to proceed."""

    def __init__(self, run=None, log=None, confirm=None, mon=None,
                 outdir=r'D:\ios\run\out', rundir=None):
        self.run = run or self._run
        self.log = log or (lambda line: None)
        self.confirm = confirm or (lambda msg: True)
        self.mon = mon
        self.outdir = outdir
        self.rundir = rundir or outdir
        self.paused = False
        self.last_shot = None
        self.last_bundle = None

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
    model.confirm = lambda msg: messagebox.askyesno('Reset to clean', msg)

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

    play_btn.configure(command=do_play_pause)
    play_btn.pack(side='left', padx=2)
    tk.Button(bar, text='Reset', width=8, command=do_reset).pack(side='left', padx=2)
    tk.Button(bar, text='Screenshot', width=10, command=do_shot).pack(side='left', padx=2)
    tk.Button(bar, text='Status', width=8, command=do_status).pack(side='left', padx=2)
    tk.Button(bar, text='Log bundle', width=10, command=do_bundle).pack(side='left', padx=2)

    tk.Label(root, textvariable=status_var, anchor='w').pack(
        fill='x', padx=8, pady=(0, 4))
    pane = scrolledtext.ScrolledText(root, state='disabled', height=20, width=90)
    pane.pack(fill='both', expand=True, padx=8, pady=(0, 8))
    log_line('Sweet Runner — transport bar over sweet-runner.py, '
             'sweet-reset.py, sweet-shot.py, sweet-log-bundle.py.')
    log_line('Settings / Snapshots / Files are later build-order steps; '
             'this skeleton only promises the buttons it shows.')
    return root


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=r'D:\ios\run\out')
    ap.add_argument('--rundir', help='run dir for Reset (default: --outdir)')
    ap.add_argument('--dry-run', action='store_true',
                    help='print each command instead of running it')
    a = ap.parse_args()

    if a.dry_run:
        def dry(cmd):
            return 0, '(dry-run)', ''
        model = RunnerModel(run=dry, log=print, mon=a.mon,
                            outdir=a.outdir, rundir=a.rundir)
    else:
        model = RunnerModel(mon=a.mon, outdir=a.outdir, rundir=a.rundir)

    if a.dry_run:
        # Exercise the wiring once without a display or a guest.
        print('play/pause ->', model.play_pause())
        print('status ->', model.status())
        print('screenshot ->', model.screenshot())
        print('log bundle ->', model.log_bundle())
        print('reset ->', model.reset())
        return 0

    root = build_window(model)
    root.mainloop()
    return 0


if __name__ == '__main__':
    sys.exit(main())
