#!/usr/bin/env python3
"""Tests for tools/sweet-root-tweaks.py (W6, PLAN-V2 section 6).

sweet-root-tweaks.py turns the plain mkiosroot.sh output into the
images that reach the home screen: launchd.plist edits, container
dirs, the activation data ark, the audio / MediaToolbox crash fixes,
the motion-usage descriptions, the saved-state purge, Reduce Motion /
Reduce Transparency, the opt-in LaunchServices pre-seed, the opt-in sweetbridge install and
the opt-in resolv.conf write. Until now it had no suite at all - it
only ever ran on the author's host and in CI against a real mounted
image, so a regression in a plist key or a container path would only
show up as a guest that never reaches the home screen. These checks
pin the rules that matter:

  * launchd.plist: _PanicOnCrash renamed (never deleted), the three
    noisy jobs removed, every other job kept, re-run a no-op;
  * containers: the four dirs created 0755, an existing dir left
    alone;
  * activation: the data ark seeded with Activated / 20H392 only when
    a mobileactivationd container exists, warned and skipped
    otherwise;
  * audio: VirtualAudio.plugin moved to HAL.disabled, the
    MediaToolbox recorder server switched off, a missing plug-in or
    a missing config file fine;
  * motion usage: the description added to both Info.plists, an
    existing value never overwritten, a missing bundle warned and
    skipped;
  * reduce-motion: both accessibility prefs merged (existing keys
    kept), idempotent;
  * ls-preseed: one Data container per kept app with the metadata
    plist, the Info.plist bundle id winning over the fallback, a
    missing Info.plist falling back, a missing app warned and
    skipped, a guest-created container left alone;
  * find_daemons_parent: the LaunchDaemons parent found through
    nesting and through lists, None when there is none;
  * install-bridge: binary + plist + compiled-cache entry, RunAtLoad
    with no KeepAlive, re-run updating in place, and the three loud
    failures (missing binary, missing cache, no LaunchDaemons
    parent) before anything is written;
  * resolv-conf: the one-line user-NAT resolver written root-owned
    0644, an idempotent re-run, and the two loud failures (missing
    /etc, unwritable resolv.conf);
  * saved state: the SpringBoard saved-state dirs removed, missing
    dirs fine;
  * the CLI: usage exit with no root or a root without
    System/Library/xpc, a full run writing the migration /
    SpringBoard / Setup prefs, and the opt-in steps off by default.
  * the workflow: rootfs.yml's virtio branch passes --install-vnet-up,
    and those exact args stage DNS plus the vnet job (issue #95).
  * vnet-up: the ioctl helper installed root-owned 0755, a RunAtLoad
    plist and its compiled-cache entry, an idempotent re-run, and the
    two loud failures (missing helper, no LaunchDaemons parent).

Run: python tools/test_sweet_root_tweaks.py
Exit status is 0 when every check passes. No guest, no QEMU, no
socket - fake roots only. The tool chowns its files to root/mobile,
so the suite patches os.chown (recording the requested owners) and
runs the CLI in-process; that is also what keeps the suite runnable
as a non-root CI user and on Windows, where os.chown does not exist.
The same treatment covers modes: NTFS cannot store POSIX mode bits,
so on Windows os.chmod only toggles the read-only flag and st_mode
always reads back 0o666 for a file / 0o777 for a directory, whatever
was asked. The suite therefore also patches os.chmod (recording the
requested modes, then calling through) and the mode checks assert
the recorded request on Windows and the on-disk mode everywhere else.
A check that only ever looked at the disk would fail on Windows
even though the tool asked for exactly the right mode - that was
the whole root_tweaks baseline (issue #9).
"""
import contextlib
import importlib.util
import io
import ntpath
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-root-tweaks.py')
ROOT = os.path.dirname(HERE)
WORKFLOW = os.path.join(ROOT, '.github', 'workflows', 'rootfs.yml')

