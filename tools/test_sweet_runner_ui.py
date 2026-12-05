#!/usr/bin/env python3
"""Tests for tools/sweet-runner-ui.py — the M3 runner window skeleton.

Run: python3 test_sweet_runner_ui.py
The model tests need no display. The window test needs a display
(xvfb-run on a headless host) and is skipped otherwise.
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

spec = importlib.util.spec_from_file_location(
    'sweet_runner_ui', os.path.join(HERE, 'sweet-runner-ui.py'))
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)

CHECKS = []


def check(name, cond, extra=''):
    CHECKS.append((name, bool(cond), extra))
    print(('PASS' if cond else 'FAIL'), '-', name, extra)


class FakeRun:
    """Records commands; returns canned tool output per subcommand."""

    def __init__(self, outputs=None, fail_on=None):
        self.cmds = []
        self.outputs = outputs or {}
        self.fail_on = fail_on or set()

    def __call__(self, cmd):
        self.cmds.append(cmd)
        key = cmd[-1] if cmd[-1] in self.outputs else 'default'
        rc = 1 if any(f in ' '.join(cmd) for f in self.fail_on) else 0
        return rc, self.outputs.get(key, ''), ''


def model(outputs=None, fail_on=None, **kw):
    logs = []
    fake = FakeRun(outputs, fail_on)
    m = ui.RunnerModel(run=fake, log=logs.append, **kw)
    return m, fake, logs


# 1. Play/Pause toggles pause/resume and the button label.
m, fake, logs = model({'pause': 'paused\n', 'resume': 'resumed\n'})
check('pause first press calls sweet-runner.py pause',
      fake.cmds == [] and m.play_pause() == 'Play'
      and 'pause' in ' '.join(fake.cmds[0]))
check('paused flag set after pause', m.paused is True)
check('second press calls resume and label flips back',
      m.play_pause() == 'Pause' and 'resume' in ' '.join(fake.cmds[1]))
check('paused flag cleared after resume', m.paused is False)

# 2. A failed pause leaves the state and label alone.
m, fake, logs = model({'pause': ''}, fail_on={'pause'})
check('failed pause keeps label Pause and paused False',
      m.play_pause() == 'Pause' and m.paused is False)
check('failed pause is logged with the exit code',
      any('failed (exit 1)' in line for line in logs))

# 3. Status parses the guest state and syncs the pause flag.
m, fake, logs = model({'status': 'status: paused (running=False)\n'})
check('status returns the first line',
      m.status() == 'status: paused (running=False)')
check('status sets paused from a paused guest', m.paused is True)
m, fake, logs = model({'status': 'status: running (running=True)\n'})
m.status()
check('status clears paused for a running guest', m.paused is False)

# 4. Status failure is honest, not a guess.
m, fake, logs = model({'status': ''}, fail_on={'status'})
check('failed status reports unknown',
      m.status() == 'status: unknown (guest not answering?)')

# 5. Screenshot reports the lit fraction and remembers the file.
m, fake, logs = model(
    {'default': 'shot D:\\ios\\run\\out\\fb-20261202-080000.png '
                '1125x2436 lit=65.2%\n'})
check('screenshot status carries the lit fraction',
      m.screenshot() == 'shot fb-20261202-080000.png lit=65.2%')
check('screenshot remembers the last shot path',
      m.last_shot.endswith('fb-20261202-080000.png'))
check('screenshot calls sweet-shot.py with --outdir',
      'sweet-shot.py' in fake.cmds[0][-3] and '--outdir' in fake.cmds[0])

# 6. Screenshot failure surfaces in the status line.
m, fake, logs = model({'default': 'shot failed: OSError: refused\n'},
                      fail_on={'sweet-shot.py'})
check('failed screenshot says so in the status line',
      m.screenshot() == 'screenshot failed — see the log pane')

# 7. Reset asks first, runs sweet-reset.py --force, clears paused.
m, fake, logs = model({'default': 'sweet-reset: reset rundir (3 files removed); '
                                  'clean root image untouched\n'})
check('reset runs sweet-reset.py --force on the rundir',
      m.reset().startswith('reset done')
      and fake.cmds[0][-3:] == ['--rundir', m.rundir, '--force'])
check('reset clears the paused flag', m.paused is False)
m, fake, logs = model()
m.confirm = lambda msg: False
check('reset cancelled on No runs nothing and says so',
      m.reset() == 'reset cancelled' and fake.cmds == [])

# 8. Log bundle exports one zip and reports the file count.
m, fake, logs = model(
    {'default': 'log-bundle: D:\\ios\\run\\out\\log-bundle.zip (7 files)\n'})
check('log bundle status carries the file count',
      m.log_bundle() == 'log bundle: 7 files → log-bundle.zip')
check('log bundle remembers the zip path',
      m.last_bundle.endswith('log-bundle.zip'))
check('log bundle calls sweet-log-bundle.py with --rundir and --out',
      'sweet-log-bundle.py' in fake.cmds[0][-5]
      and fake.cmds[0][-4:] == ['--rundir', m.rundir, '--out',
                                'D:\\ios\\run\\out\\log-bundle.zip'])

# 9. Log bundle failure (no log files, exit 2) surfaces honestly.
m, fake, logs = model({'default': 'log-bundle: no log files found in '
                                  'D:\\ios\\run\\out\n'},
                      fail_on={'sweet-log-bundle.py'})
check('failed log bundle says so in the status line',
      m.log_bundle() == 'log bundle failed — see the log pane')

# 10. --mon is passed through to the QMP tools, never to reset/bundle.
m, fake, logs = model({'pause': 'paused\n'}, mon='tcp:127.0.0.1:5555')
m.play_pause()
check('--mon reaches sweet-runner.py',
      '--mon' in fake.cmds[0] and 'tcp:127.0.0.1:5555' in fake.cmds[0])
m.reset()
check('--mon is not passed to sweet-reset.py',
      '--mon' not in ' '.join(fake.cmds[1]))
m.log_bundle()
check('--mon is not passed to sweet-log-bundle.py',
      '--mon' not in ' '.join(fake.cmds[2]))

# 11. Every tool call is logged with its command line first.
m, fake, logs = model({'pause': 'paused\n'})
m.play_pause()
check('log pane gets the command line then the output',
      logs[0].startswith('$ ') and 'sweet-runner.py' in logs[0]
      and logs[1] == 'paused')

# 12. Window smoke test (needs a display; skipped headless).
try:
    import tkinter  # noqa: F401
    root = ui.build_window(ui.RunnerModel(run=FakeRun({'status': 'status: running (running=True)\n'}), log=lambda l: None))
    root.update()
    title = root.title()
    bar = root.winfo_children()[0]
    texts = [w.cget('text') for w in bar.winfo_children()]
    check('window has a Settings button', 'Settings' in texts)
    check('window has a Snapshots button', 'Snapshots' in texts)
    check('window has a Keyboard button', 'Keyboard' in texts)
    kb_btn = [w for w in bar.winfo_children()
              if w.cget('text') == 'Keyboard'][0]
    kb_btn.invoke()
    root.update()
    tops = [w for w in root.winfo_children()
            if w.winfo_class() == 'Toplevel']

    def all_button_texts(widget):
        out = []
        for child in widget.winfo_children():
            if child.winfo_class() == 'Button':
                out.append(child.cget('text'))
            out += all_button_texts(child)
        return out

    check('Keyboard button opens a panel with the q key',
          len(tops) == 1 and 'q' in all_button_texts(tops[0]))
    root.destroy()
    check('window builds with title Sweet Runner', title == 'Sweet Runner')
except Exception as e:
    print('SKIP - window smoke test (no display):', type(e).__name__)

# 13. Settings show parses the tool's JSON and passes --file.
SETTINGS_JSON = ('{"ram_gib": 4, "smp": 2, "panel": "750x1334", '
                 '"scale": 1.0, "tb_size": 4096, "gpu": false, '
                 '"input": "both", "display": "sdl", '
                 '"cpu": "cortex-a76"}\n')
m, fake, logs = model({'show': SETTINGS_JSON}, settings_file='/tmp/s.json')
shown = m.settings_show()
check('settings show returns the parsed dict',
      shown is not None and shown['smp'] == 2
      and shown['panel'] == '750x1334')
check('settings show calls sweet-settings.py --file FILE show',
      'sweet-settings.py' in fake.cmds[0][-4]
      and fake.cmds[0][-3:] == ['--file', '/tmp/s.json', 'show'])

# 14. Settings show failure is honest, not a guess.
m, fake, logs = model({'show': ''}, fail_on={'sweet-settings.py'})
check('failed settings show returns None', m.settings_show() is None)
m, fake, logs = model({'show': 'not json\n'})
check('non-JSON settings show returns None', m.settings_show() is None)

# 15. Settings set calls set KEY VALUE; a refused value returns False.
m, fake, logs = model({'default': 'smp = 2\n'})
ok, text = m.settings_set('smp', 2)
check('settings set calls sweet-settings.py set KEY VALUE',
      ok and text == 'smp = 2'
      and fake.cmds[0][-3:] == ['set', 'smp', '2'])
m, fake, logs = model({'default': 'smp: must be 1-8 vCPUs\n'},
                      fail_on={'sweet-settings.py'})
ok, _ = m.settings_set('smp', 99)
check('failed settings set returns False and is logged',
      ok is False and any('failed (exit 1)' in line for line in logs))

# 16. Settings qemu-args joins the flags into one line.
m, fake, logs = model({'qemu-args': '--smp\n2\n--panel\n750x1334\n'})
check('settings qemu-args joins the flags into one line',
      m.settings_qemu_args() == '--smp 2 --panel 750x1334')
m, fake, logs = model({'qemu-args': ''}, fail_on={'sweet-settings.py'})
check('failed qemu-args returns empty string',
      m.settings_qemu_args() == '')

# 17. Settings reset calls reset with no key (all defaults).
m, fake, logs = model({'default': 'all settings reset to defaults\n'})
check('settings reset calls sweet-settings.py reset',
      m.settings_reset() is True and fake.cmds[0][-1] == 'reset')

# 18. Snapshot list parses `info snapshots`, newest last is the last
# known good; empty and failure are distinct.
INFO = ('List of snapshots present on all disks:\n'
        'ID        TAG                       VM SIZE                DATE       VM CLOCK\n'
        '1         clean                     1.1G 2026-12-01 08:00:00   00:00:10.000\n'
        '2         after                     1.2G 2026-12-01 09:00:00   00:01:00.000\n')
m, fake, logs = model({'snapshot-list': INFO})
check('snapshot list parses names oldest first',
      m.snapshots_list() == ['clean', 'after'])
check('newest snapshot is the last known good',
      m.last_known_good == 'after')
check('snapshot list calls sweet-runner.py snapshot-list',
      fake.cmds[0][-1] == 'snapshot-list')
m, fake, logs = model({'snapshot-list': '(no snapshots)\n'})
check('snapshot list with none returns empty list',
      m.snapshots_list() == [] and m.last_known_good is None)
m, fake, logs = model({'snapshot-list': ''}, fail_on={'snapshot-list'})
check('failed snapshot list returns None',
      m.snapshots_list() is None)
m, fake, logs = model({'snapshot-list':
                       'There is no snapshot available.\n'})
check('QEMU empty-list wording parses to no snapshots',
      m.snapshots_list() == [])

# 18b. A non-ASCII snapshot name survives the UI round trip under a
# cp1252 parent (issue #40). The UI decodes every child pipe as
# UTF-8, but a Windows Python child with a redirected stdout defaults
# to the ANSI code page, so `café` came back `caf` + U+FFFD and the UI
# then used the corrupt string as the snapshot identifier. The fix is
# in RunnerModel._run, which pins PYTHONIOENCODING=utf-8 in the
# child's environment. The fixture runs the REAL sweet-runner.py
# against the REAL FakeQmp from test_sweet_runner.py (TCP loopback,
# so it runs on Windows too — no AF_UNIX anywhere), with the parent
# modelling a Windows launch by carrying PYTHONIOENCODING=cp1252.
# The control runs the child directly under the same cp1252 parent
# and decodes its bytes the way _run does: without the override the
# name corrupts, so the main check is not vacuous.
import subprocess
from test_sweet_runner import FakeQmp as _TcpFakeQmp, run_cli

_40_fake = _TcpFakeQmp(list_text='ID TAG\n1 café\n')
_40_fake.start()
_40_env = dict(os.environ)
_40_env['PYTHONIOENCODING'] = 'cp1252'
_40_raw = subprocess.run(
    [sys.executable, os.path.join(HERE, 'sweet-runner.py'),
     '--mon', f'tcp:127.0.0.1:{_40_fake.port}', 'snapshot-list'],
    env=_40_env, capture_output=True, timeout=60)
_40_fake.close()
check('control: the child really emits cp1252 under a cp1252 parent',
      _40_raw.returncode == 0
      and 'caf�' in _40_raw.stdout.decode('utf-8', 'replace'),
      f'rc={_40_raw.returncode} out={_40_raw.stdout!r}')
_40_old_io = os.environ.get('PYTHONIOENCODING')
os.environ['PYTHONIOENCODING'] = 'cp1252'
try:
    _40_fake = _TcpFakeQmp(list_text='ID TAG\n1 café\n')
    _40_fake.start()
    _40_real = ui.RunnerModel(mon=f'tcp:127.0.0.1:{_40_fake.port}',
                              log=lambda l: None)
    _40_names = _40_real.snapshots_list()
    _40_fake.close()
finally:
    if _40_old_io is None:
        os.environ.pop('PYTHONIOENCODING', None)
    else:
        os.environ['PYTHONIOENCODING'] = _40_old_io
check('snapshot list keeps a non-ASCII name exact under a cp1252 parent',
      _40_names == ['café'] and _40_real.last_known_good == 'café',
      f'names={_40_names!r}')

# Exercise the real mutation commands with the tag parsed from the list.
# Each runner subprocess opens its own one-connection monitor fixture.
for action, command in [('snapshot-save', 'savevm'), ('rollback', 'loadvm'),
                        ('snapshot-delete', 'delvm')]:
    monitor = _TcpFakeQmp(list_text='')
    monitor.start()
    try:
        if action == 'rollback':
            _40_real.mon = f'tcp:127.0.0.1:{monitor.port}'
            success = _40_real.snapshot_rollback() == 'snapshot loaded: café'
        else:
            result = run_cli([action, _40_real.last_known_good or ''], monitor)
            success = result.returncode == 0
        check(f'{action} sends the listed Unicode tag unchanged',
              success and ('human-monitor-command', {'command-line': command + ' café'})
              in monitor.commands, repr(monitor.commands))
    finally:
        monitor.close()

# 19. Snapshot save calls snapshot-save and refreshes the list; a bad
# name never reaches the tool.
m, fake, logs = model({'snapshot-list': INFO,
                       'default': 'snapshot saved: clean\n'})
check('snapshot save calls sweet-runner.py snapshot-save NAME',
      m.snapshot_save('clean') == 'snapshot saved: clean'
      and fake.cmds[0][-2:] == ['snapshot-save', 'clean'])
check('snapshot save refreshes the list afterwards',
      fake.cmds[1][-1] == 'snapshot-list'
      and m.last_known_good == 'after')
m, fake, logs = model()
check('blank snapshot name is refused without calling the tool',
      m.snapshot_save('  ') == 'snapshot name must be one word, no spaces'
      and fake.cmds == [])
check('snapshot name with a space is refused without calling the tool',
      m.snapshot_save('my snap') == 'snapshot name must be one word, no spaces'
      and fake.cmds == [])

# 20. Snapshot load asks first, calls snapshot-load, clears paused.
m, fake, logs = model({'default': 'snapshot loaded: clean\n'})
m.paused = True
check('snapshot load calls sweet-runner.py snapshot-load NAME',
      m.snapshot_load('clean') == 'snapshot loaded: clean'
      and fake.cmds[0][-2:] == ['snapshot-load', 'clean'])
check('snapshot load clears the paused flag', m.paused is False)
m, fake, logs = model()
m.confirm = lambda msg: False
check('snapshot load cancelled on No runs nothing and says so',
      m.snapshot_load('clean') == 'snapshot load cancelled'
      and fake.cmds == [])

# 21. Snapshot delete asks first and refreshes the list afterwards.
m, fake, logs = model({'snapshot-list': INFO,
                       'default': 'snapshot deleted: clean\n'})
check('snapshot delete calls sweet-runner.py snapshot-delete NAME',
      m.snapshot_delete('clean') == 'snapshot deleted: clean'
      and fake.cmds[0][-2:] == ['snapshot-delete', 'clean'])
check('snapshot delete refreshes the list afterwards',
      fake.cmds[1][-1] == 'snapshot-list')
m, fake, logs = model()
m.confirm = lambda msg: False
check('snapshot delete cancelled on No runs nothing and says so',
      m.snapshot_delete('clean') == 'snapshot delete cancelled'
      and fake.cmds == [])

# 22. Rollback loads the newest snapshot; with none it says so.
m, fake, logs = model({'snapshot-list': INFO,
                       'default': 'snapshot loaded: after\n'})
check('rollback loads the last known good snapshot',
      m.snapshot_rollback() == 'snapshot loaded: after'
      and fake.cmds[0][-1] == 'snapshot-list'
      and fake.cmds[1][-2:] == ['snapshot-load', 'after'])
m, fake, logs = model({'snapshot-list': '(no snapshots)\n'})
check('rollback with no snapshots says so and loads nothing',
      m.snapshot_rollback() == 'no snapshots to roll back to'
      and len(fake.cmds) == 1)
m, fake, logs = model({'snapshot-list': INFO})
m.confirm = lambda msg: False
check('rollback cancelled on No runs no load',
      m.snapshot_rollback() == 'rollback cancelled'
      and all('snapshot-load' not in ' '.join(c) for c in fake.cmds))

# 23. Keyboard: one key press is one short-lived sweet-keys.py call.
m, fake, logs = model(mon='tcp:127.0.0.1:5555')
check('keyboard a calls sweet-keys.py with the key last',
      m.keyboard_press('a') == 'key a'
      and fake.cmds[0][1].endswith('sweet-keys.py')
      and fake.cmds[0][-1] == 'a')
check('keyboard call carries --mon and --outdir',
      '--mon' in fake.cmds[0] and 'tcp:127.0.0.1:5555' in fake.cmds[0]
      and '--outdir' in fake.cmds[0])

# 24. Shift latches for one key, then releases (OskModel from sweet-osk.py).
m, fake, logs = model()
check('shift tap reports shift once', m.keyboard_press('shift') == 'shift once')
check('shifted letter is sent as the capital',
      m.keyboard_press('a') == 'key A' and fake.cmds[-1][-1] == 'A')
check('shift releases after one key',
      m.keyboard_press('a') == 'key a' and fake.cmds[-1][-1] == 'a')

# 25. Double-tap shift locks caps until tapped again.
m, fake, logs = model()
m.keyboard_press('shift')
check('double-tap shift locks caps',
      m.keyboard_press('shift') == 'shift lock')
check('caps lock keeps capitals coming',
      m.keyboard_press('a') == 'key A'
      and m.keyboard_press('b') == 'key B')
check('shift tap releases caps lock',
      m.keyboard_press('shift') == 'shift off'
      and m.keyboard_press('c') == 'key c')

# 26. Digits page swaps the rows; letters page swaps them back.
m, fake, logs = model()
check('digits page reports 123', m.keyboard_press('page-digits') == '123')
check('digits rows start with 1',
      [a for _, a in m.osk_rows()[0]][0] == '1')
check('digit key is sent as itself',
      m.keyboard_press('1') == 'key 1' and fake.cmds[-1][-1] == '1')
check('letters page reports letters',
      m.keyboard_press('page-letters') == 'letters')
check('letter rows start with q again',
      [a for _, a in m.osk_rows()[0]][0] == 'q')
check('shift label follows the state machine',
      m.osk_shift_label() == 'shift')

# 27. Special keys go through sweet-keys.py by name.
m, fake, logs = model()
for key in ('ret', 'backspace', 'left', 'space'):
    m.keyboard_press(key)
check('ret/backspace/left/space each call sweet-keys.py by name',
      [c[-1] for c in fake.cmds] == ['ret', 'backspace', 'left', 'space'])

# 28. Hide taps outside the field with sweet-input.py.
m, fake, logs = model(mon='tcp:127.0.0.1:5555')
check('hide reports the tap',
      m.keyboard_press('hide') == 'hide: tap outside field')
check('hide calls sweet-input.py tap 562 300 on the panel',
      fake.cmds[0][1].endswith('sweet-input.py')
      and fake.cmds[0][-3:] == ['tap', '562', '300']
      and '--panel' in fake.cmds[0] and '1125x2436' in fake.cmds[0]
      and '--mon' in fake.cmds[0])

# 29. A failed key send surfaces in the status line.
m, fake, logs = model(fail_on={'sweet-keys.py'})
check('failed key press says so in the status line',
      m.keyboard_press('a') == 'key failed — see the log pane')
check('failed key press is logged with the exit code',
      any('failed (exit 1)' in line for line in logs))

# 30. Missing sweet-osk.py degrades honestly, no crash.
_orig_load_osk = ui.load_osk
ui.load_osk = lambda: None
m, fake, logs = model()
check('keyboard without sweet-osk.py reports unavailable',
      m.keyboard_press('a') == 'keyboard unavailable — sweet-osk.py not found'
      and fake.cmds == [])
ui.load_osk = _orig_load_osk

# 30b. Host keys: off by default, toggle on, physical keys forward
# as one short-lived sweet-keys.py call each.
m, fake, logs = model(mon='tcp:127.0.0.1:5555')
check('host keys are off by default',
      m.host_keys is False)
check('host key while off sends nothing and says nothing',
      m.host_key('a', 'a') is None and fake.cmds == [])
check('host keys toggle on reports it',
      m.host_keys_toggle()
      == 'host keys on — typing in this window goes to the guest'
      and m.host_keys is True)
check('host key a calls sweet-keys.py with a last',
      m.host_key('a', 'a') == 'host key a'
      and fake.cmds[-1][-1] == 'a')
check('host key Return maps to ret',
      m.host_key('Return') == 'host key ret'
      and fake.cmds[-1][-1] == 'ret')
check('host key BackSpace maps to backspace',
      m.host_key('BackSpace') == 'host key backspace'
      and fake.cmds[-1][-1] == 'backspace')
check('host key Prior maps to pgup',
      m.host_key('Prior') == 'host key pgup'
      and fake.cmds[-1][-1] == 'pgup')
check('host key Next maps to pgdn',
      m.host_key('Next') == 'host key pgdn'
      and fake.cmds[-1][-1] == 'pgdn')
check('host key F5 maps to f5',
      m.host_key('F5') == 'host key f5' and fake.cmds[-1][-1] == 'f5')
check('host key Delete maps to delete',
      m.host_key('Delete') == 'host key delete'
      and fake.cmds[-1][-1] == 'delete')
check('host key capital A goes as the capital',
      m.host_key('A', 'A') == 'host key A'
      and fake.cmds[-1][-1] == 'A')
check('host key ! goes as the shifted symbol',
      m.host_key('exclam', '!') == 'host key !'
      and fake.cmds[-1][-1] == '!')
check('host key ctrl+c goes as one combo call',
      m.host_key('c', '\x03', 4) == 'host key ctrl+c'
      and fake.cmds[-1][-1] == 'ctrl+c')
check('host key alt+x goes as one combo call',
      m.host_key('x', 'x', 8) == 'host key alt+x'
      and fake.cmds[-1][-1] == 'alt+x')
check('host key bare Shift_L sends nothing',
      m.host_key('Shift_L') is None
      and fake.cmds[-1][-1] == 'alt+x')
check('host key unknown media key sends nothing',
      m.host_key('XF86AudioPlay') is None
      and fake.cmds[-1][-1] == 'alt+x')
check('host key accented letter sends nothing',
      m.host_key('eacute', 'é') is None
      and fake.cmds[-1][-1] == 'alt+x')
check('host keys toggle off stops forwarding again',
      m.host_keys_toggle() == 'host keys off'
      and m.host_keys is False
      and m.host_key('a', 'a') is None)
m, fake, logs = model(fail_on={'sweet-keys.py'})
m.host_keys_toggle()
check('failed host key says so in the status line',
      m.host_key('a', 'a') == 'key failed — see the log pane')

# 30c. The Host keys toggle in the window flips the model.
# Needs a display; skipped headless.
try:
    import tkinter  # noqa: F401
    _hk_model = ui.RunnerModel(run=FakeRun(), log=lambda l: None)
    _hk_root = ui.build_window(_hk_model)
    _hk_root.update()
    _hk_bar = _hk_root.winfo_children()[0]
    _hk_texts = [w.cget('text') for w in _hk_bar.winfo_children()]
    check('window has a Host keys toggle', 'Host keys' in _hk_texts)
    _hk_toggle = [w for w in _hk_bar.winfo_children()
                  if w.cget('text') == 'Host keys'][0]
    _hk_toggle.invoke()
    _hk_root.update()
    check('Host keys toggle turns forwarding on',
          _hk_model.host_keys is True)
    _hk_toggle.invoke()
    _hk_root.update()
    check('Host keys toggle turns forwarding off again',
          _hk_model.host_keys is False)
    _hk_root.destroy()
except Exception as e:
    print('SKIP - Host keys window test (no display):',
          type(e).__name__, e)

# 31. Real end-to-end: the model drives the REAL sweet-keys.py and
# sweet-input.py against a fake QMP server (unix socket). Skipped
# where AF_UNIX is unavailable. Needs sweet-keys.py, sweet-input.py
# and qemu-sweet.py next to the runner (they live together in tools/).
import json
import socket
import threading

FAKE_QMP_SOCK = '/tmp/fake-qmp-runner-ui.sock'
_fake_qmp_received = []


class FakeQMP(threading.Thread):
    """Answers {"return": {}} to every QMP command and records them."""

    def __init__(self, path):
        super().__init__(daemon=True)
        self.path = path
        self.stop_flag = threading.Event()
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(path)
        self.srv.listen(5)
        self.srv.settimeout(0.2)

    def run(self):
        while not self.stop_flag.is_set():
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            f = conn.makefile('rw')
            f.write(json.dumps({'QMP': {'version': {'qemu': {'major': 11}}}}) + '\n')
            f.flush()
            while True:
                line = f.readline()
                if not line:
                    break
                _fake_qmp_received.append(json.loads(line))
                f.write(json.dumps({'return': {}}) + '\n')
                f.flush()
            conn.close()
        self.srv.close()


try:
    _qmp = FakeQMP(FAKE_QMP_SOCK)
    _qmp.start()
    _real = ui.RunnerModel(mon='unix:' + FAKE_QMP_SOCK, outdir='/tmp')
    _real.keyboard_press('a')
    _real.keyboard_press('shift')
    _real.keyboard_press('a')
    _real.keyboard_press('page-digits')
    _real.keyboard_press('!')
    _real.keyboard_press('hide')
    _real.host_keys_toggle()
    _real.host_key('a', 'a')
    _real.host_key('Return')
    _real.host_key('Delete')
    _qmp.stop_flag.set()
    _qmp.join(timeout=5)
    _sends = [m for m in _fake_qmp_received
              if m.get('execute') == 'send-key']
    _taps = [m for m in _fake_qmp_received
             if m.get('execute') == 'input-send-event']
    check('real sweet-keys.py sends qcode a for key a',
          _sends[0]['arguments']['keys'] == [{'type': 'qcode', 'data': 'a'}])
    check('real sweet-keys.py holds shift with a in one send-key call',
          _sends[1]['arguments']['keys'] == [
              {'type': 'qcode', 'data': 'shift'},
              {'type': 'qcode', 'data': 'a'}])
    check('real sweet-keys.py sends shift+1 for !',
          _sends[2]['arguments']['keys'] == [
              {'type': 'qcode', 'data': 'shift'},
              {'type': 'qcode', 'data': '1'}])
    check('real hide tap maps 562,300 onto the 1125x2436 panel',
          _taps[0]['arguments']['events'][0]['data']['value'] == 16383
          and _taps[0]['arguments']['events'][1]['data']['value'] == 4037
          and _taps[1]['arguments']['events'][0]['data']['down'] is False)
    check('real host key a sends qcode a',
          _sends[-3]['arguments']['keys'] == [{'type': 'qcode', 'data': 'a'}])
    check('real host key Return sends qcode ret',
          _sends[-2]['arguments']['keys'] == [{'type': 'qcode', 'data': 'ret'}])
    check('real host key Delete sends qcode delete',
          _sends[-1]['arguments']['keys'] == [{'type': 'qcode', 'data': 'delete'}])
except Exception as e:
    print('SKIP - fake-QMP end-to-end test:', type(e).__name__, e)

# 32. Bridge ping: answered reports the version; no answer is the gate.
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n'},
                      mon='tcp:127.0.0.1:5555')
check('bridge ping answered reports the version',
      m.bridge_status() == (True, 'guest bridge ok (version 1)')
      and m.bridge_ok is True)
check('bridge ping calls sweetctl.py ping with --mon and --outdir',
      fake.cmds[0][1].endswith('sweetctl.py')
      and fake.cmds[0][-1] == 'ping'
      and '--mon' in fake.cmds[0] and '--outdir' in fake.cmds[0])
m, fake, logs = model({'ping': ''}, fail_on={'ping'})
check('bridge ping unanswered is the helper-not-installed gate',
      m.bridge_status() == (False, 'guest helper not installed yet — '
                            'file send and clipboard are disabled')
      and m.bridge_ok is False)

# 33. File send: refusals never reach the tool; the gate blocks a send
# while the helper is down; success reports the guest destination.
import tempfile
_picfile = tempfile.NamedTemporaryFile(suffix='.jpg', delete=False)
_picfile.write(b'\x89PNG fake photo bytes')
_picfile.close()
_txtfile = tempfile.NamedTemporaryFile(suffix='.txt', delete=False)
_txtfile.write(b'hello guest')
_txtfile.close()
m, fake, logs = model()
check('blank file path is refused without calling the tool',
      m.files_send('  ') == 'pick a file to send first' and fake.cmds == [])
check('missing file is refused without calling the tool',
      m.files_send('/tmp/no-such-file-xyz.jpg')
      == 'not a file: /tmp/no-such-file-xyz.jpg' and fake.cmds == [])
_tmpdir = tempfile.mkdtemp()
check('a directory is refused without calling the tool',
      m.files_send(_tmpdir) == f'not a file: {_tmpdir}' and fake.cmds == [])
m, fake, logs = model({'ping': ''}, fail_on={'ping'})
check('file send with no bridge answer returns the gate, no file-put',
      m.files_send(_picfile.name) == 'guest helper not installed yet — '
      'file send and clipboard are disabled'
      and len(fake.cmds) == 1 and fake.cmds[0][-1] == 'ping')
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n',
                       'default': 'file-put pic.jpg -> '
                       '/var/mobile/Media/pic.jpg (21 bytes, sha256 '
                       'abcdef123456…)\n'})
check('file send reports the guest destination',
      m.files_send(_picfile.name)
      == 'sent pic.jpg → /var/mobile/Media/pic.jpg (21 bytes)'
      and m.last_file == '/var/mobile/Media/pic.jpg')
check('file send calls sweetctl.py file-put with the path last',
      fake.cmds[1][1].endswith('sweetctl.py')
      and fake.cmds[1][-2:] == ['file-put', _picfile.name])
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n',
                       'default': 'file-put notes.txt -> '
                       '/var/mobile/Media/Downloads/notes.txt (11 bytes, '
                       'sha256 abcdef123456…)\n'})
check('a .txt file reports the Downloads destination',
      m.files_send(_txtfile.name) == 'sent notes.txt → '
      '/var/mobile/Media/Downloads/notes.txt (11 bytes)')
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n'},
                      fail_on={'file-put'})
check('failed file send says so in the status line',
      m.files_send(_picfile.name) == 'file send failed — see the log pane')

# 34. Clipboard copy: blank text refused, gate blocks it, success and
# failure surface in the status line.
m, fake, logs = model()
check('blank clipboard text is refused without calling the tool',
      m.clip_set('   ') == 'type text to copy first' and fake.cmds == [])
m, fake, logs = model({'ping': ''}, fail_on={'ping'})
check('clipboard copy with no bridge answer returns the gate',
      m.clip_set('hello') == 'guest helper not installed yet — '
      'file send and clipboard are disabled'
      and len(fake.cmds) == 1 and fake.cmds[0][-1] == 'ping')
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n',
                       'default': 'clipboard set on guest\n'})
check('clipboard copy calls sweetctl.py clip-set with the text',
      m.clip_set('hello') == 'clipboard set on guest'
      and fake.cmds[1][-2:] == ['clip-set', 'hello'])
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n'},
                      fail_on={'clip-set'})
check('failed clipboard copy says so in the status line',
      m.clip_set('hello') == 'clipboard copy failed — see the log pane')

# 35. Clipboard paste: text lands in last_clip, empty is honest,
# gate and failure leave last_clip None.
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n',
                       'default': 'hello guest\n'})
check('clipboard paste returns the text in last_clip',
      m.clip_get() == 'pasted from guest' and m.last_clip == 'hello guest')
check('clipboard paste calls sweetctl.py clip-get',
      fake.cmds[1][-1] == 'clip-get')
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n',
                       'default': '\n'})
check('empty guest clipboard says so and last_clip is empty',
      m.clip_get() == 'guest clipboard is empty' and m.last_clip == '')
m, fake, logs = model({'ping': ''}, fail_on={'ping'})
check('clipboard paste with no bridge answer returns the gate',
      m.clip_get() == 'guest helper not installed yet — '
      'file send and clipboard are disabled' and m.last_clip is None
      and len(fake.cmds) == 1)
m, fake, logs = model({'ping': 'guest bridge ok (version 1)\n'},
                      fail_on={'clip-get'})
check('failed clipboard paste says so and last_clip is None',
      m.clip_get() == 'clipboard paste failed — see the log pane'
      and m.last_clip is None)

# 36. Files panel in the window: opens with Send / Copy / Paste, and
# the buttons are disabled while the bridge does not answer.
try:
    import tkinter  # noqa: F401
    _fmodel = ui.RunnerModel(
        run=FakeRun({'ping': 'guest bridge ok (version 1)\n'}),
        log=lambda l: None)
    _froot = ui.build_window(_fmodel)
    _froot.update()
    _fbar = _froot.winfo_children()[0]
    check('window has a Files button', 'Files' in
          [w.cget('text') for w in _fbar.winfo_children()])
    _fbtn = [w for w in _fbar.winfo_children()
             if w.cget('text') == 'Files'][0]
    _fbtn.invoke()
    _froot.update()
    _ftops = [w for w in _froot.winfo_children()
              if w.winfo_class() == 'Toplevel']

    def _panel_buttons(widget):
        out = []
        for child in widget.winfo_children():
            if child.winfo_class() == 'Button':
                out.append((child.cget('text'), child.cget('state')))
            out += _panel_buttons(child)
        return out

    check('Files button opens one panel',
          len(_ftops) == 1 and _ftops[0].title() == 'Files')
    _fbtns = _panel_buttons(_ftops[0])
    check('Files panel has Send to guest, Copy to guest, Paste from guest',
          {'Send to guest', 'Copy to guest', 'Paste from guest'}
          <= {t for t, _ in _fbtns})
    check('Files panel buttons are enabled while the bridge answers',
          all(s == 'normal' for t, s in _fbtns
              if t in ('Send to guest', 'Copy to guest', 'Paste from guest')))
    check('Files panel pinged the bridge on open',
          _fmodel.bridge_ok is True)
    _froot.destroy()
    # Gate: no bridge answer disables the buttons and records the gate.
    _gmodel = ui.RunnerModel(run=FakeRun({'ping': ''}, fail_on={'ping'}),
                             log=lambda l: None)
    _groot = ui.build_window(_gmodel)
    _groot.update()
    _gbtn = [w for w in _groot.winfo_children()[0].winfo_children()
             if w.cget('text') == 'Files'][0]
    _gbtn.invoke()
    _groot.update()
    _gtops = [w for w in _groot.winfo_children()
              if w.winfo_class() == 'Toplevel']
    _gbtns = _panel_buttons(_gtops[0])
    check('Files panel buttons are disabled while the bridge is down',
          all(s == 'disabled' for t, s in _gbtns
              if t in ('Send to guest', 'Copy to guest', 'Paste from guest')))
    check('Files panel records the helper-not-installed gate',
          _gmodel.bridge_ok is False
          and 'guest helper not installed yet' in _gmodel.bridge_line)
    _groot.destroy()
except Exception as e:
    print('SKIP - Files panel window test (no display):',
          type(e).__name__, e)

# 37. Real end-to-end: the model drives the REAL sweetctl.py against a
# fake framed bridge server on TCP loopback (issue #6: sweetctl speaks
# TCP only now, so the fake does too — no AF_UNIX anywhere, and this
# block runs on Windows as well). Needs sweetctl.py next to the runner
# (it lives in tools/).
import hashlib
import struct

_FAKE_BRIDGE_DIR = '/tmp/fake-bridge-runner-ui'


def _json_end(body):
    """Byte offset just past the first complete JSON object in body
    (same byte scan sweetctl.py uses, so binary payloads never break
    the split)."""
    depth = 0
    in_str = False
    esc = False
    for i, b in enumerate(body):
        if in_str:
            if esc:
                esc = False
            elif b == 0x5c:
                esc = True
            elif b == 0x22:
                in_str = False
        else:
            if b == 0x22:
                in_str = True
            elif b == 0x7b:
                depth += 1
            elif b == 0x7d:
                depth -= 1
                if depth == 0:
                    return i + 1
    return None


class FakeBridge(threading.Thread):
    """Answers the framed bridge protocol: ping, clip-set/get,
    file-put (chunked, whole-file sha256 in the final ack)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.stop_flag = threading.Event()
        self.clip = ''
        self.files = {}  # name -> bytes received
        # TCP loopback on a free port (issue #6): the same wire a
        # Windows box uses. Bound here so the endpoint is known
        # before the thread starts.
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.bind(('127.0.0.1', 0))
        self.port = self.srv.getsockname()[1]
        self.endpoint = f'tcp:127.0.0.1:{self.port}'
        self.srv.listen(5)
        self.srv.settimeout(0.2)

    def _read_exact(self, conn, n):
        buf = b''
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def _read_frame(self, conn):
        raw = self._read_exact(conn, 4)
        if raw is None:
            return None
        (n,) = struct.unpack('>I', raw)
        if n == 0 or n > 64 * 1024 * 1024:
            return None
        body = self._read_exact(conn, n)
        if body is None:
            return None
        end = _json_end(body)
        if end is None:
            return None
        return json.loads(body[:end]), body[end:]

    def _send(self, conn, header):
        body = json.dumps(header).encode()
        conn.sendall(struct.pack('>I', len(body)) + body)

    def run(self):
        while not self.stop_flag.is_set():
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            conn.settimeout(5)
            try:
                while True:
                    frame = self._read_frame(conn)
                    if frame is None:
                        break
                    header, payload = frame
                    cmd = header.get('cmd')
                    if cmd == 'ping':
                        self._send(conn, {'ok': True, 'version': '1'})
                    elif cmd == 'clip-set':
                        self.clip = header.get('text', '')
                        self._send(conn, {'ok': True})
                    elif cmd == 'clip-get':
                        self._send(conn, {'ok': True, 'text': self.clip})
                    elif cmd == 'file-put':
                        name = header.get('path')
                        seq = header.get('seq', 0)
                        chunks = header.get('chunks', 1)
                        if seq == 0:
                            self.files[name] = b''
                        self.files[name] += payload
                        if seq < chunks - 1:
                            self._send(conn, {'ok': True, 'seq': seq})
                        else:
                            self._send(conn, {'ok': True, 'sha256':
                                              hashlib.sha256(
                                                  self.files[name]).hexdigest()})
                    else:
                        self._send(conn, {'ok': False,
                                          'error': 'unknown cmd'})
            except OSError:
                pass
            finally:
                conn.close()
        self.srv.close()


