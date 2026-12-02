#!/usr/bin/env python3
"""Runner settings for SWEET: RAM, CPUs, panel, scale and QEMU options.

  sweet-settings.py [--file FILE] show
  sweet-settings.py [--file FILE] get KEY
  sweet-settings.py [--file FILE] set KEY VALUE
  sweet-settings.py [--file FILE] reset [KEY]
  sweet-settings.py [--file FILE] validate
  sweet-settings.py [--file FILE] qemu-args

The settings file is JSON (default `sweet-settings.json` next to this
script). It is the W6 "Settings" piece of the runner: the same knobs the
Windows product will expose (M3 "Settings: RAM, CPUs, panel, scale"),
stored in one place so the launcher, the CLI tools and CI all agree.

Keys and defaults (matching `qemu-sweet.py`):

  ram_gib   4       minimum guest RAM in GiB (qemu-sweet.py derives the real
                    size from the payload and never goes below 4; this is
                    the request, not the final size)
  smp       1       vCPUs (guest kernel must also be told cpus=N)
  panel     1125x2436  panel geometry; must match the ADT and sweetpanel
                    boot-arg. One of 1125x2436, 750x1334, 563x1218
  scale     1.0     viewer zoom factor (0.25-2.0); the SDL/GTK window
                    rescales the panel itself, no per-frame copy
  tb_size   4096    TCG translation-block cache size in MiB
  gpu       false   pass --gpu (virtio-gpu) to qemu-sweet.py
  input     both    tablet / keyboard / both
  display   sdl     sdl / gtk / egl-headless / none
  cpu       cortex-a76  QEMU CPU model

`set` validates before writing and writes atomically (temp file +
rename), so a bad value can never corrupt the file. `validate` exits 1
on a missing file, bad JSON, an unknown key or an out-of-range value.
`qemu-args` prints the flags `qemu-sweet.py` accepts, one per line, so a
launcher can do: `qemu-sweet.py payload outdir $(sweet-settings.py
qemu-args)`. The preferred path is `qemu-sweet.py --settings FILE`: the
launcher reads the file itself (same schema, same validation) and any flag
given on the command line wins over the file. `qemu-args` stays for shell
composition. ram_gib and scale are not QEMU flags: RAM is derived from
the payload, scale is a viewer concern.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FILE = os.path.join(HERE, 'sweet-settings.json')

PANELS = ('1125x2436', '750x1334', '563x1218')
INPUTS = ('both', 'tablet', 'keyboard')
DISPLAYS = ('sdl', 'gtk', 'egl-headless', 'none')

DEFAULTS = {
    'ram_gib': 4,
    'smp': 1,
    'panel': '1125x2436',
    'scale': 1.0,
    'tb_size': 4096,
    'gpu': False,
    'input': 'both',
    'display': 'sdl',
    'cpu': 'cortex-a76',
}


def validate(settings):
    """Return a list of problems (empty when the settings are valid)."""
    problems = []
    if not isinstance(settings, dict):
        return ['settings file must contain a JSON object']
    for key in settings:
        if key not in DEFAULTS:
            problems.append(f'unknown key: {key}')
    for key, value in settings.items():
        if key not in DEFAULTS:
            continue
        want = type(DEFAULTS[key])
        if key == 'scale':
            want = (int, float)
        if not isinstance(value, want) or isinstance(value, bool) and key != 'gpu':
            problems.append(f'{key}: expected {want.__name__ if isinstance(want, type) else "number"}, got {value!r}')
            continue
        if key == 'ram_gib' and not 4 <= value <= 16:
            problems.append('ram_gib: must be 4-16 GiB')
        elif key == 'smp' and not 1 <= value <= 8:
            problems.append('smp: must be 1-8 vCPUs')
        elif key == 'panel' and value not in PANELS:
            problems.append(f'panel: must be one of {", ".join(PANELS)}')
        elif key == 'scale' and not 0.25 <= value <= 2.0:
            problems.append('scale: must be 0.25-2.0')
        elif key == 'tb_size' and not 256 <= value <= 16384:
            problems.append('tb_size: must be 256-16384 MiB')
        elif key == 'input' and value not in INPUTS:
            problems.append(f'input: must be one of {", ".join(INPUTS)}')
        elif key == 'display' and value not in DISPLAYS:
            problems.append(f'display: must be one of {", ".join(DISPLAYS)}')
        elif key == 'cpu' and (not isinstance(value, str) or not value):
            problems.append('cpu: must be a non-empty string')
    return problems


def load(path):
    if not os.path.exists(path):
        return dict(DEFAULTS)
    with open(path) as f:
        settings = json.load(f)
    problems = validate(settings)
    if problems:
        sys.exit('invalid settings file %s:\n  %s' % (path, '\n  '.join(problems)))
    merged = dict(DEFAULTS)
    merged.update(settings)
    return merged


def save(path, settings):
    problems = validate(settings)
    if problems:
        sys.exit('refusing to write invalid settings:\n  %s' % '\n  '.join(problems))
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(settings, f, indent=2, sort_keys=True)
        f.write('\n')
    os.replace(tmp, path)


def coerce(key, raw):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if raw.lower() in ('1', 'true', 'yes', 'on'):
            return True
        if raw.lower() in ('0', 'false', 'no', 'off'):
            return False
        sys.exit(f'{key}: expected true/false, got {raw!r}')
    if isinstance(default, int):
        try:
            return int(raw)
        except ValueError:
            sys.exit(f'{key}: expected an integer, got {raw!r}')
    if isinstance(default, float):
        try:
            return float(raw)
        except ValueError:
            sys.exit(f'{key}: expected a number, got {raw!r}')
    return raw


def qemu_args(settings):
    """Flags qemu-sweet.py accepts, one per line (ram_gib/scale excluded)."""
    args = ['--smp', str(settings['smp']),
            '--tb-size', str(settings['tb_size']),
            '--panel', settings['panel'],
            '--input', settings['input'],
            '--display', settings['display'],
            '--cpu', settings['cpu']]
    if settings['gpu']:
        args.append('--gpu')
    return args


def main():
    ap = argparse.ArgumentParser(description='SWEET runner settings (W6)')
    ap.add_argument('--file', default=DEFAULT_FILE, help='settings file (default: %(default)s)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('show', help='print all settings as JSON')
    g = sub.add_parser('get', help='print one setting')
    g.add_argument('key')
    s = sub.add_parser('set', help='set one setting (validated, atomic)')
    s.add_argument('key')
    s.add_argument('value')
    r = sub.add_parser('reset', help='restore defaults (one key, or all)')
    r.add_argument('key', nargs='?')
    sub.add_parser('validate', help='exit 1 when the file is invalid')
    sub.add_parser('qemu-args', help='print qemu-sweet.py flags, one per line')
    a = ap.parse_args()

    if a.cmd == 'validate':
        if not os.path.exists(a.file):
            print(f'{a.file}: no settings file yet (defaults apply)')
            return
        try:
            with open(a.file) as f:
                settings = json.load(f)
        except json.JSONDecodeError as e:
            sys.exit(f'{a.file}: bad JSON: {e}')
        problems = validate(settings)
        if problems:
            sys.exit(f'{a.file}: invalid:\n  ' + '\n  '.join(problems))
        print(f'{a.file}: valid')
        return

    settings = load(a.file)
    if a.cmd == 'show':
        print(json.dumps(settings, indent=2, sort_keys=True))
    elif a.cmd == 'get':
        if a.key not in DEFAULTS:
            sys.exit(f'unknown key: {a.key} (known: {", ".join(sorted(DEFAULTS))})')
        print(settings[a.key])
    elif a.cmd == 'set':
        if a.key not in DEFAULTS:
            sys.exit(f'unknown key: {a.key} (known: {", ".join(sorted(DEFAULTS))})')
        settings[a.key] = coerce(a.key, a.value)
        save(a.file, settings)
        print(f'{a.key} = {settings[a.key]}')
    elif a.cmd == 'reset':
        if a.key is None:
            save(a.file, dict(DEFAULTS))
            print('all settings reset to defaults')
        else:
            if a.key not in DEFAULTS:
                sys.exit(f'unknown key: {a.key}')
            settings[a.key] = DEFAULTS[a.key]
            save(a.file, settings)
            print(f'{a.key} reset to {DEFAULTS[a.key]}')
    elif a.cmd == 'qemu-args':
        print('\n'.join(qemu_args(settings)))


if __name__ == '__main__':
    main()
