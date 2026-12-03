#!/usr/bin/env python3
"""Tests for tools/sweet-settings.py (W6 runner settings).

The settings file is the one place the launcher, the runner prototype and
CI agree on RAM, CPUs, panel, scale and the QEMU flags — and the launcher
reads it as defaults, so a bad value here used to ship silently until a
boot failed on it. The tool validates before writing and writes atomically,
so this suite pins exactly that contract. No guest, no QEMU, no socket:
the checks run against fake settings files in a temp dir only, so the
suite runs on Windows too.

Checks:
  1. `validate` accepts the defaults and an empty file;
  2. `validate` flags an unknown key and a non-object file;
  3. `validate` enforces every range (ram_gib 4-16, smp 1-8, the three
     panels, scale 0.25-2.0, tb_size 256-16384, input, display, cpu);
  4. `validate` rejects the wrong types, including bools where a number
     belongs and a string where a bool belongs;
  5. `coerce` turns the CLI words into the right types and refuses
     garbage instead of writing it;
  6. `qemu_args` prints exactly the flags qemu-sweet.py takes, in
     order, with --gpu only when set and never ram_gib or scale;
  7. `load` returns defaults for a missing file and merges a partial
     file over them, and refuses an invalid file;
  8. `save` writes sorted JSON with a trailing newline, leaves no
     .tmp behind, and refuses invalid settings without touching the
     file that is already there;
  9. the CLI end to end: show / get / set / reset / validate /
     qemu-args, including a refused set leaving the file unchanged.

Run: python tools/test_sweet_settings.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-settings.py')

spec = importlib.util.spec_from_file_location('sweet_settings', TOOL)
settings_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(settings_mod)

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def expect_exit(name, fn, detail=''):
    """fn must raise SystemExit (the tool's way of refusing)."""
    try:
        fn()
    except SystemExit:
        check(name, True, detail)
    except Exception as e:  # noqa: BLE001 - a wrong exception is a failure
        check(name, False, f'raised {type(e).__name__}: {e}')
    else:
        check(name, False, 'exited 0, expected a refusal')


def cli(*args, path=None):
    cmd = [sys.executable, TOOL]
    if path is not None:
        cmd += ['--file', path]
    cmd += list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)


