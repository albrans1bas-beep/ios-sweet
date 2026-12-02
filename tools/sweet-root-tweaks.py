#!/usr/bin/env python3
"""Apply the SWEET bring-up changes to an iOS root made by tools/mkiosroot.sh.

  sudo sweet-root-tweaks.py [--ls-preseed] MOUNTED_ROOT

MOUNTED_ROOT is the HFS+ image mounted read-write (Linux: run
`fsck.hfsplus -fy` on the image, then `mount -t hfsplus -o loop,force`).
Run as root (it writes root/mobile owned files). Idempotent. This is what
turned the plain mkiosroot.sh output into the images that reach the home
screen (image versions v8-v14 in NOTES.md):

  launchd.plist   _PanicOnCrash -> _PanicOnCrasX (a crashing daemon must not
                  panic the system); CommCenter jobs removed (no baseband: it
                  crash-loops and Setup blocks on its CoreTelephony XPC)
  containers      /private/var/containers/{Bundle,Data/System,Shared/SystemGroup,Temp}
                  (on iOS they live on the data volume)
  migration       LastSystemVersion so DataMigration does not run for an hour
                  on every boot
  audio           VirtualAudio HAL plug-in disabled (mediaserverd crash)
  MediaToolbox    StartRecorderServer=false (camera filter prewarm calls a
                  NULL OpenGL function without a GPU -> mediaserverd crash loop)
  SpringBoard     BKNoWatchdogs (one slow CPU path, no scene-create watchdog
                  kills), no cloud-configuration UI
  Setup           skipped: SetupDone, SetupFinishedAllSteps, SetupVersion 11,
                  mini-buddy flags off
  activation      mobileactivationd data ark seeded; the actual Activated state
                  comes from its Hactivation branch, selected by the /chosen
                  security-status properties in tools/mkadt.py
  reduce-motion   S1 (PLAN-V2 / docs/PERFORMANCE.md section 5): Reduce Motion
                  + Reduce Transparency on by default in the image, so the
                  CPU rasteriser does not pay for app-open zoom, wallpaper
                  parallax/motion, or blur. Reversible in the guest at
                  Settings > Accessibility. Not yet measured in QEMU —
                  measure tap_latency_ms / app_launch_s before and after
                  with tools/sweet-metrics.py + tools/sweet-metric-gate.py.
  ls-preseed      M0/W3 (PLAN-V2 docs/LS-PRESEED.md approach B, opt-in with
                  --ls-preseed): pre-create the four kept apps' Data
                  containers (metadata plist with MCMMetadataIdentifier)
                  so lsd / containermanagerd may skip creating them on
                  first boot. Unmeasured in a booted guest — if the daemon
                  ignores or rebuilds them, drop the flag.
"""
import glob, os, plistlib, shutil, sys

BUILD, VERSION = '20H392', '16.7.16'
MOBILE = 501

# The four apps mkiosroot.sh keeps for first boot (docs/LS-PRESEED.md):
# (app directory in the image, known CFBundleIdentifier fallback).
KEPT_APPS = [
    ('Applications/Preferences.app', 'com.apple.Preferences'),
    ('Applications/Setup.app', 'com.apple.purplebuddy'),
    ('Applications/MobileSafari.app', 'com.apple.mobilesafari'),
    ('Applications/PosterBoard.app', 'com.apple.PosterBoard'),
]


def load(path):
    with open(path, 'rb') as f:
        return plistlib.load(f)


def save(path, data, uid, gid, mode, fmt=plistlib.FMT_BINARY):
    with open(path, 'wb') as f:
        plistlib.dump(data, f, fmt=fmt)
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def merge_pref(root, name, values):
    """Merge keys into /var/mobile/Library/Preferences/NAME.plist (mobile, 0600)."""
    path = os.path.join(root, 'private/var/mobile/Library/Preferences', name + '.plist')
    data = load(path) if os.path.exists(path) else {}
    data.update(values)
    save(path, data, MOBILE, MOBILE, 0o600)
    print('pref', name, sorted(values))


def launchd(root):
    path = os.path.join(root, 'System/Library/xpc/launchd.plist')
    st = os.stat(path)
    plist = load(path)
    jobs = plist['LaunchDaemons']
    renamed = 0
    for job in jobs.values():
        if '_PanicOnCrash' in job:
            job['_PanicOnCrasX'] = job.pop('_PanicOnCrash')
            renamed += 1
    drop = {'com.apple.CommCenter', 'com.apple.fairplayd.H2',
            'com.apple.bluetoothd'}
    removed = [k for k, j in jobs.items() if j.get('Label') in drop]
    for k in removed:
        del jobs[k]
    save(path, plist, st.st_uid, st.st_gid, st.st_mode & 0o7777)
    print(f'launchd.plist: {renamed} _PanicOnCrash renamed, {len(removed)} noisy jobs removed')