try:
    os.makedirs(_FAKE_BRIDGE_DIR, exist_ok=True)
    _bridge = FakeBridge()
    _bridge.start()
    # sweetctl reads the endpoint from OUTDIR/bridge.txt (the file the
    # launcher writes), so the fake writes it the same way.
    with open(os.path.join(_FAKE_BRIDGE_DIR, 'bridge.txt'), 'w') as f:
        f.write(_bridge.endpoint + '\n')
    _real2 = ui.RunnerModel(outdir=_FAKE_BRIDGE_DIR)
    check('real sweetctl ping answers through the fake bridge',
          _real2.bridge_status() == (True, 'guest bridge ok (version 1)'))
    _pic = os.path.join(_FAKE_BRIDGE_DIR, 'pic.jpg')
    _pic_bytes = os.urandom(70000)  # > 64 KiB: multi-chunk file-put
    with open(_pic, 'wb') as f:
        f.write(_pic_bytes)
    check('real file-put sends a photo byte-identical, to Media',
          _real2.files_send(_pic) ==
          'sent pic.jpg → /var/mobile/Media/pic.jpg (70000 bytes)'
          and _bridge.files.get('pic.jpg') == _pic_bytes)
    _txt = os.path.join(_FAKE_BRIDGE_DIR, 'notes.txt')
    # Binary write: text mode would turn '\n' into '\r\n' on Windows,
    # making the file 13 bytes there and 12 here, so the byte count
    # below would only pass on Linux.
    with open(_txt, 'wb') as f:
        f.write(b'hello guest\n')
    check('real file-put sends a .txt file to Downloads',
          _real2.files_send(_txt) ==
          'sent notes.txt → /var/mobile/Media/Downloads/notes.txt '
          '(12 bytes)')
    check('real clip-set/clip-get round-trips text with a newline',
          _real2.clip_set('hello\nguest') == 'clipboard set on guest'
          and _real2.clip_get() == 'pasted from guest'
          and _real2.last_clip == 'hello\nguest')
    _bridge.stop_flag.set()
    _bridge.join(timeout=5)
