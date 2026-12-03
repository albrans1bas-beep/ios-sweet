#!/usr/bin/env python3
"""Runner window skeleton: Play/Pause, Reset, Screenshot over the CLI tools.

  sweet-runner-ui.py [--mon tcp:127.0.0.1:PORT] [--outdir DIR] [--rundir DIR]
                     [--settings FILE] [--panel WxH] [--hide-xy X,Y]
                     [--image-dir DIR] [--wsl-tools DIR] [--dry-run]

This is the M3 `ios-sweet-runner` skeleton, build-order steps 1, 2, 3,
4, 5, 6 and 7 from docs/LAUNCHER-UI.md: a window shell + transport bar over
the existing tools, a Settings panel over `sweet-settings.py`, a
Snapshots panel over `sweet-runner.py snapshot-*`, a one-click
log bundle export, a QEMU-log tail in the log pane, an on-screen
keyboard panel folded in from
`tools/sweet-osk.py`, a Files panel over `sweetctl.py file-put` /
`clip-set` / `clip-get` (drag-and-drop + clipboard, gated on the
`sweetbridge` helper answering `ping`), and an IPSW wizard panel
(`docs/IPSW-WIZARD.md`) that downloads the CI-built image or builds
one under WSL2, then hands the three files to the main window. It is a host-side prototype in Tkinter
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
- QEMU log tail = the log pane itself (LAUNCHER-UI.md build-order step
  4, second half): "QEMU log" prints the last 50 lines of
  `<rundir>/qemu.log` (the `-D` log `qemu-sweet.py` writes) into the
  pane, "Serial log" the last 50 of `<rundir>/serial.txt` (the guest's
  own output, where panics appear), and "Errors only" keeps only the
  lines matching panic / error / fail / corrupt / unhandled. A
  missing log is reported ("no QEMU log yet — start the guest
  first"), never a crash; the tail reads at most the last 128 KiB, so
  a multi-megabyte `-d int` log cannot stall the window.
- Boot report = `sweet-boot-report.py` (LAUNCHER-UI.md build-order step
  4, third part: the W7 boot-time report in the UI): "Boot report"
  runs the tool over `<rundir>/serial.txt` and `<rundir>/qemu.log`
  (whichever exist) plus `metrics.json` when it is there, prints the
  boot timeline — kernel start, panel, launchd, SpringBoard, first
  frame, first input, app exec — with the counts (touches, framebuffer
  swaps, app execs, panics) into the log pane, and the counts land in
  the status line. No boot logs yet is reported, never a crash; a
  panic in the log is named in the status line.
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
panel refuses a bad name without calling the tool. Below the list, an
offline-recovery section rolls the overlay disk back to the newest
snapshot with `sweet-rollback.py` — the R9 path when the VM is wedged
or stopped and QMP cannot help; the panel opens even when the snapshot
list fails, so that button stays reachable with QEMU down. The tool
refuses while QEMU is still running, and the next boot takes
`--loadvm <name>` (or `--resume`).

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

Host keys (W5 host keyboard passthrough): a "Host keys" toggle in the
transport bar forwards the physical keyboard to the guest — when it
is on, a key pressed while the runner window has focus is one
short-lived `sweet-keys.py KEY` call on the runner's own `--mon`,
exactly the call the Keyboard panel makes, so no second QMP client
and no persistent `--stdin` pipe. Off by default: with it off the
window never sends a key, so typing into a panel entry field (a
snapshot name, the clipboard box, a settings value) stays local.
Printable characters go as themselves (`sweet-keys.py` holds shift
for capitals and shifted symbols), Return / BackSpace / Tab / Esc /
arrows / Home / End / PgUp / PgDn / Delete / F1–F12 by name, and
Ctrl+letter / Alt+letter as one combo call. A bare modifier press
and an unknown key are ignored silently. A key pressed while a
button has focus and that button would act on it (space / Return)
stays with the button — the window never double-acts a keypress.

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

IPSW wizard (docs/LAUNCHER-UI.md build-order step 7, design note
docs/IPSW-WIZARD.md): a "Wizard" button opens the first-run screen.
Path B first: it checks via `gh` whether the user's own private repo
has an `ios-rootfs` image artifact and downloads it plus the kernel
from `kernel-latest` (the image downloads as rootfs.img.gz and is
extracted to a temporary name, then renamed into place). Path A
second: the six CI rootfs.yml build steps, run one at a time inside
WSL2 from the repo checkout (`--wsl-tools`, the checkout root as
WSL2 sees it), each skippable when its output already exists, each
failure naming the step and its fix. Every path-A step now has a
standalone tool — the DSC patch is wired to
tools/sweet-dsc-patch.py (it mounts the HFS+ image itself, like CI),
and the dmg extract to tools/sweet-dmgs.py — so the wizard never
reports "no tool yet" for a build step. The wizard checks the budget (≥ 20 GB free,
build well over an hour, first cold boot ~38 min), the pinned QEMU
(11.1.0) and the WSL2 prerequisites (hfsplus, FUSE, loop mounts,
sudo) before promising path A; when the three files exist, the
handoff prints the exact qemu-sweet.py boot command.

--dry-run prints the command each button would run instead of running
it, for testing the wiring without a guest. No display is needed for
the model tests in test_sweet_runner_ui.py.
"""
import argparse
import gzip
import importlib.util
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Display order for the Settings panel, and the choice lists for the
# keys that take one of a fixed set. The tool still validates on save,
# so these lists are presentation only — a drift shows up as a failed
# save, never as a silently written bad value.
# IPSW wizard (docs/LAUNCHER-UI.md build-order step 7, design note
# docs/IPSW-WIZARD.md): the first-run screen that turns the user's own
# IPSW into a bootable image on their Windows machine, then hands the
# three files (payload.bin, rootfs.img, kernel) to the main window.
# Path B first (download the CI-built image from the user's own private
# repo — the rootfs.yml run's `ios-rootfs` artifact, uploaded only when
# the run is dispatched with `keep_image: true`), path A second (build
# under WSL2, the CI rootfs.yml flow step for step). The wizard never
# re-implements a step: every path-A step shells out to the repo tool
# (ipswbin, sweet-dmgs.py, sweet-dsc-patch.py, mkiosroot.sh,
# sweet-root-tweaks.py, mkadt.py, mkpayload.py)
# inside WSL2. The IPSW and the built image never leave the
# user's machine; the only network traffic is the IPSW download from
# Apple and the `gh` fetch of the user's own CI artifacts.
WIZARD_REPO = 'albrans1bas-beep/ios-sweet'
WIZARD_DEVICE = 'iPhone10,3'
WIZARD_BUILD = '20H392'
WIZARD_QEMU_VERSION = '11.1.0'
WIZARD_QEMU_INSTALLER = 'qemu-w64-setup-20260811.exe'
WIZARD_MIN_FREE_GB = 20
WIZARD_IMAGE_ARTIFACT = 'ios-rootfs'
# The boot-args mkpayload.py packs, verbatim from the rootfs.yml smoke
# step (the QUICKSTART cmdline differs — it has sweet_nosave and no
# sweet_sample_names — so the CI one is the one the wizard trusts).
WIZARD_CMDLINE = ('rd=vroot0 debug=0xc serial=3 cpus=2 keepsyms=1 '
                  'unentitled_ios_sim_launch ignition_level=1 '
                  'launchd_unsecure_cache=1 launchd_ios_sessions=1 '
                  'sweetvio_test=1 sweetfb_noconsole=1 sweetproc_dump=600 '
                  'sweet_exit_trace=1 sweet_sample=450 '
                  'sweet_sample_names=SpringBoard,MobileGestaltHel,lsd,'
                  'cfprefsd,containermanager,launchd,backboardd '
                  'sweet_nosync=1 -enable_kprintf_spam -noprogress wdt=-1')