def main():
    validate = settings_mod.validate
    coerce = settings_mod.coerce
    qemu_args = settings_mod.qemu_args
    load = settings_mod.load
    save = settings_mod.save
    defaults = settings_mod.DEFAULTS

    # 1: the defaults and an empty file are valid
    check('validate accepts the defaults', validate(dict(defaults)) == [])
    check('validate accepts an empty file (all defaults apply)',
          validate({}) == [])

    # 2: unknown keys and non-objects are flagged
    problems = validate({'nope': 1})
    check('validate flags an unknown key',
          len(problems) == 1 and 'unknown key: nope' in problems[0], str(problems))
    problems = validate(['ram_gib', 4])
    check('validate flags a non-object file',
          problems == ['settings file must contain a JSON object'], str(problems))

    # 3: every range is enforced, and its edges pass
    bad_ranges = {'ram_gib': 3, 'smp': 9, 'panel': '800x600', 'scale': 2.5,
                  'tb_size': 128, 'input': 'mouse', 'display': 'vnc',
                  'cpu': ''}
    for key, value in bad_ranges.items():
        merged = dict(defaults)
        merged[key] = value
        problems = validate(merged)
        check(f'validate rejects {key}={value!r}',
              len(problems) == 1 and key in problems[0], str(problems))
    merged = dict(defaults)
    merged['ram_gib'] = 17
    check('validate rejects ram_gib=17 too',
          len(validate(merged)) == 1, str(validate(merged)))
    edges = dict(defaults, ram_gib=16, smp=8, panel='750x1334', scale=0.25,
                 tb_size=16384, input='tablet', display='none', cpu='max')
    check('validate accepts every range edge at once', validate(edges) == [],
          str(validate(edges)))

    # 4: the wrong types are rejected, including bools as numbers
    bad_types = {'ram_gib': '8', 'smp': 2.5, 'gpu': 'yes', 'scale': '1.5',
                 'panel': 750, 'cpu': 123}
    for key, value in bad_types.items():
        merged = dict(defaults)
        merged[key] = value
        problems = validate(merged)
        check(f'validate rejects {key}={value!r} (wrong type)',
              len(problems) == 1 and key in problems[0], str(problems))
    merged = dict(defaults, ram_gib=True)
    check('validate rejects ram_gib=True (a bool is not a size)',
          len(validate(merged)) == 1, str(validate(merged)))
    merged = dict(defaults, scale=True)
    check('validate rejects scale=True',
          len(validate(merged)) == 1, str(validate(merged)))
    merged = dict(defaults, gpu=True)
    check('validate accepts gpu=True (the one bool key)',
          validate(merged) == [])

    # 5: coerce turns CLI words into the right types, refuses garbage
    words = [(( 'gpu', 'true'), True), (('gpu', 'yes'), True),
             (('gpu', '1'), True), (('gpu', 'on'), True),
             (('gpu', 'false'), False), (('gpu', 'no'), False),
             (('gpu', '0'), False), (('gpu', 'off'), False)]
    check('coerce reads every bool word',
          all(coerce(k, v) is want for (k, v), want in words),
          str([(coerce(k, v), want) for (k, v), want in words]))
    expect_exit('coerce refuses gpu=maybe', lambda: coerce('gpu', 'maybe'))
    check('coerce turns smp "8" into 8', coerce('smp', '8') == 8)
    expect_exit('coerce refuses smp=x', lambda: coerce('smp', 'x'))
    check('coerce turns scale "1.5" into 1.5', coerce('scale', '1.5') == 1.5)
    expect_exit('coerce refuses scale=x', lambda: coerce('scale', 'x'))
    check('coerce passes a panel name through unchanged',
          coerce('panel', '750x1334') == '750x1334')

    # 6: qemu_args is exactly the launcher's flags, in order
    expected = ['--smp', '1', '--tb-size', '4096', '--panel', '1125x2436',
                '--input', 'both', '--display', 'sdl', '--cpu', 'cortex-a76']
    check('qemu_args prints the defaults in order, no --gpu',
          qemu_args(dict(defaults)) == expected, str(qemu_args(dict(defaults))))
    tweaked = dict(defaults, smp=4, panel='750x1334', gpu=True)
    check('qemu_args reflects smp/panel and appends --gpu last',
          qemu_args(tweaked) == ['--smp', '4', '--tb-size', '4096',
                                 '--panel', '750x1334', '--input', 'both',
                                 '--display', 'sdl', '--cpu', 'cortex-a76',
                                 '--gpu'],
          str(qemu_args(tweaked)))
    check('qemu_args never carries ram_gib or scale',
          all(flag not in ('--ram', '--scale') and 'ram' not in flag
              and 'scale' not in flag
              for flag in qemu_args(dict(defaults, ram_gib=8, scale=0.5))))

    # 7-8: load/save against fake files in a temp dir
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'sweet-settings.json')

        # 7: a missing file is just the defaults
        check('load of a missing file returns the defaults',
              load(path) == defaults)

        # 7': a partial file merges over the defaults
        with open(path, 'w') as f:
            json.dump({'smp': 2, 'panel': '750x1334'}, f)
        got = load(path)
        check('load merges a partial file over the defaults',
              got['smp'] == 2 and got['panel'] == '750x1334'
              and got['ram_gib'] == 4 and got['display'] == 'sdl', str(got))

        # 7'': an invalid file is refused, and bad JSON fails loudly
        with open(path, 'w') as f:
            json.dump({'smp': 99}, f)
        expect_exit('load refuses a file with an out-of-range value',
                    lambda: load(path))
        with open(path, 'w') as f:
            f.write('{not json')
        try:
            load(path)
        except json.JSONDecodeError:
            check('load of bad JSON raises JSONDecodeError, not a traceback '
                  'from somewhere else', True)
        except Exception as e:  # noqa: BLE001
            check('load of bad JSON raises JSONDecodeError, not a traceback '
                  'from somewhere else', False, type(e).__name__)
        else:
            check('load of bad JSON raises JSONDecodeError, not a traceback '
                  'from somewhere else', False, 'no error raised')

        # 8: save writes sorted JSON with a trailing newline, no .tmp left
        save(path, dict(defaults, smp=4))
        with open(path) as f:
            raw = f.read()
        check('save writes sorted JSON with a trailing newline',
              raw == json.dumps(dict(defaults, smp=4), indent=2,
                                sort_keys=True) + '\n'
              and raw.index('"panel"') < raw.index('"smp"'), repr(raw[:80]))
        check('save leaves no .tmp file behind',
              not os.path.exists(path + '.tmp'))

        # 8': a refused save leaves the file that is already there alone
        before = raw
        expect_exit('save refuses invalid settings',
                    lambda: save(path, dict(defaults, smp=99)))
        with open(path) as f:
            after = f.read()
        check('a refused save leaves the old file byte-identical',
              after == before)

        # 9: the CLI end to end
        os.remove(path)
        r = cli('show', path=path)
        check('CLI show on a missing file prints the defaults as JSON',
              r.returncode == 0
              and json.loads(r.stdout) == defaults, r.stdout[:80])
        r = cli('get', 'ram_gib', path=path)
        check('CLI get ram_gib prints 4',
              r.returncode == 0 and r.stdout.strip() == '4', r.stdout.strip())
        r = cli('get', 'nope', path=path)
        check('CLI get of an unknown key fails',
              r.returncode != 0 and 'unknown key' in r.stderr, r.stderr.strip())
        r = cli('set', 'smp', '4', path=path)
        with open(path) as f:
            saved = json.load(f)
        check('CLI set smp 4 writes the file and reports it',
              r.returncode == 0 and r.stdout.strip() == 'smp = 4'
              and saved['smp'] == 4, r.stdout.strip())
        r = cli('set', 'smp', '99', path=path)
        with open(path) as f:
            saved = json.load(f)
        check('CLI set smp 99 fails and leaves the file unchanged',
              r.returncode != 0 and saved['smp'] == 4, r.stderr.strip())
        r = cli('set', 'nope', '1', path=path)
        check('CLI set of an unknown key fails',
              r.returncode != 0 and 'unknown key' in r.stderr, r.stderr.strip())
        r = cli('reset', 'smp', path=path)
        with open(path) as f:
            saved = json.load(f)
        check('CLI reset smp restores the default',
              r.returncode == 0 and saved['smp'] == 1
              and 'smp reset to 1' in r.stdout, r.stdout.strip())
        r = cli('set', 'panel', '750x1334', path=path)
        r = cli('reset', path=path)
        with open(path) as f:
            saved = json.load(f)
        check('CLI reset with no key restores every default',
              r.returncode == 0 and saved == defaults, r.stdout.strip())
        r = cli('validate', path=path)
        check('CLI validate on a good file prints valid',
              r.returncode == 0 and 'valid' in r.stdout, r.stdout.strip())
        os.remove(path)
        r = cli('validate', path=path)
        check('CLI validate on a missing file says defaults apply',
              r.returncode == 0 and 'no settings file yet' in r.stdout,
              r.stdout.strip())
        with open(path, 'w') as f:
            f.write('{broken')
        r = cli('validate', path=path)
        check('CLI validate on bad JSON fails naming the file',
              r.returncode != 0 and 'bad JSON' in r.stderr, r.stderr.strip())
        with open(path, 'w') as f:
            json.dump({'display': 'vnc'}, f)
        r = cli('validate', path=path)
        check('CLI validate on an out-of-range value fails naming it',
              r.returncode != 0 and 'display' in r.stderr, r.stderr.strip())
        os.remove(path)
        r = cli('qemu-args', path=path)
        check('CLI qemu-args prints one flag per line',
              r.returncode == 0 and r.stdout.splitlines() == expected,
              r.stdout.strip().replace('\n', ' '))
        r = cli('set', 'gpu', 'true', path=path)
        r = cli('qemu-args', path=path)
        check('CLI qemu-args includes --gpu once gpu is set',
              r.returncode == 0 and r.stdout.splitlines()[-1] == '--gpu',
              r.stdout.strip().replace('\n', ' '))
        r = cli('--help')
        check('CLI --help exits 0', r.returncode == 0, r.stderr.strip()[:60])

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