except Exception as e:
    print('SKIP - fake-bridge end-to-end test:', type(e).__name__, e)

# 38. Wizard: Windows paths map to WSL2 paths; other paths pass through.
check('wizard WSL path maps D:\\ios\\image to /mnt/d/ios/image',
      ui.RunnerModel.wizard_wsl_path(r'D:\ios\image')
      == '/mnt/d/ios/image')
check('wizard WSL path maps C:/x/y to /mnt/c/x/y',
      ui.RunnerModel.wizard_wsl_path('C:/x/y') == '/mnt/c/x/y')
check('wizard WSL path leaves a Linux path alone',
      ui.RunnerModel.wizard_wsl_path('/tmp/img') == '/tmp/img')

# 39. Wizard budget: free space on the image volume, with the time
# budget in the line; a not-yet-created dir measures its volume.
_wdir = tempfile.mkdtemp()
import shutil as _shutil
_free_gb = _shutil.disk_usage(_wdir).free / (1024 ** 3)
m, fake, logs = model(image_dir=_wdir)
_ok, _line = m.wizard_budget()
check('wizard budget reports the real free space and the 20 GB floor',
      _ok is (_free_gb >= 20) and 'need ≥ 20 GB' in _line
      and 'first cold boot is ~38 min' in _line)
m, fake, logs = model(image_dir=os.path.join(_wdir, 'not-yet', 'image'))
_ok, _line = m.wizard_budget()
check('wizard budget measures the volume for a missing image dir',
      _ok is (_free_gb >= 20) and _wdir in _line)