# Path-A steps, in build order. `output` is the file (relative to the
# image dir) whose existence means the step is done and skippable;
# `marker` is a wizard-owned file for steps that modify rootfs.img in
# place (the tweaks have no output of their own, and
# sweet-root-tweaks.py is idempotent, so re-running is safe — the
# marker only records that it already ran). `needs` is the earlier
# steps whose outputs must exist first. `tool` is False where no
# standalone tool exists yet — the wizard refuses those steps and
# names the follow-up instead of guessing.
WIZARD_STEPS = (
    {'key': 'ipsw', 'name': 'Download the IPSW',
     'output': 'ipsw.ipsw', 'marker': None, 'needs': (),
     'tool': True,
     'fix': 'check the network and that the ipsw tool can reach Apple — '
            'the IPSW stays cached, so a retry resumes here'},
    {'key': 'dmgs', 'name': 'Extract the three OS dmgs',
     'output': 'dmgs/OS.dmg', 'marker': None, 'needs': ('ipsw',),
     'tool': True,
     'fix': 'sweet-dmgs.py needs a complete IPSW — exit 1 means a dmg '
            'is missing from BuildManifest.plist, exit 2 means the '
            'IPSW is not a readable zip/plist; re-run the download '
            'step'},
    {'key': 'root', 'name': 'Build the HFS+ root',
     'output': 'rootfs.img', 'marker': None, 'needs': ('dmgs',),
     'tool': True,
     'fix': 'mkiosroot.sh needs apfs-fuse, hfsprogs, loop mounts and '
            'sudo inside WSL2 — see docs/TROUBLESHOOTING.md'},
    {'key': 'tweaks', 'name': 'Apply SWEET root tweaks',
     'output': None, 'marker': '.wizard-tweaks-done',
     'needs': ('root',), 'tool': True,
     'fix': 'the image must mount as HFS+ under WSL2 — check hfsplus '
            'and that no other process holds the loop mount'},
    {'key': 'dsc', 'name': 'Patch the DSC',
     'output': None, 'marker': '.wizard-dsc-done',
     'needs': ('tweaks',), 'tool': True,
     'fix': 'sweet-dsc-patch.py mounts rootfs.img itself — exit 1 '
            'means a patch was refused (unknown prologue, or no cache '
            'mapping covers a vaddr), exit 2 means the image would not '
            'mount (need loop mounts + hfsplus in WSL2)'},
    {'key': 'payload', 'name': 'Pack the payload',
     'output': 'payload.bin', 'marker': None,
     'needs': ('dsc',), 'tool': True,
     'fix': 'mkadt.py / mkpayload.py run in the checkout — check the '
            'kernel was downloaded first (path B) and the ADT built'},
)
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


# Characters sweet-keys.py --type accepts (its TYPEMAP keys): the
# printable ASCII set it can map to a qcode. Anything outside it (an
# accented letter, a currency symbol) is ignored silently by
# host_key(), never sent to fail.
_HOST_TYPEABLE = set(
    'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
    ' -=[];\',./\\`!@#$%^&*()_+{}:"<>?|~\n')


