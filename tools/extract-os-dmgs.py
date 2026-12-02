#!/usr/bin/env python3
"""Extract OS.dmg/SystemOS.dmg/AppOS.dmg from a restore IPSW (same logic as CI)."""
import os, plistlib, sys, zipfile


def fail(msg, code=2):
    print("extract-os-dmgs: %s" % msg, file=sys.stderr)
    raise SystemExit(code)


def main(argv):
    if len(argv) != 3:
        print("usage: extract-os-dmgs.py <ipsw> <outdir>", file=sys.stderr)
        return 2
    ipsw = argv[1]
    outdir = argv[2]
    os.makedirs(outdir, exist_ok=True)
    try:
        z = zipfile.ZipFile(ipsw)
    except FileNotFoundError:
        fail("no such IPSW: %s" % ipsw)
    except zipfile.BadZipFile:
        fail("not a zip file: %s" % ipsw)
    try:
        bm = plistlib.loads(z.read('BuildManifest.plist'))
    except KeyError:
        fail("no BuildManifest.plist in %s" % ipsw)
    except Exception as e:
        fail("bad BuildManifest.plist in %s: %s" % (ipsw, e))
    try:
        m = bm['BuildIdentities'][0]['Manifest']
    except (KeyError, IndexError, TypeError):
        fail("BuildManifest.plist has no BuildIdentities[0].Manifest in %s" % ipsw)
    dmg = {k: v['Info']['Path'] for k, v in m.items()
           if v.get('Info', {}).get('Path', '').endswith('.dmg')}
    print('dmg keys:', {k: os.path.basename(v) for k, v in dmg.items()})
    want = {}
    for k, p in dmg.items():
        lk = k.lower()
        if lk == 'os' or 'operating' in lk:
            want['OS'] = p
        elif 'system' in lk:
            want['SystemOS'] = p
        elif 'app' in lk:
            want['AppOS'] = p
    missing = {'OS', 'SystemOS', 'AppOS'} - set(want)
    if missing:
        print("extract-os-dmgs: missing %s in %s" % (
            ", ".join(sorted(missing)), ipsw), file=sys.stderr)
        return 1
    for k, path in want.items():
        print('extracting', k, '->', path, flush=True)
        try:
            z.extract(path, os.path.join(outdir, '_x'))
        except KeyError:
            fail("no member %s in %s" % (path, ipsw))
        dst = os.path.join(outdir, f'{k}.dmg')
        os.replace(os.path.join(outdir, '_x', path), dst)
        print(k, 'ok', os.path.getsize(dst), flush=True)
    try:
        os.rmdir(os.path.join(outdir, '_x'))
    except OSError:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