# 40. Wizard QEMU check: the pinned 11.1.0 passes, anything else names
# the pinned installer, a missing binary is plain.
m, fake, logs = model({'--version': 'QEMU emulator version 11.1.0 '
                                    '(v11.1.0-12130-ge470268ff4)\n'})
check('wizard QEMU check passes on the pinned 11.1.0',
      m.wizard_check_qemu() == (True, 'QEMU 11.1.0 (pinned installer)'))
check('wizard QEMU check calls qemu-system-aarch64 --version',
      fake.cmds[0][-2:] == ['qemu-system-aarch64', '--version'])
m, fake, logs = model({'--version': 'QEMU emulator version 10.0.0\n'})
_ok, _line = m.wizard_check_qemu()
check('wizard QEMU check refuses 10.0.0 and names the pinned installer',
      _ok is False and 'expected 11.1.0' in _line
      and 'qemu-w64-setup-20260811.exe' in _line)
m, fake, logs = model({'--version': ''}, fail_on={'qemu-system-aarch64'})
check('wizard QEMU check with no binary says so plainly',
      m.wizard_check_qemu()[0] is False
      and 'QEMU not found' in m.wizard_check_qemu()[1])
m, fake, logs = model({'--version': 'something else entirely\n'})
check('wizard QEMU check with unreadable output says so',
      m.wizard_check_qemu()[0] is False
      and 'version unreadable' in m.wizard_check_qemu()[1])