class RunnerModel:
    """The window's state machine. Pure logic, no tkinter, so the tests
    can drive it without a display. `run` receives a command list and
    returns (returncode, stdout, stderr); `log` receives each line for
    the log pane. `confirm` is called before the destructive Reset,
    snapshot Load, Delete and Rollback, and the offline overlay
    rollback, and must return True to proceed."""

    def __init__(self, run=None, log=None, confirm=None, mon=None,
                 outdir=r'D:\ios\run\out', rundir=None,
                 settings_file=None, panel='1125x2436',
                 hide_xy=(562, 300), image_dir=r'D:\ios\image',
                 wsl_tools=None):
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
        # IPSW wizard (LAUNCHER-UI.md build-order step 7): the image
        # dir holds the wizard's outputs (ipsw.ipsw, dmgs/, rootfs.img,
        # sweet-qemu.adt, payload.bin, kernel/) on the Windows side;
        # wsl_tools is the repo checkout root inside WSL2, where the
        # path-A steps run (None until the user points the wizard at
        # it — the steps refuse to run without it rather than guess).
        # ci_image is (run_id, artifact_id) once the CI image check
        # finds one; wizard_ready is the handoff paths once all three
        # files exist.
        self.image_dir = image_dir
        self.wsl_tools = wsl_tools
        self.ci_image = None
        self.wizard_ready = None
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
        # Host keyboard passthrough (W5): off by default — with it
        # off the window never sends a key, so typing into a panel
        # entry field stays local. Turned on from the "Host keys"
        # toggle in the transport bar.
        self.host_keys = False
        if self._osk_mod is not None:
            self.osk = self._osk_mod.OskModel(self.keyboard_key,
                                              self.keyboard_hide)
        else:
            self.osk = None
            self.log('on-screen keyboard unavailable: sweet-osk.py '
                     'not found next to the tools')

    def _run(self, cmd):
        # Every child pipe is decoded below as UTF-8, but a Windows
        # Python child with a redirected stdout defaults to the ANSI
        # code page (cp1252), so a non-ASCII snapshot name came back
        # mojibake (issue #40: cafe became caf + U+FFFD, and the UI
        # then used the corrupt string as the snapshot identifier).
        # Pin the child's stdio to UTF-8 so the bytes match the
        # decode. This is inert for the non-Python children that also
        # run through here (qemu, wsl), which ignore the variable,
        # and it only touches the child's environment, never the
        # parent's.
        env = dict(os.environ)
        env['PYTHONIOENCODING'] = 'utf-8'
        p = subprocess.run(cmd, encoding='utf-8', errors='replace',
                           capture_output=True, text=True, env=env)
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

    # QEMU-log tail (LAUNCHER-UI.md build-order step 4, second half):
    # the log pane shows tool output; the tail shows what QEMU and the
    # guest actually did. qemu.log is the -D log qemu-sweet.py writes
    # (TCG / guest-error traces); serial.txt is the guest's own
    # kprintf output, where panics appear. The tail reads only the
    # last 128 KiB — a -d int log can be megabytes — and the first
    # line is dropped when the read started mid-line.
    QEMU_LOG_TAIL_LINES = 50
    QEMU_LOG_TAIL_BYTES = 131072
    QEMU_LOG_ERROR_RE = re.compile(
        r'panic|error|fail|corrupt|unhandled', re.I)

    def qemu_log_path(self, source='qemu'):
        """The log file to tail, or None. The rundir wins; the outdir
        is the fallback (they are the same dir by default). A
        Windows-style rundir on a Linux dev host simply matches
        nothing, so the caller reports "no log yet" honestly."""
        name = 'serial.txt' if source == 'serial' else 'qemu.log'
        seen = set()
        for base in (self.rundir, self.outdir):
            if base in seen:
                continue
            seen.add(base)
            path = os.path.join(base, name)
            if os.path.exists(path):
                return path
        return None

    def tail_qemu_log(self, n=QEMU_LOG_TAIL_LINES, errors_only=False,
                      source='qemu'):
        """Print the last n lines of the QEMU log (or the guest serial
        log) into the log pane. Returns the status line. A missing or
        empty log is reported, never a crash; errors_only keeps only
        the panic / error / fail / corrupt / unhandled lines."""
        label = 'serial log' if source == 'serial' else 'QEMU log'
        path = self.qemu_log_path(source)
        if path is None:
            self.log(f'no {label} in {self.rundir} yet — start the '
                     'guest with qemu-sweet.py')
            return f'no {label} yet — start the guest first'
        try:
            with open(path, 'rb') as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                start = max(0, size - self.QEMU_LOG_TAIL_BYTES)
                f.seek(start)
                raw = f.read()
        except OSError as e:
            self.log(f'could not read {label} {path}: {e}')
            return f'{label} unreadable — see the log pane'
        lines = raw.decode('utf-8', 'replace').splitlines()
        if start:
            # The read started mid-line; the first fragment is not a
            # real line.
            lines = lines[1:]
        if not lines:
            self.log(f'{label} {os.path.basename(path)} is empty')
            return f'{label} is empty'
        if errors_only:
            lines = [l for l in lines
                     if self.QEMU_LOG_ERROR_RE.search(l)]
            if not lines:
                self.log(f'{label}: no error lines in the tail '
                         f'window ({os.path.basename(path)})')
                return (f'{label}: no error lines in the last '
                        f'{self.QEMU_LOG_TAIL_BYTES // 1024} KiB')
        shown = lines[-n:] if n else []
        if not shown:
            self.log(f'{label} {os.path.basename(path)} is empty')
            return f'{label} is empty'
        self.log(f'--- {label} ({os.path.basename(path)}): '
                 f'last {len(shown)} line(s) ---')
        for line in shown:
            self.log(line)
        return (f'{label}: {len(shown)} line(s) from '
                f'{os.path.basename(path)}')

    # Boot-time report (LAUNCHER-UI.md build-order step 4, third part):
    # the W7 boot report in the UI. The tool does the parsing — the
    # window only picks the logs. serial.txt carries the guest's own
    # milestones (launchd, SpringBoard, app exec); qemu.log carries
    # the QEMU-side ones; metrics.json adds boot_to_home / tap /
    # app_launch when the run wrote one. A rundir with no boot logs
    # yet is reported, never a crash, and the status line carries the
    # counts so a panic is visible without scrolling the pane.
    BOOT_REPORT_COUNT_RE = re.compile(
        r'Counts:\s*(\d+) touches, (\d+) fb swaps, '
        r'(\d+) app execs, (\d+) panics')

    def boot_report(self):
        """Run sweet-boot-report.py over the run dir logs into the log
        pane. Returns the status line."""
        logs = [p for p in (self.qemu_log_path('serial'),
                            self.qemu_log_path('qemu')) if p]
        if not logs:
            self.log('no boot logs in %s yet — start the guest with '
                     'qemu-sweet.py' % self.rundir)
            return 'no boot logs yet — start the guest first'
        cmd = [sys.executable, tool('sweet-boot-report.py')] + logs
        for base in (self.rundir, self.outdir):
            metrics = os.path.join(base, 'metrics.json')
            if os.path.exists(metrics):
                cmd += ['--metrics', metrics]
                break
        ok, text = self._call(cmd, 'boot report')
        if not ok:
            return 'boot report failed — see the log pane'
        m = self.BOOT_REPORT_COUNT_RE.search(text)
        if not m:
            return 'boot report done — see the log pane'
        summary = ('boot report: %s touch(es), %s frame(s), %s app '
                   'exec(s), %s panic(s)'
                   % (m.group(1), m.group(2), m.group(3), m.group(4)))
        if int(m.group(4)):
            summary += ' — panic in the log, see the pane'
        return summary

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

    def overlay_rollback(self):
        """Roll the overlay disk back to the newest snapshot — the R9
        recovery path when the VM is wedged or dead. Unlike
        snapshot_rollback() this is the offline tool
        (tools/sweet-rollback.py, `qemu-img snapshot -a`): QEMU must be
        stopped, guest writes after the snapshot are discarded, and the
        snapshot itself is kept. Asks first, like Load. Returns the
        status line, with the --loadvm hint for the next boot."""
        if not self.confirm(
                'Roll the overlay disk back to the newest snapshot? '
                'Guest writes after it are discarded — the snapshot '
                'itself is kept. QEMU must be stopped first; the tool '
                'refuses while it is still running.\n\n'
                'Next boot, use --loadvm <name> (or --resume) to come '
                'back with the guest already running.\n\n'
                'Roll back now?'):
            self.log('overlay rollback cancelled')
            return 'overlay rollback cancelled'
        ok, text = self._call(
            [sys.executable, tool('sweet-rollback.py'),
             '--rundir', self.rundir, 'rollback', '--newest', '--force'],
            'overlay rollback')
        if not ok:
            if 'QEMU is still running' in text:
                return ('overlay rollback refused — QEMU is still '
                        'running; stop it first')
            if 'holds no snapshots' in text:
                return 'no snapshots to roll back to'
            return 'overlay rollback failed — see the log pane'
        m = re.search(r"is back at '([^']+)'", text)
        self.paused = False
        if m:
            return (f"overlay rolled back to {m.group(1)} — next boot: "
                    f"--loadvm {m.group(1)} (or --resume)")
        return 'overlay rolled back — next boot: --loadvm (or --resume)'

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

    # -- Host keyboard passthrough (W5) --
    #
    # The listener sweet-keys.py's --stdin was written for: the
    # runner window itself. A physical key pressed while the window
    # has focus becomes one short-lived `sweet-keys.py KEY` call —
    # the same call keyboard_key() makes for the on-screen panel —
    # so no second QMP client and no persistent pipe.

    # Tk keysym -> sweet-keys.py name, for keys with no printable
    # character. Delete is in sweet-keys.py's KEYMAP, so it resolves.
    HOST_KEYSYMS = {
        'Return': 'ret', 'BackSpace': 'backspace', 'Tab': 'tab',
        'Escape': 'esc', 'Left': 'left', 'Right': 'right',
        'Up': 'up', 'Down': 'down', 'Home': 'home', 'End': 'end',
        'Prior': 'pgup', 'Next': 'pgdn', 'Delete': 'delete',
        'space': 'space',
    }
    for _i in range(1, 13):
        HOST_KEYSYMS[f'F{_i}'] = f'f{_i}'

    # Bare modifiers and lock keys: a press of one alone sends
    # nothing — shift/ctrl/alt only travel as part of a combo. (They
    # fall through to the final None below: no keysym map entry, no
    # printable character, so nothing is sent.)

    def host_keys_toggle(self):
        """Flip host-key forwarding. Returns the status line."""
        self.host_keys = not self.host_keys
        if self.host_keys:
            return ('host keys on — typing in this window goes to '
                    'the guest')
        return 'host keys off'

    def host_key(self, keysym, char='', state=0):
        """Forward one physical key press to the guest.

        keysym/char/state are Tk's `<Key>` event fields. Returns the
        status line, or None when nothing was sent: forwarding off,
        a bare modifier, or a key sweet-keys.py cannot name (a media
        key, say) — all silent, so the window never nags per key.
        A failed send reports the failure like a failed panel key.
        Resolution: a Ctrl/Alt combo first (keysym letter, so a
        held Ctrl's control character never reaches the tool), then
        the printable character Tk already shifted for us ('A', '!'),
        then the keysym map above.
        """
        if not self.host_keys:
            return None
        mods = []
        if state & 0x4:
            mods.append('ctrl')
        if state & 0x8:
            mods.append('alt')
        if mods and len(keysym) == 1 and keysym.isalpha():
            name = '+'.join(mods + [keysym.lower()])
        elif len(char) == 1 and char in _HOST_TYPEABLE:
            name = char
        elif keysym in self.HOST_KEYSYMS:
            name = self.HOST_KEYSYMS[keysym]
        else:
            return None
        if not self.keyboard_key(name):
            return 'key failed — see the log pane'
        return f'host key {name}'

    # -- Files + clipboard (LAUNCHER-UI.md build-order step 6) --

    def _ctl_base(self):
        """sweetctl.py on the runner's own --mon / --outdir, so the
        file send and the clipboard share the runner's QMP session —
        no second monitor client, and the bridge endpoint comes from
        OUTDIR/bridge.txt like every sibling tool."""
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

    # -- Limits panel (PLAN-V2 R11) --

    @staticmethod
    def limits():
        """What this build cannot do yet, in plain words. The list is
        the R11 section of docs/LEGAL-NOTICE.md, which is itself the
        honest-limits section of docs/PERFORMANCE-EXPECTATIONS.md:
        no GPU on x86, no pinch, no measured scroll/resume baseline,
        no ARM-track numbers. It is a static list on purpose — a limit
        leaves it only when the track that removes it lands and the
        doc is updated first, so the window can never promise what
        the docs do not."""
        return [
            'No GPU acceleration on x86 — the guest rasterises on '
            'the CPU, so the panel stays small and animations are '
            'trimmed.',
            'No pinch gesture — the tablet path carries one pointer; '
            'multi-touch needs a guest driver first.',
            'Scroll fps and resume time have no measured baseline '
            'yet — the metric gate skips them until one is published.',
            'ARM64 Windows and ARM-host streaming numbers do not '
            'exist yet — the ladder\u2019s later rows are targets, not '
            'promises, until a boot test runs on those tracks.',
        ]

    def limits_text(self):
        """The Limits panel text: one line per limit, plus the pointer
        to the doc that owns the list."""
        lines = ['What this build cannot do yet — stated honestly, '
                 'current as of 2026-12-02:']
        lines += ['- ' + item for item in self.limits()]
        lines.append('The full per-track expectations are in '
                     'docs/PERFORMANCE-EXPECTATIONS.md.')
        return '\n'.join(lines)

    # -- IPSW wizard (LAUNCHER-UI.md build-order step 7) --

    @staticmethod
    def wizard_wsl_path(win_path):
        """A Windows path as WSL2 sees it: D:\\ios\\image becomes
        /mnt/d/ios/image. Anything that is not a drive-letter path is
        returned unchanged (a Linux dev host passes its own paths)."""
        m = re.match(r'^([A-Za-z]):[\\/](.*)$', win_path or '')
        if not m:
            return win_path
        rest = m.group(2).replace('\\', '/')
        return '/mnt/' + m.group(1).lower() + ('/' + rest if rest else '')

    def wizard_budget(self):
        """The up-front budget from docs/IPSW-WIZARD.md: ≥ 20 GB free
        where the image will live, a build well over an hour, a first
        cold boot of ~38 min. Returns (ok, line). The free-space check
        walks up to the nearest existing directory, so a not-yet-created
        image dir still measures the volume it will live on."""
        path = self.image_dir
        while path and not os.path.isdir(path):
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent
        try:
            free_gb = shutil.disk_usage(path).free / (1024 ** 3)
        except OSError as e:
            self.log(f'wizard budget check failed: {e}')
            return False, (f'budget: could not measure free space for '
                           f'{self.image_dir} — see the log pane')
        line = (f'budget: {free_gb:.0f} GB free for {self.image_dir} '
                f'(need ≥ {WIZARD_MIN_FREE_GB} GB) — the build runs well '
                'over an hour, the first cold boot is ~38 min')
        return free_gb >= WIZARD_MIN_FREE_GB, line

    def wizard_check_qemu(self):
        """QEMU for Windows is the pinned installer
        (qemu-w64-setup-20260811.exe, QEMU 11.1.0, SHA-512 checked —
        .github/workflows/windows-smoke.yml). Returns (ok, line):
        the version must match exactly, because the 20261201 master
        snapshot hung on --version with no output at all."""
        qemu = os.environ.get('QEMU_SYSTEM_AARCH64',
                              'qemu-system-aarch64')
        ok, text = self._call([qemu, '--version'], 'QEMU version')
        if not ok:
            return False, ('QEMU not found — install the pinned '
                           f'{WIZARD_QEMU_INSTALLER} (QEMU '
                           f'{WIZARD_QEMU_VERSION})')
        m = re.search(r'QEMU emulator version (\S+)', text)
        if not m:
            return False, ('QEMU version unreadable — expected '
                           f'{WIZARD_QEMU_VERSION}')
        if m.group(1) != WIZARD_QEMU_VERSION:
            return False, (f'QEMU {m.group(1)} found, expected '
                           f'{WIZARD_QEMU_VERSION} — install the pinned '
                           f'{WIZARD_QEMU_INSTALLER}')
        return True, f'QEMU {WIZARD_QEMU_VERSION} (pinned installer)'

    def wizard_check_wsl(self):
        """The WSL2 prerequisite check, first thing before path A is
        promised: hfsplus loads, FUSE is present, loop mounts work,
        sudo is available. Returns (ok, line). `sudo -n` on purpose —
        a password prompt would hang the wizard instead of failing,
        so a non-passwordless sudo fails the check and the fix says
        so. When WSL2 is absent, or any check fails, path A is closed
        and the line says so — path B stays available."""
        ok, _ = self._call(['wsl', '--status'], 'WSL2 status')
        if not ok:
            return False, ('WSL2 not found — path A (build under WSL2) '
                           'is closed; path B (download) still works')
        probe = ('sudo -n modprobe hfsplus && test -e /dev/fuse && '
                 'sudo -n losetup -f >/dev/null && echo WSL-OK')
        ok, text = self._call(['wsl', '-e', 'sh', '-c', probe],
                              'WSL2 prerequisites')
        if not ok or 'WSL-OK' not in text:
            return False, ('WSL2 prerequisite check failed — hfsplus, '
                           'FUSE, loop mounts or sudo is missing; path A '
                           'is closed (make sudo passwordless in WSL2, or '
                           'run the build from a WSL2 shell)')
        return True, 'WSL2 ready: hfsplus + FUSE + loop mounts + sudo'

    def wizard_ci_image(self):
        """Check, via gh, whether the user's own private repo has a
        `ios-rootfs` image artifact (rootfs.yml uploads it only when
        the run is dispatched with `keep_image: true`, and it expires
        after 3 days). Returns (found, line) and remembers
        (run_id, artifact_id) for the download. No image is a plain
        message, never an obscure failure."""
        cmd = ['gh', 'api',
               f'repos/{WIZARD_REPO}/actions/artifacts'
               f'?name={WIZARD_IMAGE_ARTIFACT}&per_page=5']
        ok, text = self._call(cmd, 'CI image check')
        if not ok:
            return False, ('could not check the CI image — is gh logged '
                           'in? (see the log pane)')
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            self.log('CI image check returned non-JSON output — see above')
            return False, ('could not check the CI image — unexpected '
                           'output from gh (see the log pane)')
        for art in data.get('artifacts', []):
            if not art.get('expired'):
                run_id = (art.get('workflow_run') or {}).get('id')
                self.ci_image = (run_id, art.get('id'))
                return True, (f'CI image found: {WIZARD_IMAGE_ARTIFACT} '
                              f'artifact {art.get("id")} from run {run_id}')
        return False, ('no image published yet: run rootfs.yml with '
                       'keep_image on, or build locally (path A)')

    def wizard_download_image(self):
        """Path B: download the CI-built image and the kernel from
        `kernel-latest`, into the image dir. The image downloads as
        rootfs.img.gz and is extracted to a temporary name, then
        renamed into place only when the extract succeeds — a failed
        download never deletes a good image. Returns the status
        line."""
        if self.ci_image is None:
            found, line = self.wizard_ci_image()
            if not found:
                return line
        run_id, _artifact_id = self.ci_image
        cmd = ['gh', 'run', 'download', str(run_id), '-R', WIZARD_REPO,
               '-n', WIZARD_IMAGE_ARTIFACT, '-D', self.image_dir]
        ok, _ = self._call(cmd, 'CI image download')
        if not ok:
            return 'CI image download failed — see the log pane'
        gz = os.path.join(self.image_dir, 'rootfs.img.gz')
        img = os.path.join(self.image_dir, 'rootfs.img')
        if not os.path.isfile(gz):
            return ('download finished but rootfs.img.gz is missing — '
                    'see the log pane')
        tmp = img + '.tmp'
        try:
            with gzip.open(gz, 'rb') as src, open(tmp, 'wb') as dst:
                shutil.copyfileobj(src, dst)
            os.replace(tmp, img)
            os.remove(gz)
        except OSError as e:
            self.log(f'image extract failed: {e}')
            try:
                os.remove(tmp)
            except OSError:
                pass
            return 'image extract failed — see the log pane'
        kdir = os.path.join(self.image_dir, 'kernel')
        cmd = ['gh', 'release', 'download', 'kernel-latest',
               '-R', WIZARD_REPO, '-D', kdir,
               '--pattern', 'kernel.development.sweet', '--clobber']
        ok, _ = self._call(cmd, 'kernel download')
        if not ok:
            return ('image downloaded, but the kernel fetch failed — '
                    'see the log pane')
        return ('downloaded: rootfs.img + kernel/kernel.development.sweet '
                '— pack the payload to finish (path A, payload step)')

    def wizard_steps(self):
        """The path-A step table for the panel: one dict per step with
        its key, name, state and fix. `state` is done / ready /
        blocked (an earlier step's output is missing) / no-tool (no
        standalone tool exists yet)."""
        out = []
        for step in WIZARD_STEPS:
            out.append({'key': step['key'], 'name': step['name'],
                        'state': self.wizard_step_state(step['key']),
                        'fix': step['fix']})
        return out

    def _wizard_step(self, key):
        for step in WIZARD_STEPS:
            if step['key'] == key:
                return step
        return None

    def _wizard_step_done(self, step):
        """Done when its output file exists, or its marker does."""
        if step['output'] and os.path.isfile(os.path.join(
                self.image_dir, step['output'])):
            return True
        if step['marker'] and os.path.isfile(os.path.join(
                self.image_dir, step['marker'])):
            return True
        return False

    def wizard_step_state(self, key):
        """done / ready / blocked / no-tool for one step."""
        step = self._wizard_step(key)
        if step is None:
            return 'no-tool'
        if self._wizard_step_done(step):
            return 'done'
        if not step['tool']:
            return 'no-tool'
        for need in step['needs']:
            if not self._wizard_step_done(self._wizard_step(need)):
                return 'blocked'
        return 'ready'

    def wizard_step_cmd(self, key):
        """The WSL2 command for one path-A step, or None when the step
        is unknown or the WSL2 checkout is not set. Every command is
        the CI rootfs.yml step, run from the checkout root inside WSL2
        with the image dir mapped to /mnt/<drive>/...."""
        step = self._wizard_step(key)
        if step is None or not step['tool'] or not self.wsl_tools:
            return None
        img = self.wizard_wsl_path(self.image_dir)
        tools = self.wizard_wsl_path(self.wsl_tools)

        def wsl(script):
            return ['wsl', '-e', 'bash', '-c', script]

        if key == 'ipsw':
            # CI-verbatim: fetch the ipsw tool, then download the
            # pinned IPSW (iPhone10,3 build 20H392) and move it into
            # place; the cache means a retry never re-downloads.
            return wsl(
                f'cd "{tools}" && gh release download -R blacktop/ipsw '
                "-p '*linux_x86_64.tar.gz' && "
                'tar xf ipsw_*_linux_x86_64.tar.gz && '
                'BIN=$(find . -type f -name ipsw -perm -u+x | head -1) && '
                'mv "$BIN" ipswbin && '
                f'./ipswbin download ipsw --device {WIZARD_DEVICE} '
                f'--build {WIZARD_BUILD} --confirm --output '
                f'"{img}/ipsw-dl" && mv "{img}"/ipsw-dl/*.ipsw '
                f'"{img}/ipsw.ipsw" && rm -rf "{img}/ipsw-dl" '
                'ipsw_*_linux_x86_64.tar.gz manpages LICENSE README.md')
        if key == 'dmgs':
            # CI-verbatim: the rootfs.yml inline Python, extracted as
            # tools/sweet-dmgs.py — same BuildManifest.plist selection,
            # same three outputs under dmgs/.
            return wsl(
                f'cd "{tools}" && python3 tools/sweet-dmgs.py '
                f'"{img}/ipsw.ipsw" --out "{img}/dmgs"')
        if key == 'root':
            return wsl(
                f'cd "{tools}" && sudo ./tools/mkiosroot.sh '
                f'"{img}/dmgs/OS.dmg" "{img}/dmgs/SystemOS.dmg" '
                f'"{img}/dmgs/AppOS.dmg" "{img}/rootfs.img" 15G')
        if key == 'tweaks':
            # CI-verbatim: fsck, mount, tweaks (with the bridge helper
            # when the checkout has one), unmount. The `|| true` after
            # the fsck is CI's too — a clean image fails the check.
            return wsl(
                f'cd "{tools}" && sudo fsck.hfsplus -fy '
                f'"{img}/rootfs.img" || true; sudo mkdir -p /mnt/iosroot '
                '&& sudo mount -t hfsplus -o loop,force '
                f'"{img}/rootfs.img" /mnt/iosroot && (if [ -f '
                'tools/sweetbridge ]; then sudo python3 '
                'tools/sweet-root-tweaks.py --install-bridge /mnt/iosroot; '
                'else sudo python3 tools/sweet-root-tweaks.py /mnt/iosroot; '
                'fi) && sudo umount /mnt/iosroot')
        if key == 'dsc':
            # CI-verbatim: the rootfs.yml inline Python, extracted as
            # tools/sweet-dsc-patch.py — same two vaddrs, same
            # mov w0,#0; ret patch, same prologue check. --image mounts
            # the HFS+ rootfs itself (fsck + sudo loop mount, like CI),
            # so the wizard needs no mount of its own here.
            return wsl(
                f'cd "{tools}" && python3 tools/sweet-dsc-patch.py '
                f'--image "{img}/rootfs.img"')
        if key == 'payload':
            return wsl(
                f'cd "{tools}" && python3 tools/mkadt.py '
                f'"{img}/sweet-qemu.adt" --qemu && python3 '
                'tools/mkpayload.py '
                f'"{img}/kernel/kernel.development.sweet" '
                f'"{img}/sweet-qemu.adt" "{img}/payload.bin" '
                f'--cmdline "{WIZARD_CMDLINE}"')
        return None

    def wizard_run_step(self, key):
        """Run one path-A step. Returns the status line. Refusals, in
        order: the WSL2 checkout is not set, the step has no tool yet,
        an earlier step is not done, the output already exists
        (resumable — a re-run never restarts from the download), the
        kernel is missing for the payload step. A failed step names
        the step and its fix, and never deletes a good image."""
        step = self._wizard_step(key)
        if step is None:
            return f'unknown wizard step: {key}'
        if not self.wsl_tools:
            return ('set the repo checkout inside WSL2 first — the '
                    'build steps run there, not on Windows')
        if not step['tool']:
            self.log(f'wizard step {key} has no tool yet: {step["fix"]}')
            return f'{step["name"]}: no tool yet — {step["fix"]}'
        if self._wizard_step_done(step):
            return f'{step["name"]}: already done — skipped'
        for need in step['needs']:
            if not self._wizard_step_done(self._wizard_step(need)):
                needed = self._wizard_step(need)['name']
                return (f'{step["name"]}: run {needed} first')
        if key == 'payload' and not os.path.isfile(os.path.join(
                self.image_dir, 'kernel', 'kernel.development.sweet')):
            return ('Pack the payload: download the kernel first '
                    '(path B, or gh release download kernel-latest)')
        cmd = self.wizard_step_cmd(key)
        ok, _ = self._call(cmd, f'wizard step {key}')
        if not ok:
            return f'{step["name"]} failed — {step["fix"]}'
        if step['marker']:
            try:
                with open(os.path.join(self.image_dir,
                                       step['marker']), 'w') as f:
                    f.write('done\n')
            except OSError as e:
                self.log(f'wizard marker write failed: {e}')
        if step['output'] and not os.path.isfile(os.path.join(
                self.image_dir, step['output'])):
            return (f'{step["name"]} finished but {step["output"]} is '
                    'missing — see the log pane')
        return f'{step["name"]}: done'

    def wizard_handoff(self):
        """The three files the main window needs, or the names of the
        ones still missing. Returns (ready, line, paths). When ready,
        the line is the exact qemu-sweet.py boot command from
        docs/QUICKSTART.md (with --display sdl on Windows, per the
        design note) — the window boots with it, it does not invent
        new settings keys: image paths stay out of sweet-settings.py
        for now, per the open decision in docs/IPSW-WIZARD.md."""
        names = {'payload': 'payload.bin', 'rootfs': 'rootfs.img',
                 'kernel': os.path.join('kernel',
                                        'kernel.development.sweet')}
        paths = {k: os.path.join(self.image_dir, v)
                 for k, v in names.items()}
        missing = [v for k, v in names.items()
                   if not os.path.isfile(paths[k])]
        if missing:
            # Show the names the way the boot line spells them (forward
            # slashes): on Windows os.path.join gives
            # kernel\kernel.development.sweet, which is the same file but
            # reads as a different name next to the --kernel argument
            # (issue #2 — this was the third Windows-baseline entry).
            shown = [v.replace(os.sep, '/') for v in missing]
            return False, ('still missing: ' + ', '.join(shown)
                           + ' — download (path B) or build (path A)'), None
        if not self.wizard_ready:
            self.wizard_ready = paths
        line = ('boot: qemu-sweet.py payload.bin run/live --secs 14400 '
                '--snap-every 600 --smp 2 --input both --display sdl '
                '--gpu --overlay --disk rootfs.img --kernel '
                'kernel/kernel.development.sweet')
        return True, line, paths

    def wizard_status(self):
        """One line for the panel: how many path-A steps are done, and
        whether the handoff is ready."""
        done = sum(1 for s in WIZARD_STEPS
                   if self._wizard_step_done(s))
        ready, line, _ = self.wizard_handoff()
        if ready:
            return f'wizard: {done}/{len(WIZARD_STEPS)} steps done — ready to boot'
        return (f'wizard: {done}/{len(WIZARD_STEPS)} steps done — '
                f'{line}')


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

    def do_qemu_log():
        status_var.set(
            model.tail_qemu_log(errors_only=errors_var.get()))

    def do_serial_log():
        status_var.set(model.tail_qemu_log(
            errors_only=errors_var.get(), source='serial'))

    def do_boot_report():
        status_var.set(model.boot_report())

    def do_snapshots():
        names = model.snapshots_list()
        if names is None:
            # The list needs a live QMP session, but the offline
            # rollback below does not — the panel still opens, so the
            # R9 button stays reachable with QEMU down, which is
            # exactly when it is needed.
            status_var.set('snapshot list failed — QEMU not answering? '
                           'offline rollback below still works')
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

        def do_overlay_rollback():
            # Offline recovery: the overlay disk, not the live guest.
            # The list is QMP-based and may be empty with QEMU down;
            # the tool finds the newest snapshot itself (--newest).
            status_var.set(model.overlay_rollback())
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
        offline = tk.Frame(win)
        offline.pack(fill='x', padx=8, pady=(8, 8))
        tk.Label(offline, text='Offline recovery — when the VM is '
                 'wedged or stopped (QEMU must be stopped):',
                 anchor='w').pack(fill='x')
        tk.Button(offline, text='Roll back overlay to newest snapshot',
                  width=34, command=do_overlay_rollback).pack(
                      side='left', pady=4)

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

    def do_wizard():
        win = tk.Toplevel(root)
        win.title('IPSW wizard')
        tk.Label(win, text='First run: download the CI-built image '
                 '(path B) or build one under WSL2 (path A). The IPSW '
                 'and the built image never leave this machine.',
                 anchor='w', wraplength=560, justify='left').pack(
                     fill='x', padx=8, pady=(8, 4))
        _ok, budget = model.wizard_budget()
        tk.Label(win, text=budget, anchor='w', wraplength=560,
                 justify='left').pack(fill='x', padx=8, pady=(0, 4))
        tools_row = tk.Frame(win)
        tools_row.pack(fill='x', padx=8, pady=4)
        tk.Label(tools_row, text='Repo checkout inside WSL2:',
                 anchor='w').pack(side='left')
        tools_var = tk.StringVar(value=model.wsl_tools or '')
        tk.Entry(tools_row, textvariable=tools_var, width=40).pack(
            side='left', padx=4)

        def do_set_tools():
            model.wsl_tools = tools_var.get().strip() or None
            wizard_status.set(model.wizard_status())
            refresh_steps()

        tk.Button(tools_row, text='Set', width=6,
                  command=do_set_tools).pack(side='left', padx=2)
        wizard_status = tk.StringVar(value=model.wizard_status())
        tk.Label(win, textvariable=wizard_status, anchor='w',
                 wraplength=560, justify='left').pack(
                     fill='x', padx=8, pady=(0, 4))

        def check_row(label, check):
            row = tk.Frame(win)
            row.pack(fill='x', padx=8, pady=2)
            var = tk.StringVar(value='not checked yet')
            tk.Label(row, text=label, anchor='w', width=10).pack(
                side='left')
            tk.Label(row, textvariable=var, anchor='w',
                     wraplength=420, justify='left').pack(
                         side='left', fill='x', expand=True)

            def do_check():
                _ok, line = check()
                var.set(line)
                wizard_status.set(model.wizard_status())

            tk.Button(row, text='Check', width=8,
                      command=do_check).pack(side='right', padx=2)
            return do_check

        qemu_check = check_row('QEMU:', model.wizard_check_qemu)
        wsl_check = check_row('WSL2:', model.wizard_check_wsl)
        ci_var = tk.StringVar(value='not checked yet')
        ci_row = tk.Frame(win)
        ci_row.pack(fill='x', padx=8, pady=2)
        tk.Label(ci_row, text='CI image:', anchor='w', width=10).pack(
            side='left')
        tk.Label(ci_row, textvariable=ci_var, anchor='w',
                 wraplength=420, justify='left').pack(
                     side='left', fill='x', expand=True)

        def do_ci_check():
            found, line = model.wizard_ci_image()
            ci_var.set(line)
            download_btn.configure(state='normal' if found else 'disabled')
            wizard_status.set(model.wizard_status())

        tk.Button(ci_row, text='Check', width=8,
                  command=do_ci_check).pack(side='right', padx=2)

        def do_download():
            wizard_status.set(model.wizard_download_image())
            refresh_steps()

        download_btn = tk.Button(win, text='Download the CI-built image',
                                 width=26, command=do_download,
                                 state='disabled')
        download_btn.pack(anchor='w', padx=8, pady=(4, 2))
        tk.Label(win, text='Path A — build under WSL2, one step at a '
                 'time (each step is skipped when its output exists):',
                 anchor='w').pack(fill='x', padx=8, pady=(6, 2))
        step_labels = {}

        def refresh_steps():
            for key, var in step_labels.items():
                var.set(model.wizard_step_state(key))
            wizard_status.set(model.wizard_status())

        for step in model.wizard_steps():
            row = tk.Frame(win)
            row.pack(fill='x', padx=8, pady=2)
            tk.Label(row, text=step['name'], anchor='w', width=26).pack(
                side='left')
            var = tk.StringVar(value=step['state'])
            tk.Label(row, textvariable=var, anchor='w', width=10).pack(
                side='left')
            step_labels[step['key']] = var

            def do_step(key=step['key']):
                wizard_status.set(model.wizard_run_step(key))
                refresh_steps()

            state = step['state']
            tk.Button(row, text='Run', width=6, command=do_step,
                      state=('disabled' if state in ('done', 'no-tool')
                             else 'normal')).pack(side='right', padx=2)
            if state == 'no-tool':
                tk.Label(row, text='no tool yet — see the log pane',
                         anchor='w').pack(side='left')

        def do_handoff():
            ready, line, _paths = model.wizard_handoff()
            wizard_status.set(line)
            if ready:
                status_var.set(line)

        tk.Button(win, text='Hand off to the main window', width=26,
                  command=do_handoff).pack(anchor='w', padx=8, pady=(8, 8))
        qemu_check()
        wsl_check()
        do_ci_check()

    def do_limits():
        # PLAN-V2 R11: the window states what is not supported yet,
        # from the model's static list (docs/LEGAL-NOTICE.md R11).
        # Read-only text, no tool call — the list only changes when
        # the doc does.
        win = tk.Toplevel(root)
        win.title('What is not supported yet')
        tk.Label(win, text='What this build cannot do yet — stated '
                 'honestly, current as of 2026-12-02:', anchor='w',
                 wraplength=560, justify='left').pack(
                     fill='x', padx=8, pady=(8, 4))
        for item in model.limits():
            tk.Label(win, text='- ' + item, anchor='w',
                     wraplength=560, justify='left').pack(
                         fill='x', padx=8, pady=2)
        tk.Label(win, text='The full per-track expectations are in '
                 'docs/PERFORMANCE-EXPECTATIONS.md.', anchor='w',
                 wraplength=560, justify='left').pack(
                     fill='x', padx=8, pady=(4, 8))

    play_btn.configure(command=do_play_pause)
    play_btn.pack(side='left', padx=2)
    tk.Button(bar, text='Reset', width=8, command=do_reset).pack(side='left', padx=2)
    tk.Button(bar, text='Screenshot', width=10, command=do_shot).pack(side='left', padx=2)
    tk.Button(bar, text='Status', width=8, command=do_status).pack(side='left', padx=2)
    tk.Button(bar, text='Log bundle', width=10, command=do_bundle).pack(side='left', padx=2)
    tk.Button(bar, text='QEMU log', width=9, command=do_qemu_log).pack(side='left', padx=2)
    tk.Button(bar, text='Serial log', width=10, command=do_serial_log).pack(side='left', padx=2)
    tk.Button(bar, text='Boot report', width=11, command=do_boot_report).pack(side='left', padx=2)
    errors_var = tk.BooleanVar(value=False)
    tk.Checkbutton(bar, text='Errors only', variable=errors_var).pack(side='left', padx=2)
    tk.Button(bar, text='Snapshots', width=10, command=do_snapshots).pack(side='left', padx=2)
    tk.Button(bar, text='Keyboard', width=9, command=do_keyboard).pack(side='left', padx=2)
    host_keys_var = tk.BooleanVar(value=False)

    def do_host_keys():
        status_var.set(model.host_keys_toggle())

    tk.Checkbutton(bar, text='Host keys', variable=host_keys_var,
                   command=do_host_keys).pack(side='left', padx=2)
    tk.Button(bar, text='Files', width=8, command=do_files).pack(side='left', padx=2)
    tk.Button(bar, text='Settings', width=8, command=do_settings).pack(side='left', padx=2)
    tk.Button(bar, text='Wizard', width=8, command=do_wizard).pack(side='left', padx=2)
    tk.Button(bar, text='Limits', width=8, command=do_limits).pack(side='left', padx=2)

    def on_host_key(event):
        # Typing into a panel field stays local: an Entry or a Text
        # pane never forwards to the guest (Toplevel panels never
        # reach this binding at all — Tk delivers the key to the
        # window that has focus). A space or Return pressed while a
        # button has focus stays with the button, so the window never
        # double-acts a keypress.
        if event.widget.winfo_class() in ('Entry', 'Text'):
            return
        if (event.widget.winfo_class() in ('Button', 'Checkbutton')
                and event.keysym in ('space', 'Return')):
            return
        status = model.host_key(event.keysym, event.char or '',
                                event.state)
        if status is not None:
            status_var.set(status)

    root.bind('<Key>', on_host_key)

    tk.Label(root, textvariable=status_var, anchor='w').pack(
        fill='x', padx=8, pady=(0, 4))
    pane = scrolledtext.ScrolledText(root, state='disabled', height=20, width=90)
    pane.pack(fill='both', expand=True, padx=8, pady=(0, 8))
    log_line('Sweet Runner — transport bar over sweet-runner.py, '
             'sweet-reset.py, sweet-shot.py, sweet-log-bundle.py.')
    log_line('QEMU log / Serial log tail qemu.log / serial.txt from the '
             'run dir into this pane (Errors only keeps panic / error '
             'lines); Boot report runs sweet-boot-report.py over them '
             'with metrics.json; Settings panel over sweet-settings.py; Snapshots panel '
             'over sweet-runner.py snapshot-*; Keyboard panel over '
             'sweet-keys.py via sweet-osk.py; Host keys toggle forwards '
             'physical keys via sweet-keys.py (off by default); Files panel over '
             'sweetctl.py file-put / clip-set / clip-get, gated on the '
             'guest bridge answering ping; IPSW wizard over gh + the '
             'rootfs.yml build steps under WSL2; Limits panel states '
             'what is not supported yet (PLAN-V2 R11).')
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
    ap.add_argument('--image-dir', default=r'D:\ios\image',
                    help='where the IPSW wizard keeps its outputs '
                    '(default D:\\ios\\image)')
    ap.add_argument('--wsl-tools',
                    help='repo checkout root inside WSL2, where the '
                    'wizard build steps run (default: unset — the '
                    'steps refuse to run until it is set)')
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
                            hide_xy=hide_xy, image_dir=a.image_dir,
                            wsl_tools=a.wsl_tools)
    else:
        model = RunnerModel(mon=a.mon, outdir=a.outdir, rundir=a.rundir,
                            settings_file=a.settings, panel=a.panel,
                            hide_xy=hide_xy, image_dir=a.image_dir,
                            wsl_tools=a.wsl_tools)

    if a.dry_run:
        # Exercise the wiring once without a display or a guest.
        print('play/pause ->', model.play_pause())
        print('status ->', model.status())
        print('screenshot ->', model.screenshot())
        print('log bundle ->', model.log_bundle())
        print('qemu log ->', model.tail_qemu_log())
        print('serial log ->', model.tail_qemu_log(source='serial'))
        print('snapshots list ->', model.snapshots_list())
        print('keyboard a ->', model.keyboard_press('a'))
        print('keyboard shift+a ->', model.keyboard_press('shift'),
              model.keyboard_press('a'))
        print('keyboard hide ->', model.keyboard_press('hide'))
        print('host keys toggle ->', model.host_keys_toggle())
        print('host key a ->', model.host_key('a', 'a'))
        print('host key Return ->', model.host_key('Return'))
        print('host key ctrl+c ->', model.host_key('c', '\x03', 4))
        print('host keys toggle ->', model.host_keys_toggle())
        print('host key off ->', model.host_key('a', 'a'))
        print('bridge ping ->', model.bridge_status())
        print('file send ->', model.files_send(__file__))
        print('clipboard copy ->', model.clip_set('hello from the runner'))
        print('clipboard paste ->', model.clip_get(), repr(model.last_clip))
        print('settings show ->', model.settings_show())
        print('settings qemu-args ->', model.settings_qemu_args())
        print('wizard budget ->', model.wizard_budget())
        print('wizard QEMU check ->', model.wizard_check_qemu())
        print('wizard WSL2 check ->', model.wizard_check_wsl())
        print('wizard CI image ->', model.wizard_ci_image())
        print('wizard download ->', model.wizard_download_image())
        print('wizard steps ->',
              [(s['key'], s['state']) for s in model.wizard_steps()])
        print('wizard handoff ->', model.wizard_handoff())
        print('limits ->', model.limits())
        print('reset ->', model.reset())
        return 0

    root = build_window(model)
    root.mainloop()
    return 0


if __name__ == '__main__':
    sys.exit(main())