def containers(root):
    base = os.path.join(root, 'private/var/containers')
    for sub, uid in (('Bundle', 33), ('Data/System', 0), ('Shared/SystemGroup', 0), ('Temp', 0)):
        d = os.path.join(base, sub)
        if not os.path.isdir(d):
            os.makedirs(d)
            os.chown(d, uid, uid)
            os.chmod(d, 0o755)
            print('mkdir', d)


def find_container(root, kind, identifier):
    for meta in glob.glob(os.path.join(root, 'private/var/containers', kind, '*',
                                       '.com.apple.mobile_container_manager.metadata.plist')):
        if load(meta).get('MCMMetadataIdentifier') == identifier:
            return os.path.dirname(meta)
    return None


def activation(root):
    c = find_container(root, 'Data/System', 'com.apple.mobileactivationd')
    if c is None:
        print('warning: no mobileactivationd system container in the image; skipped data ark')
        return
    d = os.path.join(c, 'Library/internal')
    os.makedirs(d, exist_ok=True)
    os.chown(d, MOBILE, MOBILE)
    os.chmod(d, 0o755)
    save(os.path.join(d, 'data_ark.plist'), {
        '-ActivationState': 'Activated', '-BrickState': False,
        '-BuildVersion': BUILD, '-ProductVersion': VERSION,
        '-DataMigrationCompleted': True, '-PreSydroDataMigrationCompleted': True,
    }, MOBILE, MOBILE, 0o600)
    print('data ark', d)


def audio(root):
    src = os.path.join(root, 'Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin')
    dst_dir = os.path.join(root, 'Library/Audio/Plug-Ins/HAL.disabled')
    if os.path.exists(src):
        os.makedirs(dst_dir, exist_ok=True)
        shutil.move(src, dst_dir)
        print('VirtualAudio.plugin disabled')
    for conf in glob.glob(os.path.join(root, 'System/Library/Frameworks/MediaToolbox.framework/*/SubServerConfiguration.plist')):
        st = os.stat(conf)
        data = load(conf)
        data['StartRecorderServer'] = False
        save(conf, data, st.st_uid, st.st_gid, st.st_mode & 0o7777, plistlib.FMT_XML)
        print('StartRecorderServer off', os.path.relpath(conf, root))


def motion_usage(root):
    """SpringBoard aborts on first motion access (TCC wants NSMotionUsageDescription)."""
    bundles = [
        'System/Library/CoreServices/SpringBoard.app/Info.plist',
        'Applications/PosterBoard.app/Info.plist',
    ]
    text = 'Allows SpringBoard and PosterBoard to read motion data for lock screen effects'
    for rel in bundles:
        path = os.path.join(root, rel)
        if not os.path.exists(path):
            print('warning: missing', rel)
            continue
        st = os.stat(path)
        data = load(path)
        if 'NSMotionUsageDescription' in data:
            continue
        data['NSMotionUsageDescription'] = text
        save(path, data, st.st_uid, st.st_gid, st.st_mode & 0o7777)
        print('motion usage', rel)


def reduce_motion(root):
    """S1: trim animations / wallpaper motion / blur in the image.

    Uses the iOS accessibility settings, the same keys as
    `defaults write com.apple.Accessibility ReduceMotionEnabled 1`
    and `defaults write com.apple.universalaccess reduceMotion 1`
    / `reduceTransparency 1`:
      * Reduce Motion: no app-open zoom, no wallpaper parallax/motion.
      * Reduce Transparency: no blur / translucency in Control Center,
        Notification Center and app chrome.
    Both are plain preference merges (see merge_pref), idempotent,
    and reversible in the guest under Settings > Accessibility.
    """
    merge_pref(root, 'com.apple.Accessibility', {'ReduceMotionEnabled': True})
    merge_pref(root, 'com.apple.universalaccess',
               {'reduceMotion': True, 'reduceTransparency': True})