# 41. Wizard WSL2 check: absent WSL2 closes path A, a failed probe
# names the prerequisites, a passing probe is plain.
_WSLS = 'sudo -n modprobe hfsplus && test -e /dev/fuse && sudo -n losetup -f >/dev/null && echo WSL-OK'
m, fake, logs = model(fail_on={'--status'})
check('wizard WSL2 check with no WSL2 closes path A, keeps path B',
      m.wizard_check_wsl() == (False, 'WSL2 not found — path A (build '
                              'under WSL2) is closed; path B (download) '
                              'still works'))
m, fake, logs = model({'--status': 'Default Distribution: Ubuntu\n',
                       _WSLS: ''}, fail_on={'modprobe hfsplus'})
_ok, _line = m.wizard_check_wsl()
check('wizard WSL2 check with a failed probe names the prerequisites',
      _ok is False and 'hfsplus, FUSE, loop mounts or sudo' in _line
      and 'path A is closed' in _line)
m, fake, logs = model({'--status': 'Default Distribution: Ubuntu\n',
                       _WSLS: 'WSL-OK\n'})
check('wizard WSL2 check passes when the probe answers WSL-OK',
      m.wizard_check_wsl() == (True, 'WSL2 ready: hfsplus + FUSE + '
                              'loop mounts + sudo'))

# 42. Wizard CI image check: a live artifact is found with its run id,
# an expired one is "no image published yet", a gh failure is plain.
_GH_ART = ('repos/albrans1bas-beep/ios-sweet/actions/artifacts'
           '?name=ios-rootfs&per_page=5')
m, fake, logs = model({_GH_ART: '{"artifacts": [{"id": 123, '
                                '"expired": false, "workflow_run": '
                                '{"id": 456}}]}'})
check('wizard CI image check finds a live artifact and its run id',
      m.wizard_ci_image() == (True, 'CI image found: ios-rootfs '
                              'artifact 123 from run 456')
      and m.ci_image == (456, 123))
check('wizard CI image check calls gh api on the artifacts endpoint',
      fake.cmds[0][:2] == ['gh', 'api'] and 'ios-rootfs' in fake.cmds[0][-1])
m, fake, logs = model({_GH_ART: '{"artifacts": [{"id": 123, '
                                '"expired": true, "workflow_run": '
                                '{"id": 456}}]}'})
check('wizard CI image check with only an expired artifact says so',
      m.wizard_ci_image() == (False, 'no image published yet: run '
                              'rootfs.yml with keep_image on, or build '
                              'locally (path A)'))
m, fake, logs = model(fail_on={'gh'})
check('wizard CI image check with gh failing names gh login',
      m.wizard_ci_image()[0] is False
      and 'is gh logged in' in m.wizard_ci_image()[1])
m, fake, logs = model({_GH_ART: 'not json\n'})
check('wizard CI image check with non-JSON output says so',
      m.wizard_ci_image()[0] is False
      and 'unexpected output' in m.wizard_ci_image()[1])

# 43. Wizard download (path B): the .gz is extracted to a temp name
# and renamed into place, the .gz is removed, and the kernel comes
# from kernel-latest; a missing .gz is reported, not hidden.
import gzip as _gzip
_idir = tempfile.mkdtemp()
_gzpath = os.path.join(_idir, 'rootfs.img.gz')
with _gzip.open(_gzpath, 'wb') as f:
    f.write(b'fake-rootfs-bytes')
m, fake, logs = model(image_dir=_idir)
m.ci_image = (456, 123)
check('wizard download extracts the image and fetches the kernel',
      m.wizard_download_image() == 'downloaded: rootfs.img + '
      'kernel/kernel.development.sweet — pack the payload to finish '
      '(path A, payload step)'
      and open(os.path.join(_idir, 'rootfs.img'), 'rb').read()
      == b'fake-rootfs-bytes'
      and not os.path.exists(_gzpath))
check('wizard download calls gh run download -n ios-rootfs',
      fake.cmds[0][:3] == ['gh', 'run', 'download']
      and fake.cmds[0][-4:] == ['-n', 'ios-rootfs', '-D', _idir])
check('wizard download calls gh release download kernel-latest',
      fake.cmds[1][:4] == ['gh', 'release', 'download', 'kernel-latest']
      and fake.cmds[1][-3:] == ['--pattern',
                                'kernel.development.sweet', '--clobber'])
_idir2 = tempfile.mkdtemp()
m, fake, logs = model(image_dir=_idir2)
m.ci_image = (456, 123)
check('wizard download with a missing .gz says so and extracts nothing',
      m.wizard_download_image() == 'download finished but '
      'rootfs.img.gz is missing — see the log pane'
      and not os.path.exists(os.path.join(_idir2, 'rootfs.img')))

# 44. Wizard step table: six steps in build order, the pinned
# device/build in the IPSW command, the dmgs command over
# sweet-dmgs.py, dsc over sweet-dsc-patch.py.
m, fake, logs = model(wsl_tools='/home/user/ios-sweet',
                      image_dir=_idir2)
_steps = m.wizard_steps()
check('wizard step table has six steps in build order',
      [s['key'] for s in _steps] == ['ipsw', 'dmgs', 'root', 'tweaks',
                                    'dsc', 'payload'])
check('wizard dsc step is blocked until the tweaks are done',
      {s['key']: s['state'] for s in _steps}['dsc'] == 'blocked')
check('wizard dmgs step is blocked until the IPSW exists',
      {s['key']: s['state'] for s in _steps}['dmgs'] == 'blocked')
_ipsw_cmd = ' '.join(m.wizard_step_cmd('ipsw'))
check('wizard IPSW command pins iPhone10,3 build 20H392 and fetches ipsw',
      'iPhone10,3' in _ipsw_cmd and '20H392' in _ipsw_cmd
      and 'blacktop/ipsw' in _ipsw_cmd
      and 'ipswbin download ipsw' in _ipsw_cmd)
check('wizard IPSW command runs under WSL2 from the checkout',
      m.wizard_step_cmd('ipsw')[0] == 'wsl'
      and '/home/user/ios-sweet' in _ipsw_cmd)
_payload_cmd = ' '.join(m.wizard_step_cmd('payload'))
check('wizard payload command runs mkadt.py then mkpayload.py',
      'mkadt.py' in _payload_cmd and 'mkpayload.py' in _payload_cmd
      and 'kernel.development.sweet' in _payload_cmd
      and 'payload.bin' in _payload_cmd)
_dmgs_cmd = ' '.join(m.wizard_step_cmd('dmgs'))
check('wizard dmgs command runs sweet-dmgs.py under WSL2',
      m.wizard_step_cmd('dmgs')[0] == 'wsl'
      and 'tools/sweet-dmgs.py' in _dmgs_cmd
      and 'ipsw.ipsw' in _dmgs_cmd and '--out' in _dmgs_cmd
      and '/home/user/ios-sweet' in _dmgs_cmd)
_dsc_cmd = ' '.join(m.wizard_step_cmd('dsc'))
check('wizard dsc command runs sweet-dsc-patch.py under WSL2',
      m.wizard_step_cmd('dsc')[0] == 'wsl'
      and 'tools/sweet-dsc-patch.py' in _dsc_cmd
      and '--image' in _dsc_cmd and 'rootfs.img' in _dsc_cmd
      and '/home/user/ios-sweet' in _dsc_cmd)
m, fake, logs = model(image_dir=_idir2)
check('wizard step command is None without the WSL2 checkout set',
      m.wizard_step_cmd('ipsw') is None)

# 45. Wizard run step: refusals in order, skip-when-done, marker for
# the tweaks step, failure naming the fix.
m, fake, logs = model(image_dir=_idir2)
check('wizard run step without the WSL2 checkout refuses to run',
      m.wizard_run_step('ipsw') == 'set the repo checkout inside WSL2 '
      'first — the build steps run there, not on Windows'
      and fake.cmds == [])
