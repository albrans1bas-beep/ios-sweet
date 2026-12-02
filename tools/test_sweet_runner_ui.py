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

failed = [c for c in CHECKS if not c[1]]
print(f'\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed')
sys.exit(1 if failed else 0)