def ls_preseed(root):
    """M0/W3, docs/LS-PRESEED.md approach B (opt-in, --ls-preseed only).

    Pre-create the four kept apps' Data containers under
    private/var/containers/Data/<bundle-id>/, each holding a
    .com.apple.mobile_container_manager.metadata.plist with
    MCMMetadataIdentifier = <bundle-id> — the same metadata
    find_container() already reads. The hope is that
    containermanagerd accepts the pre-created container instead of
    creating it through a synchronous XPC on first boot, which is
    what lsd pays ~7 s per bundle for under TCG.

    Whether the daemon accepts them is UNKNOWN until a booted guest
    is measured (compare boot_to_home / tap_latency_ms with and
    without, via tools/sweet-metrics.py + the metric gate). If it
    ignores or rebuilds them, drop this step. That is why it is
    behind a flag and off by default: never let an unmeasured
    pre-seed into a shipped image.

    Bundle ids come from each app's Info.plist when present, falling
    back to the known ids for the four kept apps. An app that is not
    in the image at all is warned about and skipped, and a container
    the guest already created (find_container finds one) is left
    alone, so the step is idempotent.
    """
    for rel, fallback in KEPT_APPS:
        app = os.path.join(root, rel)
        if not os.path.isdir(app):
            print('warning: missing', rel, '; no container pre-seeded for it')
            continue
        info = os.path.join(app, 'Info.plist')
        bundle_id = fallback
        if os.path.exists(info):
            bundle_id = load(info).get('CFBundleIdentifier', fallback)
        else:
            print('warning: missing', os.path.join(rel, 'Info.plist'),
                  '; using known bundle id', fallback)
        if find_container(root, 'Data', bundle_id) is not None:
            print('ls-preseed: container already exists for', bundle_id)
            continue
        d = os.path.join(root, 'private/var/containers/Data', bundle_id)
        os.makedirs(d, exist_ok=True)
        os.chown(d, MOBILE, MOBILE)
        os.chmod(d, 0o755)
        save(os.path.join(d, '.com.apple.mobile_container_manager.metadata.plist'),
             {'MCMMetadataIdentifier': bundle_id}, MOBILE, MOBILE, 0o600)
        print('ls-preseed: container', os.path.relpath(d, root))


def saved_state(root):
    """Drop SpringBoard's UIKit saved-application state.

    SpringBoard restores this on launch with
    -[NSURL initFileURLWithPath:] on a path read out of the archive. In QEMU a
    half-written archive (we SIGKILL the guest) or one carrying a path that
    only exists on the phone makes that a nil URL and SpringBoard dies with
    NSInvalidArgumentException before it composites its root scene, which
    shows up as a black screen with only kernel console text. It recreates the
    archive on the next clean exit, so removing it is free.
    """
    base = os.path.join(root, 'private/var/mobile/Library/Saved Application State')
    for name in ('com.apple.springboard.savedState', 'com.apple.springboard.csstore'):
        path = os.path.join(base, name)
        if os.path.isdir(path):
            shutil.rmtree(path)
            print('saved state removed', os.path.relpath(path, root))


def main():
    args = [a for a in sys.argv[1:] if a != '--ls-preseed']
    ls_preseed_flag = len(args) != len(sys.argv[1:])
    if len(args) != 1 or not os.path.isdir(os.path.join(args[0], 'System/Library/xpc')):
        sys.exit(__doc__)
    root = args[0]
    launchd(root)
    containers(root)
    if ls_preseed_flag:
        ls_preseed(root)
    activation(root)
    audio(root)
    motion_usage(root)
    saved_state(root)
    reduce_motion(root)
    merge_pref(root, 'com.apple.migration', {
        'LastSystemVersion': BUILD,
        'DMUserDataDisposition': {'SyntheticDidUpgrade': False, 'buildVersion': BUILD}})
    merge_pref(root, 'com.apple.springboard', {
        'BKNoWatchdogs': True,
        'FBLaunchWatchdogExceptions': {'com.apple.purplebuddy': 100.0},
        'MCForceShowCloudConfigurationUI': False})
    merge_pref(root, 'com.apple.purplebuddy', {
        'SetupDone': True, 'SetupFinishedAllSteps': True, 'SetupVersion': 11,
        'daemonizeNeedsToRun': False})
    merge_pref(root, 'com.apple.purplebuddy.notbackedup', {
        k: False for k in ('ShouldRunDiagnosticsMiniBuddy', 'ShouldRunHSA2MiniBuddy',
                           'ShouldRunKeychainSyncMiniBuddy', 'ShouldRunMesaMiniBuddy',
                           'ShouldRunPaymentMiniBuddy', 'ShouldRunStandardMiniBuddy',
                           'SilentICDPUpgrade')})
    merge_pref(root, 'com.apple.managedconfiguration.notbackedup', {
        'LockdownActivationIndicatesCloudConfigurationAvailable': False})


if __name__ == '__main__':
    main()