m, fake, logs = model(image_dir=_idir2, wsl_tools='/home/user/ios-sweet')
check('wizard run step for dmgs is blocked until the IPSW exists',
      m.wizard_run_step('dmgs') == 'Extract the three OS dmgs: run '
      'Download the IPSW first' and fake.cmds == [])
open(os.path.join(_idir2, 'ipsw.ipsw'), 'w').close()
check('wizard dmgs step is ready once the IPSW exists',
      m.wizard_step_state('dmgs') == 'ready')
# The fake run cannot create files, so the dmgs success path runs in
# its own dir with a run that stages the tool's output the way
# sweet-dmgs.py would.
_idir_dmgs = tempfile.mkdtemp()
open(os.path.join(_idir_dmgs, 'ipsw.ipsw'), 'w').close()
_dmgs_cmds = []


def _dmgs_run(cmd):
    _dmgs_cmds.append(cmd)
    os.makedirs(os.path.join(_idir_dmgs, 'dmgs'), exist_ok=True)
    open(os.path.join(_idir_dmgs, 'dmgs', 'OS.dmg'), 'w').close()
    return 0, 'extracted 3 dmgs -> dmgs/ (123 bytes total)\n', ''


m, fake, logs = model(image_dir=_idir_dmgs,
                      wsl_tools='/home/user/ios-sweet')
m.run = _dmgs_run
check('wizard dmgs step runs sweet-dmgs.py and reports done',
      m.wizard_run_step('dmgs') == 'Extract the three OS dmgs: done'
      and 'sweet-dmgs.py' in ' '.join(_dmgs_cmds[0])
      and os.path.isfile(os.path.join(_idir_dmgs, 'dmgs', 'OS.dmg')))
# A dmgs failure names the step and its fix (fresh dir: the step is
# not already done there).
_idir4 = tempfile.mkdtemp()
open(os.path.join(_idir4, 'ipsw.ipsw'), 'w').close()
m, fake, logs = model(fail_on={'sweet-dmgs.py'}, image_dir=_idir4,
                      wsl_tools='/home/user/ios-sweet')
_dmgs_fail = m.wizard_run_step('dmgs')
check('wizard dmgs step failure names the step and its fix',
      _dmgs_fail.startswith('Extract the three OS dmgs failed — ')
      and 'BuildManifest.plist' in _dmgs_fail)
m, fake, logs = model(image_dir=_idir2, wsl_tools='/home/user/ios-sweet')
check('wizard run step with its output present is skipped',
      m.wizard_run_step('ipsw') == 'Download the IPSW: already done — '
      'skipped' and fake.cmds == [])
check('wizard run step for root is blocked until the dmgs exist',
      m.wizard_run_step('root') == 'Build the HFS+ root: run Extract '
      'the three OS dmgs first' and fake.cmds == [])
os.makedirs(os.path.join(_idir2, 'dmgs'), exist_ok=True)
open(os.path.join(_idir2, 'dmgs', 'OS.dmg'), 'w').close()
m, fake, logs = model({'default': 'mkiosroot: done\n'},
                      fail_on={'mkiosroot.sh'}, image_dir=_idir2,
                      wsl_tools='/home/user/ios-sweet')
check('wizard run step failure names the step and its fix',
      m.wizard_run_step('root').startswith('Build the HFS+ root failed — ')
      and 'apfs-fuse' in m.wizard_run_step('root'))
open(os.path.join(_idir2, 'rootfs.img'), 'w').close()
m, fake, logs = model(image_dir=_idir2, wsl_tools='/home/user/ios-sweet')
check('wizard tweaks step writes its marker on success',
      m.wizard_run_step('tweaks') == 'Apply SWEET root tweaks: done'
      and os.path.isfile(os.path.join(_idir2, '.wizard-tweaks-done')))
check('wizard tweaks step is skipped once its marker exists',
      m.wizard_run_step('tweaks') == 'Apply SWEET root tweaks: already '
      'done — skipped' and len(fake.cmds) == 1)
# The dsc step runs sweet-dsc-patch.py --image rootfs.img and writes
# its marker on success (fresh dir: the tweaks marker is staged, the
# dsc marker is not).
_idir5 = tempfile.mkdtemp()
open(os.path.join(_idir5, 'ipsw.ipsw'), 'w').close()
os.makedirs(os.path.join(_idir5, 'dmgs'), exist_ok=True)
open(os.path.join(_idir5, 'dmgs', 'OS.dmg'), 'w').close()
open(os.path.join(_idir5, 'rootfs.img'), 'w').close()
m, fake, logs = model(image_dir=_idir5, wsl_tools='/home/user/ios-sweet')
check('wizard run step for dsc is blocked until the tweaks are done',
      m.wizard_run_step('dsc') == 'Patch the DSC: run Apply SWEET root '
      'tweaks first' and fake.cmds == [])
open(os.path.join(_idir5, '.wizard-tweaks-done'), 'w').close()
_dsc_cmds = []


def _dsc_run(cmd):
    _dsc_cmds.append(cmd)
    return 0, 'patched 2 vaddrs\n', ''


m, fake, logs = model(image_dir=_idir5, wsl_tools='/home/user/ios-sweet')
m.run = _dsc_run
check('wizard dsc step runs sweet-dsc-patch.py and writes its marker',
      m.wizard_run_step('dsc') == 'Patch the DSC: done'
      and 'sweet-dsc-patch.py' in ' '.join(_dsc_cmds[0])
      and '--image' in ' '.join(_dsc_cmds[0])
      and os.path.isfile(os.path.join(_idir5, '.wizard-dsc-done')))
# A dsc failure names the step and its fix (fresh dir: the step is
# not already done there).
_idir6 = tempfile.mkdtemp()
open(os.path.join(_idir6, 'ipsw.ipsw'), 'w').close()
os.makedirs(os.path.join(_idir6, 'dmgs'), exist_ok=True)
open(os.path.join(_idir6, 'dmgs', 'OS.dmg'), 'w').close()
open(os.path.join(_idir6, 'rootfs.img'), 'w').close()
open(os.path.join(_idir6, '.wizard-tweaks-done'), 'w').close()
m, fake, logs = model(fail_on={'sweet-dsc-patch.py'}, image_dir=_idir6,
                      wsl_tools='/home/user/ios-sweet')
_dsc_fail = m.wizard_run_step('dsc')
check('wizard dsc step failure names the step and its fix',
      _dsc_fail.startswith('Patch the DSC failed — ')
      and 'prologue' in _dsc_fail)
open(os.path.join(_idir2, '.wizard-dsc-done'), 'w').close()
m, fake, logs = model(image_dir=_idir2, wsl_tools='/home/user/ios-sweet')
check('wizard payload step refuses without the kernel downloaded',
      m.wizard_run_step('payload') == 'Pack the payload: download the '
      'kernel first (path B, or gh release download kernel-latest)')

# 46. Wizard handoff: missing files named; all three present gives
# the exact boot command.
_idir3 = tempfile.mkdtemp()
m, fake, logs = model(image_dir=_idir3)
_ready, _line, _paths = m.wizard_handoff()
check('wizard handoff with nothing built names all three missing files',
      _ready is False and 'payload.bin' in _line
      and 'rootfs.img' in _line
      and 'kernel/kernel.development.sweet' in _line
      and _paths is None)
m, fake, logs = model(image_dir=_idir2)
open(os.path.join(_idir2, 'payload.bin'), 'w').close()
os.makedirs(os.path.join(_idir2, 'kernel'), exist_ok=True)
open(os.path.join(_idir2, 'kernel', 'kernel.development.sweet'),
     'w').close()
open(os.path.join(_idir2, '.wizard-dsc-done'), 'w').close()
_ready, _line, _paths = m.wizard_handoff()
check('wizard handoff with all three files is ready with the boot line',
      _ready is True and _line.startswith('boot: qemu-sweet.py '
      'payload.bin run/live')
      and '--overlay' in _line and '--display sdl' in _line
      and '--smp 2' in _line and '--disk rootfs.img' in _line
      and '--kernel kernel/kernel.development.sweet' in _line
      and set(_paths) == {'payload', 'rootfs', 'kernel'})
check('wizard status counts done steps and reports ready',
      m.wizard_status().startswith('wizard: 6/6 steps done — ready to boot'))

# 47. Wizard panel in the window: opens with the download button, the
# per-step Run buttons and the handoff button.
try:
    import tkinter  # noqa: F401
    _wmodel = ui.RunnerModel(run=FakeRun({'status': 'status: running (running=True)\n'}), log=lambda l: None)
    _wroot = ui.build_window(_wmodel)
    _wroot.update()
    _wbar = _wroot.winfo_children()[0]
    check('window has a Wizard button', 'Wizard' in
          [w.cget('text') for w in _wbar.winfo_children()])
    _wbtn = [w for w in _wbar.winfo_children()
             if w.cget('text') == 'Wizard'][0]
    _wbtn.invoke()
    _wroot.update()
    _wtops = [w for w in _wroot.winfo_children()
              if w.winfo_class() == 'Toplevel']
    check('Wizard button opens one panel',
          len(_wtops) == 1 and _wtops[0].title() == 'IPSW wizard')

    def _wtexts(widget):
        out = []
        for child in widget.winfo_children():
            if child.winfo_class() in ('Button', 'Label'):
                out.append(child.cget('text'))
            out += _wtexts(child)
        return out

    _wlabels = _wtexts(_wtops[0])
    check('Wizard panel offers the CI download and the handoff',
          'Download the CI-built image' in _wlabels
          and 'Hand off to the main window' in _wlabels)
    check('Wizard panel lists all six build steps',
          all(name in ' '.join(_wlabels) for name in
              ('Download the IPSW', 'Extract the three OS dmgs',
               'Build the HFS+ root', 'Apply SWEET root tweaks',
               'Patch the DSC', 'Pack the payload')))
    check('Wizard panel shows the budget line',
          any('budget:' in t for t in _wlabels))
    _wroot.destroy()
except Exception as e:
    print('SKIP - Wizard panel window test (no display):',
          type(e).__name__, e)

# 48. Offline overlay rollback: one click in the Snapshots panel
# rolls the overlay disk back to the newest snapshot (R9, W7) — the
# recovery path when QEMU is stopped or wedged and QMP cannot help.
_RB_OK = ('sweet-rollback: roll D:\\\\ios\\\\run\\\\out\\\\'
          'rootfs-overlay.qcow2 back to snapshot \'after\'\n'
          '  guest writes after \'after\' are discarded; the snapshot '
          'itself is kept\n'
          'sweet-rollback: D:\\\\ios\\\\run\\\\out\\\\rootfs-overlay.qcow2 '
          "is back at 'after'\n"
          '  next boot: qemu-sweet.py ... --overlay --loadvm after '
          '(restores RAM too) or a plain boot from the rolled-back disk\n')
