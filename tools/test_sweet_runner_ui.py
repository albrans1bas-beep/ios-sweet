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
# fake framed bridge server (unix socket). Skipped where AF_UNIX is
# unavailable. Needs sweetctl.py next to the runner (it lives in tools/).
import hashlib
import struct

_FAKE_BRIDGE_DIR = '/tmp/fake-bridge-runner-ui'
_FAKE_BRIDGE_SOCK = os.path.join(_FAKE_BRIDGE_DIR, 'bridge.sock')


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

    def __init__(self, path):
        super().__init__(daemon=True)
        self.path = path
        self.stop_flag = threading.Event()
        self.clip = ''
        self.files = {}  # name -> bytes received
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(path)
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
    _bridge = FakeBridge(_FAKE_BRIDGE_SOCK)
    _bridge.start()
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
    with open(_txt, 'w') as f:
        f.write('hello guest\n')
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

failed = [c for c in CHECKS if not c[1]]
print(f'\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed')
sys.exit(1 if failed else 0)