results = []
CHOWN_CALLS = []
CHMOD_CALLS = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_tool():
    spec = importlib.util.spec_from_file_location('sweet_root_tweaks', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_plist(path, data, fmt=plistlib.FMT_BINARY):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        plistlib.dump(data, f, fmt=fmt)


def read_plist(path):
    with open(path, 'rb') as f:
        return plistlib.load(f)


def mode(path):
    return os.stat(path).st_mode & 0o777


def canon(path):
    """One spelling for a path, however it was built.

    The tool builds some paths through glob (find_container) and the
    checks build the same file with os.path.join, and on Windows the
    two spellings differ in separator placement ('containers\\Data/System'
    from the glob pattern's join vs 'containers/Data/System' from a
    single join component) while naming the same file - run
    47210763348 failed the activation check on exactly that. Folding
    backslashes to slashes before normpath makes the comparison name
    the file, not the builder; on POSIX it is a no-op for the paths
    this suite ever sees.
    """
    return os.path.normpath(path.replace('\\', '/'))


def chowned(path, uid, gid):
    """The tool asked os.chown for path with uid/gid (canonically)."""
    return (canon(path), uid, gid) in CHOWN_CALLS


def record_chown(path, uid, gid):
    CHOWN_CALLS.append((canon(path), uid, gid))


def note_chmod(path, want):
    CHMOD_CALLS.append((canon(path), want))


def mode_ok(path, want):
    """The mode the tool set on path is want.

    On POSIX that is read back from the disk. On Windows NTFS cannot
    store POSIX mode bits (st_mode always reports 0o666 / 0o777), so
    the recorded chmod request is the assertion instead - the tool
    asked for want, and the disk cannot show otherwise.
    """
    if sys.platform == 'win32':
        return (canon(path), want) in CHMOD_CALLS
    return mode(path) == want


def fresh_root(mod):
    """A fake mounted root with everything the full run needs."""
    root = tempfile.mkdtemp()
    write_plist(os.path.join(root, 'System/Library/xpc/launchd.plist'), {
        'LaunchDaemons': {
            'com.apple.CommCenter': {'Label': 'com.apple.CommCenter',
                                     '_PanicOnCrash': True},
            'com.apple.fairplayd.H2': {'Label': 'com.apple.fairplayd.H2'},
            'com.apple.bluetoothd': {'Label': 'com.apple.bluetoothd'},
            'com.apple.SpringBoard': {'Label': 'com.apple.SpringBoard',
                                      '_PanicOnCrash': True},
            'com.apple.mgprobe': {'Label': 'com.apple.mgprobe',
                                  'ProgramArguments': ['/usr/local/bin/mgprobe']},
        },
        'Daemons': {
            '/System/Library/LaunchDaemons/com.apple.mgprobe': {
                'Label': 'com.apple.mgprobe',
                'ProgramArguments': ['/usr/local/bin/mgprobe']},
        },
    })
    # The tool preserves the cache's existing mode; pin it explicitly so
    # the check does not depend on the ambient umask.
    os.chmod(os.path.join(root, 'System/Library/xpc/launchd.plist'), 0o644)
    os.makedirs(os.path.join(root, 'private/var/containers/Bundle'), exist_ok=True)
    act = os.path.join(root, 'private/var/containers/Data/System',
                       'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee')
    write_plist(os.path.join(
        act, '.com.apple.mobile_container_manager.metadata.plist'),
        {'MCMMetadataIdentifier': 'com.apple.mobileactivationd'})
    plug = os.path.join(root, 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin')
    os.makedirs(plug, exist_ok=True)
    with open(os.path.join(plug, 'VirtualAudio'), 'wb') as f:
        f.write(b'plug-in\n')
    write_plist(os.path.join(
        root, 'System/Library/Frameworks/MediaToolbox.framework/1.0',
        'SubServerConfiguration.plist'), {'StartRecorderServer': True})
    write_plist(os.path.join(
        root, 'System/Library/CoreServices/SpringBoard.app/Info.plist'),
        {'CFBundleIdentifier': 'com.apple.springboard'})
    for app, bid in mod.KEPT_APPS:
        write_plist(os.path.join(root, app, 'Info.plist'),
                    {'CFBundleIdentifier': bid})
    saved = os.path.join(root, 'private/var/mobile/Library/Saved Application State',
                         'com.apple.springboard.savedState')
    os.makedirs(saved, exist_ok=True)
    with open(os.path.join(saved, 'data.data'), 'wb') as f:
        f.write(b'state\n')
    os.makedirs(os.path.join(root, 'private/var/mobile/Library/Preferences'),
                exist_ok=True)
    os.makedirs(os.path.join(root, 'etc'), exist_ok=True)
    return root


def fake_bridge_binary(root):
    path = os.path.join(root, 'sweetbridge-bin')
    with open(path, 'wb') as f:
        f.write(b'\xcf\xfa\xed\xfe' + b'fake helper\n')
    return path


def run_main(mod, *argv):
    """Run the tool's CLI in-process; return (SystemExit code or None, stdout)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        with mock.patch.object(sys, 'argv', ['sweet-root-tweaks.py', *argv]):
            try:
                mod.main()
            except SystemExit as e:
                return e.code, out.getvalue()
    return None, out.getvalue()


def main():
    mod = load_tool()
    record_chown_patch = mock.patch('os.chown', create=True,
                                    side_effect=record_chown)
    record_chown_patch.start()
    real_chmod = os.chmod

    def record_chmod(path, want):
        note_chmod(path, want)
        return real_chmod(path, want)

    record_chmod_patch = mock.patch('os.chmod', side_effect=record_chmod)
    record_chmod_patch.start()

    # 1-4. launchd.plist: rename, remove, keep, idempotent.
    root = fresh_root(mod)
    cache_path = os.path.join(root, 'System/Library/xpc/launchd.plist')
    # launchd() preserves the mode the file already had, so the mode
    # it asks for is whatever the file reports before the call.
    before_mode = mode(cache_path)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.launchd(root)
    plist = read_plist(os.path.join(root, 'System/Library/xpc/launchd.plist'))
    jobs = plist['LaunchDaemons']
    check('launchd renames _PanicOnCrash to _PanicOnCrasX on both jobs',
          jobs['com.apple.SpringBoard'].get('_PanicOnCrasX') is True
          and '_PanicOnCrash' not in jobs['com.apple.SpringBoard']
          and '2 _PanicOnCrash renamed' in out.getvalue(),
          f'jobs={sorted(jobs)}')
    check('launchd removes the three noisy jobs and keeps the rest',
          all(k not in jobs for k in ('com.apple.CommCenter',
                                      'com.apple.fairplayd.H2',
                                      'com.apple.bluetoothd'))
          and 'com.apple.mgprobe' in jobs
          and '3 noisy jobs removed' in out.getvalue(),
          f'jobs={sorted(jobs)}')
    check('launchd keeps the file mode and chowns it to its own owner',
          mode_ok(cache_path, before_mode)
          and chowned(cache_path,
                      os.stat(cache_path).st_uid,
                      os.stat(cache_path).st_gid))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.launchd(root)
    check('launchd re-run is a no-op',
          '0 _PanicOnCrash renamed, 0 noisy jobs removed' in out.getvalue(),
          out.getvalue().strip())

    # 5-6. containers: the four dirs, existing dir left alone.
    root = fresh_root(mod)
    marker = os.path.join(root, 'private/var/containers/Bundle/marker.txt')
    with open(marker, 'w') as f:
        f.write('already here\n')
    mod.containers(root)
    base = os.path.join(root, 'private/var/containers')
    check('containers creates Bundle, Data/System, Shared/SystemGroup, Temp',
          all(os.path.isdir(os.path.join(base, sub)) for sub in
              ('Bundle', 'Data/System', 'Shared/SystemGroup', 'Temp')),
          f'{sorted(os.listdir(base))}')
    check('containers leaves an existing dir (and its contents) alone',
          os.path.exists(marker)
          and mode_ok(os.path.join(base, 'Shared/SystemGroup'), 0o755))

    # 7-9. activation: seeded ark, missing container warned, idempotent.
    root = fresh_root(mod)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.activation(root)
    ark = os.path.join(root, 'private/var/containers/Data/System',
                       'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
                       'Library/internal/data_ark.plist')
    data = read_plist(ark)
    check('activation seeds the data ark with Activated / 20H392',
          data.get('-ActivationState') == 'Activated'
          and data.get('-BuildVersion') == '20H392'
          and data.get('-ProductVersion') == '16.7.16'
          and data.get('-DataMigrationCompleted') is True
          and mode_ok(ark, 0o600)
          and chowned(ark, 501, 501),
          f'{data}')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.activation(root)
    check('activation re-run writes the same ark',
          read_plist(ark).get('-ActivationState') == 'Activated')
    root = fresh_root(mod)
    shutil.rmtree(os.path.join(root, 'private/var/containers/Data/System'))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.activation(root)
    check('activation warns and skips when no mobileactivationd container exists',
          'warning: no mobileactivationd system container' in out.getvalue()
          and not os.path.exists(os.path.join(
              root, 'private/var/containers/Data/System')),
          out.getvalue().strip())

    # Pin for run 47210763348: the ark path the tool records comes back
    # through glob (find_container) while the check builds it with
    # os.path.join, and on Windows the two spell the same file with
    # different separators - 'containers\Data/System' from the glob
    # pattern's join vs 'containers/Data/System' from one join
    # component. A raw string comparison misses, so the recorded mode
    # and owner are compared canonically (canon / chowned / mode_ok).
    win_root = 'C:\\fakeroot'
    win_test = ntpath.join(win_root, 'private/var/containers/Data/System',
                           'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
                           'Library/internal/data_ark.plist')
    win_meta = ntpath.join(win_root, 'private/var/containers', 'Data/System',
                           '*', '.com.apple.mobile_container_manager.metadata.plist')
    win_tool = ntpath.join(
        ntpath.dirname(win_meta.replace(
            '*', 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee')),
        'Library/internal', 'data_ark.plist')
    check('a glob-built ark path and a join-built one differ as raw strings',
          win_tool != win_test)
    record_chown(win_tool, 501, 501)
    note_chmod(win_tool, 0o600)
    saved_platform = sys.platform
    sys.platform = 'win32'
    try:
        check('a glob-built ark path matches a join-built one on Windows',
              mode_ok(win_test, 0o600) and chowned(win_test, 501, 501))
    finally:
        sys.platform = saved_platform
        CHOWN_CALLS.pop()
        CHMOD_CALLS.pop()

    # 10-12. audio: plug-in moved, recorder off, missing pieces fine.
    root = fresh_root(mod)
    mod.audio(root)
    check('audio moves VirtualAudio.plugin under HAL.disabled',
          not os.path.exists(os.path.join(
              root, 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin'))
          and os.path.exists(os.path.join(
              root, 'Library/Audio/Plug-Ins/HAL.disabled/VirtualAudio.plugin')),
          f'{os.listdir(os.path.join(root, "Library/Audio/Plug-Ins"))}')
    conf = os.path.join(root, 'System/Library/Frameworks/MediaToolbox.framework/1.0',
                        'SubServerConfiguration.plist')
    check('audio switches StartRecorderServer off in the MediaToolbox config',
          read_plist(conf).get('StartRecorderServer') is False)
    root = fresh_root(mod)
    shutil.rmtree(os.path.join(root, 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin'))
    os.remove(conf)
    try:
        mod.audio(root)
        ok = True
    except Exception as e:  # noqa: BLE001 - the check is the absence of a raise
        ok = False
        detail = repr(e)
    else:
        detail = ''
        ok = not os.path.exists(os.path.join(
            root, 'Library/Audio/Plug-Ins/HAL.disabled'))
    check('audio is fine with no plug-in and no MediaToolbox config', ok, detail)

    # 13-15. motion usage: added, existing value kept, missing bundle warned.
    root = fresh_root(mod)
    mod.motion_usage(root)
    text = 'Allows SpringBoard and PosterBoard to read motion data for lock screen effects'
    sb = os.path.join(root, 'System/Library/CoreServices/SpringBoard.app/Info.plist')
    pb = os.path.join(root, 'Applications/PosterBoard.app/Info.plist')
    check('motion usage adds the description to both Info.plists',
          read_plist(sb).get('NSMotionUsageDescription') == text
          and read_plist(pb).get('NSMotionUsageDescription') == text)
    root = fresh_root(mod)
    sb = os.path.join(root, 'System/Library/CoreServices/SpringBoard.app/Info.plist')
    write_plist(sb, {'CFBundleIdentifier': 'com.apple.springboard',
                     'NSMotionUsageDescription': 'owner text'})
    mod.motion_usage(root)
    check('motion usage never overwrites an existing description',
          read_plist(sb).get('NSMotionUsageDescription') == 'owner text')
    root = fresh_root(mod)
    sb = os.path.join(root, 'System/Library/CoreServices/SpringBoard.app/Info.plist')
    pb = os.path.join(root, 'Applications/PosterBoard.app/Info.plist')
    os.remove(pb)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.motion_usage(root)
    check('motion usage warns and skips a missing bundle',
          'warning: missing' in out.getvalue() and 'PosterBoard' in out.getvalue()
          and read_plist(sb).get('NSMotionUsageDescription') == text,
          out.getvalue().strip())

    # 16-17. reduce-motion: both prefs merged, existing keys kept.
    root = fresh_root(mod)
    write_plist(os.path.join(root, 'private/var/mobile/Library/Preferences',
                             'com.apple.Accessibility.plist'),
                {'VoiceOverEnabled': False})
    mod.reduce_motion(root)
    prefs = os.path.join(root, 'private/var/mobile/Library/Preferences')
    acc = read_plist(os.path.join(prefs, 'com.apple.Accessibility.plist'))
    uni = read_plist(os.path.join(prefs, 'com.apple.universalaccess.plist'))
    check('reduce-motion sets ReduceMotionEnabled and reduceMotion/reduceTransparency',
          acc.get('ReduceMotionEnabled') is True
          and uni.get('reduceMotion') is True
          and uni.get('reduceTransparency') is True,
          f'acc={acc} uni={uni}')
    check('reduce-motion merges instead of replacing the pref file',
          acc.get('VoiceOverEnabled') is False
          and mode_ok(os.path.join(prefs, 'com.apple.Accessibility.plist'), 0o600)
          and chowned(os.path.join(prefs, 'com.apple.Accessibility.plist'),
                      501, 501))

    # 18-22. ls-preseed: four containers, Info.plist id wins, fallbacks, skips.
    root = fresh_root(mod)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.ls_preseed(root)
    data_dir = os.path.join(root, 'private/var/containers/Data')
    made = sorted(d for d in os.listdir(data_dir)
                  if d != 'System' and os.path.isdir(os.path.join(data_dir, d)))
    check('ls-preseed creates one Data container per kept app',
          made == ['com.apple.PosterBoard', 'com.apple.Preferences',
                   'com.apple.mobilesafari', 'com.apple.purplebuddy'],
          f'made={made}')
    meta_path = os.path.join(
        data_dir, 'com.apple.Preferences',
        '.com.apple.mobile_container_manager.metadata.plist')
    meta = read_plist(meta_path)
    check('ls-preseed metadata carries MCMMetadataIdentifier, mobile-owned 0600',
          meta.get('MCMMetadataIdentifier') == 'com.apple.Preferences'
          and mode_ok(meta_path, 0o600))
    root = fresh_root(mod)
    write_plist(os.path.join(root, 'Applications/Preferences.app/Info.plist'),
                {'CFBundleIdentifier': 'com.example.Prefs'})
    mod.ls_preseed(root)
    data_dir = os.path.join(root, 'private/var/containers/Data')
    check('ls-preseed uses the Info.plist bundle id over the known fallback',
          os.path.isdir(os.path.join(data_dir, 'com.example.Prefs'))
          and not os.path.isdir(os.path.join(data_dir, 'com.apple.Preferences')))
    root = fresh_root(mod)
    os.remove(os.path.join(root, 'Applications/MobileSafari.app/Info.plist'))
    shutil.rmtree(os.path.join(root, 'Applications/Setup.app'))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.ls_preseed(root)
    check('ls-preseed falls back to the known id without an Info.plist',
          os.path.isdir(os.path.join(
              root, 'private/var/containers/Data/com.apple.mobilesafari'))
          and 'warning: missing' in out.getvalue()
          and 'MobileSafari' in out.getvalue(),
          out.getvalue().strip())
    check('ls-preseed warns and skips an app that is not in the image',
          not os.path.exists(os.path.join(
              root, 'private/var/containers/Data/com.apple.purplebuddy'))
          and 'warning: missing' in out.getvalue()
          and 'Setup.app' in out.getvalue(),
          out.getvalue().strip())
    root = fresh_root(mod)
    guest = os.path.join(root, 'private/var/containers/Data/com.apple.Preferences')
    write_plist(os.path.join(
        guest, '.com.apple.mobile_container_manager.metadata.plist'),
        {'MCMMetadataIdentifier': 'com.apple.Preferences'})
    with open(os.path.join(guest, 'guest-file.txt'), 'w') as f:
        f.write('guest made this\n')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.ls_preseed(root)
    check('ls-preseed leaves a guest-created container alone',
          os.path.exists(os.path.join(guest, 'guest-file.txt'))
          and 'already exists' in out.getvalue(),
          out.getvalue().strip())

    # 23-25. find_daemons_parent: nested, in a list, absent.
    check('find_daemons_parent finds the nested LaunchDaemons parent',
          mod.find_daemons_parent(
              {'a': {'/System/Library/LaunchDaemons/com.apple.x':
                     {'Label': 'com.apple.x'}}})
          == {'/System/Library/LaunchDaemons/com.apple.x':
              {'Label': 'com.apple.x'}})
    check('find_daemons_parent searches lists too',
          mod.find_daemons_parent(
              [{'/System/Library/LaunchDaemons/com.apple.y':
                {'Label': 'com.apple.y'}}])
          == {'/System/Library/LaunchDaemons/com.apple.y':
              {'Label': 'com.apple.y'}})
    check('find_daemons_parent returns None when there is no such parent',
          mod.find_daemons_parent({'LaunchDaemons': {'com.apple.x': {'Label': 'x'}}})
          is None)

    # 26-31. install-bridge: happy path, idempotent, three loud failures.
    root = fresh_root(mod)
    binary = fake_bridge_binary(root)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.install_bridge(root, binary)
    bin_dst = os.path.join(root, 'usr/local/bin/sweetbridge')
    plist_dst = os.path.join(root, 'Library/LaunchDaemons/com.sweet.bridge.plist')
    cache = read_plist(os.path.join(root, 'System/Library/xpc/launchd.plist'))
    job = read_plist(plist_dst)
    check('install-bridge copies the binary 0755 root-owned, byte-identical',
          open(bin_dst, 'rb').read() == open(binary, 'rb').read()
          and mode_ok(bin_dst, 0o755) and chowned(bin_dst, 0, 0))
    check('install-bridge writes the RunAtLoad plist with no KeepAlive',
          job.get('Label') == 'com.sweet.bridge'
          and job.get('ProgramArguments') == ['/usr/local/bin/sweetbridge']
          and job.get('RunAtLoad') is True and 'KeepAlive' not in job
          and mode_ok(plist_dst, 0o644),
          f'{job}')
    check('install-bridge inserts the job into the compiled cache by exact path',
          cache['Daemons'].get('/Library/LaunchDaemons/com.sweet.bridge.plist')
          == {'Label': 'com.sweet.bridge',
              'ProgramArguments': ['/usr/local/bin/sweetbridge'],
              'RunAtLoad': True})
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.install_bridge(root, binary)
    cache = read_plist(os.path.join(root, 'System/Library/xpc/launchd.plist'))
    check('install-bridge re-run updates the one cache entry, never duplicates it',
          list(cache['Daemons']).count(
              '/Library/LaunchDaemons/com.sweet.bridge.plist') == 1
          and len([k for k in cache['Daemons']
                   if k.startswith('/Library/LaunchDaemons/com.sweet')]) == 1)
    root = fresh_root(mod)
    try:
        mod.install_bridge(root, os.path.join(root, 'no-such-binary'))
        code = None
    except SystemExit as e:
        code = e.code
    check('install-bridge exits 1 and writes nothing with no binary',
          code == 1 and not os.path.exists(os.path.join(root, 'usr/local/bin')))
    root = fresh_root(mod)
    os.remove(os.path.join(root, 'System/Library/xpc/launchd.plist'))
    try:
        mod.install_bridge(root, fake_bridge_binary(root))
        code = None
    except SystemExit as e:
        code = e.code
    check('install-bridge exits 1 and writes nothing with no launchd cache',
          code == 1 and not os.path.exists(os.path.join(root, 'usr/local/bin')))
    root = fresh_root(mod)
    write_plist(os.path.join(root, 'System/Library/xpc/launchd.plist'),
                {'LaunchDaemons': {'com.apple.mgprobe': {'Label': 'com.apple.mgprobe'}}})
    try:
        mod.install_bridge(root, fake_bridge_binary(root))
        code = None
    except SystemExit as e:
        code = e.code
    check('install-bridge exits 1 when the cache has no LaunchDaemons parent',
          code == 1 and not os.path.exists(os.path.join(root, 'usr/local/bin')))

    # 32-35. resolv-conf: the opt-in resolver, idempotent, two loud failures.
    root = fresh_root(mod)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        mod.resolv_conf(root)
    resolv = os.path.join(root, 'etc/resolv.conf')
    content = (open(resolv, encoding='utf-8').read()
               if os.path.exists(resolv) else '')
    check('resolv-conf writes nameserver 10.0.2.3 root-owned 0644',
          content == mod.RESOLV_CONF and mode_ok(resolv, 0o644)
          and chowned(resolv, 0, 0),
          f'content={content!r}')
    with contextlib.redirect_stdout(io.StringIO()):
        mod.resolv_conf(root)
    again = (open(resolv, encoding='utf-8').read()
             if os.path.exists(resolv) else '')
    check('resolv-conf re-run replaces the file with the same one line',
          again == mod.RESOLV_CONF, f'content={again!r}')
    root = fresh_root(mod)
    shutil.rmtree(os.path.join(root, 'etc'))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod.resolv_conf(root)
            code = None
        except SystemExit as e:
            code = e.code
    check('resolv-conf exits 1 and writes nothing when /etc is missing',
          code == 1 and 'no /etc directory' in err.getvalue()
          and not os.path.exists(os.path.join(root, 'etc')),
          err.getvalue().strip())
    root = fresh_root(mod)
    os.makedirs(os.path.join(root, 'etc/resolv.conf'))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod.resolv_conf(root)
            code = None
        except SystemExit as e:
            code = e.code
    check('resolv-conf exits 1 when /etc/resolv.conf cannot be written',
          code == 1 and 'could not write' in err.getvalue(),
          err.getvalue().strip())

    # pin-host: the /etc/hosts block, existing lines kept, idempotent,
    # and the loud parse / /etc failures.
    root = fresh_root(mod)
    hosts = os.path.join(root, 'etc/hosts')
    with open(hosts, 'w', encoding='utf-8', newline='\n') as f:
        f.write('127.0.0.1 localhost\n::1 localhost\n')
    with contextlib.redirect_stdout(io.StringIO()):
        mod.pin_hosts(root, mod.parse_pin_hosts(
            ['example.com=172.66.147.243,104.20.23.154']))
    content = open(hosts, encoding='utf-8').read()
    check('pin-host writes a marked block with one line per address',
          '127.0.0.1 localhost' in content
          and '172.66.147.243 example.com' in content
          and '104.20.23.154 example.com' in content
          and content.count(mod.HOSTS_BEGIN) == 1
          and content.count(mod.HOSTS_END) == 1
          and mode_ok(hosts, 0o644) and chowned(hosts, 0, 0),
          f'content={content!r}')
    with contextlib.redirect_stdout(io.StringIO()):
        mod.pin_hosts(root, mod.parse_pin_hosts(['example.com=1.2.3.4']))
    again = open(hosts, encoding='utf-8').read()
    check('pin-host re-run replaces its block and keeps other lines',
          again.count(mod.HOSTS_BEGIN) == 1
          and '1.2.3.4 example.com' in again
          and '104.20.23.154 example.com' not in again
          and '127.0.0.1 localhost' in again,
          f'content={again!r}')
    grown = mod.parse_pin_hosts(['example.com=1.2.3.4',
                                 'www.example.com=5.6.7.8,9.9.9.9'])
    check('parse-pin-host accepts the repeatable HOST=IP[,IP] form',
          grown == [('example.com', ['1.2.3.4']),
                    ('www.example.com', ['5.6.7.8', '9.9.9.9'])],
          f'{grown}')
    for value, why in (('example.com', 'no ='),
                       ('bad host=1.2.3.4', 'bad host'),
                       ('example.com=nope', 'bad ip')):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                mod.parse_pin_hosts([value])
                code = None
            except SystemExit as e:
                code = e.code
        check(f'parse-pin-host exits 1 for {why}',
              code == 1 and '--pin-host' in err.getvalue(),
              err.getvalue().strip())
    root = fresh_root(mod)
    shutil.rmtree(os.path.join(root, 'etc'))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod.pin_hosts(root, [('example.com', ['1.2.3.4'])])
            code = None
        except SystemExit as e:
            code = e.code
    check('pin-host exits 1 and writes nothing when /etc is missing',
          code == 1 and 'no /etc directory' in err.getvalue()
          and not os.path.exists(os.path.join(root, 'etc')),
          err.getvalue().strip())
    root = fresh_root(mod)
    os.makedirs(os.path.join(root, 'etc/hosts'))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod.pin_hosts(root, [('example.com', ['1.2.3.4'])])
            code = None
        except SystemExit as e:
            code = e.code
    check('pin-host exits 1 when /etc/hosts cannot be written',
          code == 1 and 'could not write' in err.getvalue(),
          err.getvalue().strip())

    # #116/#117: byte preservation and marker boundaries.
    root = fresh_root(mod)
    hosts = os.path.join(root, 'etc/hosts')
    raw = b'127.0.0.1 localhost\r\n# caf\xe9\r\n'
    with open(hosts, 'wb') as f:
        f.write(raw)
    with contextlib.redirect_stdout(io.StringIO()):
        mod.pin_hosts(root, [('example.test', ['192.0.2.1'])])
    out = open(hosts, 'rb').read()
    check('pin-host keeps non-UTF-8 bytes and CRLF outside the block (#117)',
          out.startswith(raw) and b'\xe9' in out
          and b'192.0.2.1 example.test\r\n' in out
          and b'\r\n# END SWEET pinned hosts' in out,
          f'out={out!r}')
    raw = (b'127.0.0.1 localhost\n'
           b'# BEGIN SWEET pinned hosts (issue #5)\n'
           b'192.0.2.7 printer\n')
    with open(hosts, 'wb') as f:
        f.write(raw)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod.pin_hosts(root, [('example.test', ['192.0.2.1'])])
            code = None
        except SystemExit as e:
            code = e.code
    check('pin-host refuses an incomplete block and leaves the file byte-identical (#116)',
          code == 1 and 'incomplete or duplicated' in err.getvalue()
          and open(hosts, 'rb').read() == raw,
          err.getvalue().strip())
    raw = (b'# BEGIN SWEET pinned hosts (issue #5)\n'
           b'# END SWEET pinned hosts\n'
           b'# BEGIN SWEET pinned hosts (issue #5)\n'
           b'# END SWEET pinned hosts\n')
    with open(hosts, 'wb') as f:
        f.write(raw)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod.pin_hosts(root, [('example.test', ['192.0.2.1'])])
            code = None
        except SystemExit as e:
            code = e.code
    check('pin-host refuses duplicated markers and leaves the file alone (#116)',
          code == 1 and open(hosts, 'rb').read() == raw,
          err.getvalue().strip())

    # #118: DNS labels, not just a legal character set.
    for host in ('one..two', 'a.-bad', 'a.b-', 'a' * 64 + '.test'):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                mod.parse_pin_hosts([host + '=192.0.2.1'])
                code = None
            except SystemExit as e:
                code = e.code
        check(f'parse-pin-host rejects the invalid label {host[:20]!r} (#118)',
              code == 1, err.getvalue().strip())
    check('parse-pin-host accepts a 63-character label (#118)',
          mod.parse_pin_hosts(['a' * 63 + '.test=192.0.2.1'])
          == [('a' * 63 + '.test', ['192.0.2.1'])])
    for value in ('example.test=fe80::1%eth0',
                  'example.test=fe80::1%r\u00e9seau'):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                mod.parse_pin_hosts([value])
                code = None
            except SystemExit as e:
                code = e.code
        check(f'parse-pin-host rejects the scoped IP {value[-12:]!r} (#127)',
              code == 1, err.getvalue().strip())

    # vnet-up: binary + plist + cache entry, idempotent, two loud failures.
    root = fresh_root(mod)
    binary = os.path.join(root, 'tools-vnet-up')
    with open(binary, 'w', encoding='ascii') as f:
        f.write('stub vnet binary\n')
    with contextlib.redirect_stdout(io.StringIO()):
        mod.vnet_up(root, binary)
    installed = os.path.join(root, 'usr/local/bin/sweet-vnet-up')
    plist = os.path.join(root, 'Library/LaunchDaemons/com.sweet.vnet.plist')
    job = plistlib.load(open(plist, 'rb'))
    cache = plistlib.load(open(
        os.path.join(root, 'System/Library/xpc/launchd.plist'), 'rb'))

    def cache_entry(c):
        for parent in c.values():
            if isinstance(parent, dict) and mod.VNET_CACHE_KEY in parent:
                return parent[mod.VNET_CACHE_KEY]
        return None

    check('vnet-up installs the ioctl helper root-owned 0755',
          os.path.isfile(installed)
          and open(installed, encoding='ascii').read() == 'stub vnet binary\n'
          and mode_ok(installed, 0o755) and chowned(installed, 0, 0))
    check('vnet-up writes a RunAtLoad plist and its cache entry',
          job.get('Label') == mod.VNET_LABEL
          and job.get('RunAtLoad') is True
          and job.get('ProgramArguments') == ['/' + mod.VNET_BIN_REL]
          and cache_entry(cache) is not None)
    with contextlib.redirect_stdout(io.StringIO()):
        mod.vnet_up(root, binary)
    cache = plistlib.load(open(
        os.path.join(root, 'System/Library/xpc/launchd.plist'), 'rb'))
    count = sum(1 for parent in cache.values()
                if isinstance(parent, dict) and mod.VNET_CACHE_KEY in parent)
    check('vnet-up re-run leaves one cache entry', count == 1, f'{count}')
    root = fresh_root(mod)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod.vnet_up(root, os.path.join(root, 'no-such-helper'))
            code = None
        except SystemExit as e:
            code = e.code
    check('vnet-up exits 1 and writes nothing without the helper binary',
          code == 1 and 'no compiled sweet-vnet-up' in err.getvalue()
          and not os.path.exists(os.path.join(root, 'usr/local/bin')),
          err.getvalue().strip())
    root = fresh_root(mod)
    binary = os.path.join(root, 'tools-vnet-up')
    with open(binary, 'w', encoding='ascii') as f:
        f.write('stub\n')
    write_plist(os.path.join(root, 'System/Library/xpc/launchd.plist'),
                {'NotLaunchDaemons': {}})
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            mod.vnet_up(root, binary)
            code = None
        except SystemExit as e:
            code = e.code
    check('vnet-up exits 1 when the cache has no LaunchDaemons parent',
          code == 1 and 'no LaunchDaemons parent' in err.getvalue()
          and not os.path.exists(os.path.join(root, 'usr/local/bin')),
          err.getvalue().strip())

    # 36-37. saved state: dirs removed, missing dirs fine.
    root = fresh_root(mod)
    csstore = os.path.join(root, 'private/var/mobile/Library/Saved Application State',
                           'com.apple.springboard.csstore')
    os.makedirs(csstore, exist_ok=True)
    mod.saved_state(root)
    base = os.path.join(root, 'private/var/mobile/Library/Saved Application State')
    check('saved state removes the SpringBoard savedState and csstore dirs',
          not os.path.exists(os.path.join(base, 'com.apple.springboard.savedState'))
          and not os.path.exists(csstore))
    try:
        mod.saved_state(root)
        ok = True
    except Exception:  # noqa: BLE001 - the check is the absence of a raise
        ok = False
    check('saved state is fine when the dirs are already gone', ok)

    # 34-38. CLI: usage exits, full run writes the prefs, opt-ins off by default.
    code, out = run_main(mod)
    check('CLI with no root exits with the usage text',
          code is not None and code != 0 and 'MOUNTED_ROOT' in str(code),
          f'code={code!r}')
    root = fresh_root(mod)
    code, out = run_main(mod, os.path.join(root, 'no-such-root'))
    check('CLI exits with usage for a root without System/Library/xpc',
          code is not None and code != 0 and 'MOUNTED_ROOT' in str(code))
    root = fresh_root(mod)
    code, out = run_main(mod, root)
    prefs = os.path.join(root, 'private/var/mobile/Library/Preferences')
    mig = read_plist(os.path.join(prefs, 'com.apple.migration.plist'))
    sbp = read_plist(os.path.join(prefs, 'com.apple.springboard.plist'))
    buddy = read_plist(os.path.join(prefs, 'com.apple.purplebuddy.plist'))
    buddy_nb = read_plist(os.path.join(
        prefs, 'com.apple.purplebuddy.notbackedup.plist'))
    check('CLI full run exits 0 and writes the migration / SpringBoard / Setup prefs',
          code is None
          and mig.get('LastSystemVersion') == '20H392'
          and sbp.get('BKNoWatchdogs') is True
          and sbp.get('MCForceShowCloudConfigurationUI') is False
          and sbp.get('SBDeviceLockBlocked') is False
          and sbp.get('SBDeviceLockFailedAttempts') == 0
          and sbp.get('SBAutoLockTime') == 0
          and sbp.get('SBDontLockEver') is True
          and sbp.get('SBDisableIdleSleep') is True
          and sbp.get('SBDisableAutoDim') is True
          and sbp.get('SBDontDimOrLockOnAC') is True
          and sbp.get('SBDisableAttentionAwareness') is True
          and sbp.get('SBSupportTapToWake') is True
          and buddy.get('SetupDone') is True
          and buddy.get('SetupVersion') == 11
          and buddy_nb.get('ShouldRunDiagnosticsMiniBuddy') is False
          and read_plist(os.path.join(
              prefs, 'com.apple.managedconfiguration.notbackedup.plist')
          ).get('LockdownActivationIndicatesCloudConfigurationAvailable') is False,
          f'code={code} mig={mig} sb={sbp} buddy={buddy}')
    check('CLI full run leaves the opt-in steps off by default',
          not os.path.exists(os.path.join(
              root, 'private/var/containers/Data/com.apple.Preferences'))
          and not os.path.exists(os.path.join(root, 'usr/local/bin/sweetbridge'))
          and not os.path.exists(os.path.join(root, 'etc/resolv.conf')))
    root = fresh_root(mod)
    code, out = run_main(mod, '--resolv-conf', root)
    resolv = os.path.join(root, 'etc/resolv.conf')
    content = (open(resolv, encoding='utf-8').read()
               if os.path.exists(resolv) else '')
    check('CLI --resolv-conf writes the user-NAT resolver',
          code is None and content == mod.RESOLV_CONF,
          f'code={code} content={content!r}')
    root = fresh_root(mod)
    code, out = run_main(mod, '--pin-host', 'example.com=1.2.3.4,5.6.7.8',
                         root)
    hosts = os.path.join(root, 'etc/hosts')
    content = (open(hosts, encoding='utf-8').read()
               if os.path.exists(hosts) else '')
    check('CLI --pin-host writes the hosts block',
          code is None and '1.2.3.4 example.com' in content
          and '5.6.7.8 example.com' in content,
          f'code={code} content={content!r}')
    root = fresh_root(mod)
    code, out = run_main(mod, '--pin-host=example.com=1.2.3.4', root)
    content = (open(os.path.join(root, 'etc/hosts'), encoding='utf-8').read()
               if os.path.exists(os.path.join(root, 'etc/hosts')) else '')
    check('CLI --pin-host=HOST=IP also works',
          code is None and '1.2.3.4 example.com' in content,
          f'code={code} content={content!r}')
    root = fresh_root(mod)
    cache = os.path.join(root, 'System/Library/xpc/launchd.plist')
    before = open(cache, 'rb').read()
    code, out = run_main(mod, '--pin-host', 'example.com=not-an-ip', root)
    check('CLI rejects an invalid pin before mutating the root (#121)',
          code == 1 and open(cache, 'rb').read() == before
          and not os.path.exists(os.path.join(root, 'etc/hosts')),
          f'code={code}')
    root = fresh_root(mod)
    binary = os.path.join(root, 'tools-vnet-up')
    with open(binary, 'w', encoding='ascii') as f:
        f.write('stub vnet binary\n')
    code, out = run_main(mod, '--install-vnet-up',
                         '--vnet-up-binary=' + binary, root)
    vnet = os.path.join(root, 'usr/local/bin/sweet-vnet-up')
    check('CLI --install-vnet-up installs the ioctl helper',
          code is None and os.path.isfile(vnet)
          and open(vnet, encoding='ascii').read() == 'stub vnet binary\n',
          f'code={code}')

    # Issue #95: the workflow's virtio branch must pass
    # --install-vnet-up. Commit 42b2568 dropped that one line from
    # rootfs.yml while the CLI flag, vnet_up() and VIRTIO-NET.md all
    # still promised the LaunchDaemon, so virtio staged DNS alone and
    # the guest had no address or route. Read the exact args out of
    # the workflow and run the CLI with them on a fake root, so a
    # repeat of the silent removal fails here instead of in CI.
    workflow = open(WORKFLOW, encoding='utf-8').read()
    step = workflow.split('- name: Apply SWEET root tweaks', 1)[1]
    step = step.split('\n      - ', 1)[0]
    virtio = step.split('= "virtio" ]; then', 1)[1].split('\n          fi', 1)[0]
    wf_args = ' '.join(re.findall(r'TWEAK_ARGS\+=\(([^)]+)\)',
                                  virtio)).split()
    check('workflow virtio branch passes --install-vnet-up and --pin-host',
          '--install-vnet-up' in wf_args and '--pin-host' in wf_args
          and any(a.startswith('example.com=') for a in wf_args),
          f'{wf_args}')
    root = fresh_root(mod)
    binary = os.path.join(root, 'tools-vnet-up')
    with open(binary, 'w', encoding='ascii') as f:
        f.write('stub vnet binary\n')
    code, out = run_main(mod, *wf_args,
                         '--vnet-up-binary=' + binary, root)
    vnet = os.path.join(root, 'usr/local/bin/sweet-vnet-up')
    plist = os.path.join(root, 'Library/LaunchDaemons/com.sweet.vnet.plist')
    cache = read_plist(os.path.join(root, 'System/Library/xpc/launchd.plist'))
    cache_hit = any(isinstance(p, dict) and mod.VNET_CACHE_KEY in p
                    for p in cache.values())
    check('workflow virtio args stage DNS, the hosts pin + the vnet job on a fake root',
          code is None
          and open(os.path.join(root, 'etc/resolv.conf'),
                   encoding='utf-8').read() == mod.RESOLV_CONF
          and '172.66.147.243 example.com' in open(
              os.path.join(root, 'etc/hosts'), encoding='utf-8').read()
          and os.path.isfile(vnet)
          and open(vnet, encoding='ascii').read() == 'stub vnet binary\n'
          and read_plist(plist).get('Label') == mod.VNET_LABEL
          and cache_hit,
          f'code={code} args={wf_args}')
    root = fresh_root(mod)
    binary = fake_bridge_binary(root)
    code, out = run_main(mod, '--ls-preseed', '--install-bridge',
                         '--bridge-binary=' + binary, root)
    check('CLI --ls-preseed + --install-bridge run both opt-in steps',
          code is None
          and os.path.isdir(os.path.join(
              root, 'private/var/containers/Data/com.apple.Preferences'))
          and os.path.exists(os.path.join(root, 'usr/local/bin/sweetbridge')),
          f'code={code}')

    # 39. Default bridge-binary discovery: tools/sweetbridge next to the script.
    work = tempfile.mkdtemp()
    shutil.copyfile(TOOL, os.path.join(work, 'sweet-root-tweaks.py'))
    with open(os.path.join(work, 'sweetbridge'), 'wb') as f:
        f.write(b'fake staged helper\n')
    spec = importlib.util.spec_from_file_location(
        'sweet_root_tweaks_copy',
        os.path.join(work, 'sweet-root-tweaks.py'))
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    root = fresh_root(mod)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        copy.install_bridge(root)
    check('install-bridge finds tools/sweetbridge next to the script by default',
          open(os.path.join(root, 'usr/local/bin/sweetbridge'), 'rb').read()
          == b'fake staged helper\n')

    record_chown_patch.stop()
    record_chmod_patch.stop()
    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