m, fake, logs = model({'default': _RB_OK})
m.paused = True
check('overlay rollback runs sweet-rollback.py rollback --newest --force on the rundir',
      m.overlay_rollback() == 'overlay rolled back to after — next boot: '
      '--loadvm after (or --resume)'
      and fake.cmds[0][1].endswith('sweet-rollback.py')
      and fake.cmds[0][-5:] == ['--rundir', m.rundir, 'rollback',
                                '--newest', '--force'])
check('overlay rollback clears the paused flag', m.paused is False)
m, fake, logs = model()
m.confirm = lambda msg: False
check('overlay rollback cancelled on No runs nothing and says so',
      m.overlay_rollback() == 'overlay rollback cancelled'
      and fake.cmds == [])
m, fake, logs = model(
    {'default': 'sweet-rollback: QEMU is still running for D:\\\\ios\\\\run\\\\out '
                '— stop it first (sweet-runner.py shutdown, or kill the '
                'QEMU process); rolling back a live image corrupts it\n'},
    fail_on={'sweet-rollback.py'})
check('overlay rollback refused while QEMU runs, naming the fix',
      m.overlay_rollback() == 'overlay rollback refused — QEMU is still '
      'running; stop it first')
m, fake, logs = model(
    {'default': 'sweet-rollback: D:\\\\ios\\\\run\\\\out\\\\'
                'rootfs-overlay.qcow2 holds no snapshots\n'},
    fail_on={'sweet-rollback.py'})
check('overlay rollback with no snapshots says so',
      m.overlay_rollback() == 'no snapshots to roll back to')
m, fake, logs = model({'default': 'sweet-rollback: qemu-img snapshot -a failed\n'},
                      fail_on={'sweet-rollback.py'})
check('overlay rollback failure surfaces in the status line',
      m.overlay_rollback() == 'overlay rollback failed — see the log pane')

# 48b. The Snapshots panel opens even when the list fails (QEMU down),
# so the offline rollback button stays reachable exactly when it is
# needed. Needs a display; skipped headless.
try:
    import tkinter  # noqa: F401
    _rb_model = ui.RunnerModel(
        run=FakeRun({}, fail_on={'snapshot-list'}), log=lambda l: None)
    _rb_root = ui.build_window(_rb_model)
    _rb_root.update()
    _rb_bar = _rb_root.winfo_children()[0]
    _rb_btn = [w for w in _rb_bar.winfo_children()
               if w.cget('text') == 'Snapshots'][0]
    _rb_btn.invoke()
    _rb_root.update()
    _rb_tops = [w for w in _rb_root.winfo_children()
                if w.winfo_class() == 'Toplevel']

    def _rb_texts(widget):
        out = []
        for child in widget.winfo_children():
            if child.winfo_class() in ('Button', 'Label'):
                out.append(child.cget('text'))
            out += _rb_texts(child)
        return out

    check('Snapshots panel opens with QEMU down',
          len(_rb_tops) == 1 and _rb_tops[0].title() == 'Snapshots')
    check('Snapshots panel offers the offline rollback button',
          'Roll back overlay to newest snapshot' in _rb_texts(_rb_tops[0]))
    _rb_root.destroy()
except Exception as e:
    print('SKIP - Snapshots offline-rollback window test (no display):',
          type(e).__name__, e)

# 48c. Real end-to-end: the model drives the REAL sweet-rollback.py
# against a fake qemu-img on PATH. Needs sweet-rollback.py next to the
# runner (it lives with it in tools/).
try:
    _rb_dir = tempfile.mkdtemp()
    _rb_bin = os.path.join(_rb_dir, 'bin')
    os.makedirs(_rb_bin)
    _rb_rundir = os.path.join(_rb_dir, 'run')
    os.makedirs(_rb_rundir)
    open(os.path.join(_rb_rundir, 'rootfs-overlay.qcow2'), 'w').close()
    _rb_marker = os.path.join(_rb_dir, 'rollback-called.txt')
    # The fake qemu-img has to be executable by the OS running the
    # suite. A POSIX shebang script cannot run under Windows
    # CreateProcess (issue #2), so on Windows the fake is a .bat that
    # calls the same Python body through sys.executable: shutil.which
    # finds qemu-img.bat via PATHEXT and subprocess runs .bat files
    # through cmd.exe. A user-provided .bat wrapper is a legitimate
    # install anyway, so this also exercises the resolution path
    # sweet-rollback.py uses for real.
    _rb_body = ('import sys\n'
                'if sys.argv[1:3] == ["snapshot", "-l"]:\n'
                '    print("Snapshot list:")\n'
                '    print("ID TAG VM SIZE DATE TIME VM CLOCK")\n'
                '    print("1 after 123456 2026-12-02 09:00:00 00:00:00.000")\n'
                'elif sys.argv[1:3] == ["snapshot", "-a"]:\n'
                '    open(%r, "w").write(" ".join(sys.argv) + "\\n")\n'
                'else:\n'
                '    sys.exit(1)\n' % _rb_marker)
    if os.name == 'nt':
        _rb_fake_py = os.path.join(_rb_bin, 'qemu-img-fake.py')
        with open(_rb_fake_py, 'w') as f:
            f.write(_rb_body)
        _rb_fake_img = os.path.join(_rb_bin, 'qemu-img.bat')
        with open(_rb_fake_img, 'w') as f:
            f.write('@echo off\r\n"%s" "%s" %%*\r\n'
                    % (sys.executable, _rb_fake_py))
    else:
        _rb_fake_img = os.path.join(_rb_bin, 'qemu-img')
        with open(_rb_fake_img, 'w') as f:
            f.write('#!/usr/bin/env python3\n' + _rb_body)
        os.chmod(_rb_fake_img, 0o755)
    _rb_old_path = os.environ.get('PATH', '')
    os.environ['PATH'] = _rb_bin + os.pathsep + _rb_old_path
    try:
        _rb_real = ui.RunnerModel(rundir=_rb_rundir, outdir=_rb_rundir)
        _rb_status = _rb_real.overlay_rollback()
    finally:
        os.environ['PATH'] = _rb_old_path
    check('real sweet-rollback.py rolls back to the newest snapshot',
          _rb_status == 'overlay rolled back to after — next boot: '
          '--loadvm after (or --resume)')
    check('real rollback called qemu-img snapshot -a after on the overlay',
          os.path.isfile(_rb_marker)
          and 'snapshot -a after' in open(_rb_marker).read()
          and 'rootfs-overlay.qcow2' in open(_rb_marker).read())
except Exception as e:
    print('SKIP - real overlay-rollback end-to-end test:',
          type(e).__name__, e)

# 49. QEMU-log tail (LAUNCHER-UI.md build-order step 4, second half):
# the pane tails qemu.log / serial.txt from the run dir, with an
# errors-only filter for the panic / error lines.
_lt_dir = tempfile.mkdtemp()
_lt_run = os.path.join(_lt_dir, 'run')
_lt_out = os.path.join(_lt_dir, 'out')
os.makedirs(_lt_run)
os.makedirs(_lt_out)
with open(os.path.join(_lt_run, 'qemu.log'), 'w') as f:
    f.write(''.join(f'line {i:03d}\n' for i in range(1, 61)))
m, fake, logs = model(rundir=_lt_run, outdir=_lt_out)
check('qemu log tail shows the last 50 of 60 lines',
      m.tail_qemu_log() == 'QEMU log: 50 line(s) from qemu.log'
      and logs[-1] == 'line 060' and logs[-50] == 'line 011'
      and 'line 001' not in logs)
check('qemu log tail needs no tool call',
      fake.cmds == [])
m, fake, logs = model(rundir=_lt_run, outdir=_lt_out)
check('missing serial log is reported, not a crash',
      m.tail_qemu_log(source='serial')
      == 'no serial log yet — start the guest first'
      and any('no serial log in ' in line and _lt_run in line
              for line in logs))
with open(os.path.join(_lt_out, 'serial.txt'), 'w') as f:
    f.write('booting...\n'
            'panic(cpu 0 caller 0xffff): kernel panic\n'
            'SpringBoard started\n'
            'hfs: volume error: invalid node\n'
            'backboardd running\n'
            'qemu: Guest error: unhandled SMC call\n')
m, fake, logs = model(rundir=_lt_run, outdir=_lt_out)
check('serial log falls back to the outdir when the rundir lacks it',
      m.tail_qemu_log(source='serial')
      == 'serial log: 6 line(s) from serial.txt')
m, fake, logs = model(rundir=_lt_run, outdir=_lt_out)
check('errors-only keeps the panic / error / unhandled lines',
      m.tail_qemu_log(errors_only=True, source='serial')
      == 'serial log: 3 line(s) from serial.txt'
      and logs[-1].startswith('qemu: Guest error')
      and not any('SpringBoard started' in line for line in logs))
with open(os.path.join(_lt_run, 'qemu.log'), 'w') as f:
    f.write('all quiet here\n')
m, fake, logs = model(rundir=_lt_run, outdir=_lt_out)
check('errors-only with no error lines says so',
      m.tail_qemu_log(errors_only=True)
      == 'QEMU log: no error lines in the last 128 KiB')
open(os.path.join(_lt_run, 'qemu.log'), 'w').close()
m, fake, logs = model(rundir=_lt_run, outdir=_lt_out)
check('an empty qemu.log is reported as empty',
      m.tail_qemu_log() == 'QEMU log is empty')
with open(os.path.join(_lt_run, 'qemu.log'), 'w') as f:
    f.write(''.join('x' * 60 + '%04d\n' % i for i in range(3000)))
m, fake, logs = model(rundir=_lt_run, outdir=_lt_out)
check('a 195 KiB log still tails 50 lines without reading it all',
      m.tail_qemu_log() == 'QEMU log: 50 line(s) from qemu.log'
      and logs[-1] == 'x' * 60 + '2999')

# 49b. The QEMU log buttons in the window: tail into the pane, and
# Errors only narrows it. Needs a display; skipped headless.
try:
    import tkinter  # noqa: F401
    _lt_win_dir = tempfile.mkdtemp()
    with open(os.path.join(_lt_win_dir, 'qemu.log'), 'w') as f:
        f.write('guest booting\n'
                'panic(cpu 0 caller 0xffff): kernel panic\n'
                'SpringBoard started\n')
    _lt_model = ui.RunnerModel(run=FakeRun(), log=lambda l: None,
                               rundir=_lt_win_dir, outdir=_lt_win_dir)
    _lt_root = ui.build_window(_lt_model)
    _lt_root.update()
    _lt_bar = _lt_root.winfo_children()[0]
    _lt_texts = [w.cget('text') for w in _lt_bar.winfo_children()]
    check('window has QEMU log and Serial log buttons',
          'QEMU log' in _lt_texts and 'Serial log' in _lt_texts)
    _lt_pane = None
    _lt_stack = list(_lt_root.winfo_children())
    while _lt_stack and _lt_pane is None:
        _lt_w = _lt_stack.pop()
        if _lt_w.winfo_class() == 'Text':
            _lt_pane = _lt_w
        else:
            _lt_stack += list(_lt_w.winfo_children())
    check('window has a text log pane to tail into', _lt_pane is not None)

    def _lt_pane_text():
        return _lt_pane.get('1.0', 'end')

    _lt_qbtn = [w for w in _lt_bar.winfo_children()
                if w.cget('text') == 'QEMU log'][0]
    _lt_qbtn.invoke()
    _lt_root.update()
    check('QEMU log button tails the log into the pane',
          'guest booting' in _lt_pane_text()
          and 'kernel panic' in _lt_pane_text())
    _lt_err = [w for w in _lt_bar.winfo_children()
               if w.winfo_class() == 'Checkbutton'
               and w.cget('text') == 'Errors only'][0]
    _lt_err.invoke()
    _lt_qbtn.invoke()
    _lt_root.update()
    check('Errors only narrows the pane to the panic line',
          'kernel panic' in _lt_pane_text()
          and _lt_pane_text().count('SpringBoard started') == 1)
    _lt_root.destroy()
except Exception as e:
    print('SKIP - QEMU log tail window test (no display):',
          type(e).__name__, e)

# 50. Limits (PLAN-V2 R11): the model states what is not supported
# yet — the four R11 items from docs/LEGAL-NOTICE.md. No tool call.
m, fake, logs = model()
_limits = m.limits()
check('limits lists four unsupported items', len(_limits) == 4)
check('limits states no GPU acceleration on x86',
      any('No GPU acceleration on x86' in item for item in _limits))
check('limits states no pinch gesture',
      any('No pinch gesture' in item for item in _limits))
check('limits states the unmeasured scroll/resume baselines',
      any('Scroll fps and resume time' in item for item in _limits))
check('limits states the ARM tracks have no numbers yet',
      any('ARM64 Windows' in item for item in _limits))
check('limits text joins the items with the doc pointer',
      m.limits_text().startswith('What this build cannot do yet')
      and 'docs/PERFORMANCE-EXPECTATIONS.md' in m.limits_text())

# 50b. Limits panel in the window: opens with the four limits as
# read-only text. Needs a display; skipped headless.
try:
    import tkinter  # noqa: F401
    _lm_model = ui.RunnerModel(run=FakeRun(), log=lambda l: None)
    _lm_root = ui.build_window(_lm_model)
    _lm_root.update()
    _lm_bar = _lm_root.winfo_children()[0]
    check('window has a Limits button', 'Limits' in
          [w.cget('text') for w in _lm_bar.winfo_children()])
    _lm_btn = [w for w in _lm_bar.winfo_children()
               if w.cget('text') == 'Limits'][0]
    _lm_btn.invoke()
    _lm_root.update()
    _lm_tops = [w for w in _lm_root.winfo_children()
                if w.winfo_class() == 'Toplevel']

    def _lm_label_texts(widget):
        out = []
        for child in widget.winfo_children():
            if child.winfo_class() == 'Label':
                out.append(child.cget('text'))
            out += _lm_label_texts(child)
        return out

    check('Limits button opens one panel',
          len(_lm_tops) == 1
          and _lm_tops[0].title() == 'What is not supported yet')
    _lm_texts = _lm_label_texts(_lm_tops[0]) if _lm_tops else []
    check('Limits panel states no GPU acceleration on x86',
          any('No GPU acceleration on x86' in t for t in _lm_texts))
    check('Limits panel states no pinch gesture',
          any('No pinch gesture' in t for t in _lm_texts))
    check('Limits panel states the unmeasured baselines',
          any('Scroll fps and resume time' in t for t in _lm_texts))
    check('Limits panel points at the expectations doc',
          any('docs/PERFORMANCE-EXPECTATIONS.md' in t
              for t in _lm_texts))
    _lm_root.destroy()
except Exception as e:
    print('SKIP - Limits panel window test (no display):',
          type(e).__name__, e)

# 51. Boot report (LAUNCHER-UI.md build-order step 4, third part):
# the W7 boot-time report in the UI. The model runs
# sweet-boot-report.py over the run dir logs and reports the counts
# in the status line; a panic in the log is named there.
_br_dir = tempfile.mkdtemp()
_br_run = os.path.join(_br_dir, 'run')
_br_out = os.path.join(_br_dir, 'out')
os.makedirs(_br_run)
os.makedirs(_br_out)
with open(os.path.join(_br_run, 'serial.txt'), 'w') as f:
    f.write('Darwin Kernel Version 22.0.0\n'
            'launchd started\n'
            'SpringBoard started\n'
            'SWEET FB: swap 1125x2436\n'
            'SWEET INPUT: touch down\n'
            'exec Preferences\n')
with open(os.path.join(_br_run, 'qemu.log'), 'w') as f:
    f.write('qemu: machine initialized\n')
with open(os.path.join(_br_run, 'metrics.json'), 'w') as f:
    f.write('{"boot_to_home": 2280, "tap_latency_ms": 9700, '
            '"app_launch_s": 18.9}\n')
_br_report = ('Boot report: serial.txt, qemu.log\n'
              '  kernel start       t=--     no timestamp\n'
              'Counts: 1 touches, 1 fb swaps, 1 app execs, 0 panics\n'
              'Metrics: boot_to_home=2280, tap_latency_ms=9700, '
              'app_launch_s=18.9\n')
m, fake, logs = model({'default': _br_report},
                      rundir=_br_run, outdir=_br_out)
check('boot report status carries the counts',
      m.boot_report()
      == 'boot report: 1 touch(es), 1 frame(s), 1 app exec(s), 0 panic(s)')
check('boot report calls sweet-boot-report.py with both logs',
      'sweet-boot-report.py' in fake.cmds[0][1]
      and fake.cmds[0][-4].endswith('serial.txt')
      and fake.cmds[0][-3].endswith('qemu.log'))
check('boot report passes --metrics when metrics.json exists',
      fake.cmds[0][-1].endswith('metrics.json')
      and '--metrics' in fake.cmds[0])
check('boot report prints the timeline into the log pane',
      any('Boot report:' in line for line in logs)
      and any('Metrics: boot_to_home=2280' in line for line in logs))
os.remove(os.path.join(_br_run, 'metrics.json'))
m, fake, logs = model({'default': _br_report},
                      rundir=_br_run, outdir=_br_out)
m.boot_report()
check('boot report skips --metrics when metrics.json is missing',
      '--metrics' not in fake.cmds[0])
m, fake, logs = model(rundir=_br_out, outdir=_br_out)
check('boot report with no logs yet reports that, no tool call',
      m.boot_report() == 'no boot logs yet — start the guest first'
      and fake.cmds == []
      and any('no boot logs in ' in line and _br_out in line
              for line in logs))
m, fake, logs = model({'default': 'sweet-boot-report: cannot read x\n'},
                      fail_on={'sweet-boot-report.py'},
                      rundir=_br_run, outdir=_br_out)
check('failed boot report says so in the status line',
      m.boot_report() == 'boot report failed — see the log pane')
_br_panic = ('Boot report: serial.txt\n'
             'Counts: 0 touches, 0 fb swaps, 0 app execs, 2 panics\n')
m, fake, logs = model({'default': _br_panic},
                      rundir=_br_run, outdir=_br_out)
check('boot report names a panic in the status line',
      m.boot_report()
      == 'boot report: 0 touch(es), 0 frame(s), 0 app exec(s), '
         '2 panic(s) — panic in the log, see the pane')
m, fake, logs = model({'default': 'Boot report: serial.txt\n'},
                      rundir=_br_run, outdir=_br_out)
check('boot report without a Counts line still reports done',
      m.boot_report() == 'boot report done — see the log pane')

# 51b. The Boot report button in the window runs the real
# sweet-boot-report.py over the run dir logs into the pane.
# Needs a display; skipped headless.
try:
    import tkinter  # noqa: F401
    _br_win_dir = tempfile.mkdtemp()
    with open(os.path.join(_br_win_dir, 'serial.txt'), 'w') as f:
        f.write('[    0.000000] Darwin Kernel Version 22.0.0\n'
                '[    1.200000] launchd started\n'
                '[   12.500000] SpringBoard started\n'
                '[   13.000000] SWEET FB: swap 1125x2436\n'
                '[   14.000000] SWEET INPUT: touch down\n'
                '[   20.000000] exec Preferences\n')
    with open(os.path.join(_br_win_dir, 'metrics.json'), 'w') as f:
        f.write('{"boot_to_home": 2280}\n')
    _br_model = ui.RunnerModel(log=lambda l: None,
                               rundir=_br_win_dir, outdir=_br_win_dir)
    _br_root = ui.build_window(_br_model)
    _br_root.update()
    _br_bar = _br_root.winfo_children()[0]
    _br_texts = [w.cget('text') for w in _br_bar.winfo_children()]
    check('window has a Boot report button',
          'Boot report' in _br_texts)
    _br_pane = None
    _br_stack = list(_br_root.winfo_children())
    while _br_stack and _br_pane is None:
        _br_w = _br_stack.pop()
        if _br_w.winfo_class() == 'Text':
            _br_pane = _br_w
        else:
            _br_stack += list(_br_w.winfo_children())

    def _br_pane_text():
        return _br_pane.get('1.0', 'end')

    _br_btn = [w for w in _br_bar.winfo_children()
               if w.cget('text') == 'Boot report'][0]
    _br_btn.invoke()
    _br_root.update()
    check('Boot report button runs the real tool into the pane',
          'Boot report:' in _br_pane_text()
          and 'SpringBoard' in _br_pane_text()
          and 'Counts: 1 touches, 1 fb swaps, 1 app execs, 0 panics'
          in _br_pane_text()
          and 'Metrics: boot_to_home=2280' in _br_pane_text())
    _br_root.destroy()
except Exception as e:
    print('SKIP - Boot report window test (no display):',
          type(e).__name__, e)

failed = [c for c in CHECKS if not c[1]]
print(f'\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed')
sys.exit(1 if failed else 0)
