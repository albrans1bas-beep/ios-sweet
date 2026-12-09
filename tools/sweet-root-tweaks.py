#!/usr/bin/env python3
"""Apply the SWEET bring-up changes to an iOS root made by tools/mkiosroot.sh.

  sudo sweet-root-tweaks.py [--ls-preseed] [--install-bridge]
      [--bridge-binary PATH] [--resolv-conf]
      [--pin-host HOST=IP[,IP]] MOUNTED_ROOT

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
  bridge          W8 rung 2 (PLAN-V2 docs/GUEST-BRIDGE.md checklist item 4,
                  opt-in with --install-bridge): install the compiled
                  tools/sweetbridge helper at /usr/local/bin/sweetbridge
                  (0755, root) plus a LaunchDaemon plist
                  /Library/LaunchDaemons/com.sweet.bridge.plist and the
                  matching entry in the compiled launchd cache
                  (System/Library/xpc/launchd.plist, keyed by the exact
                  plist path, the way mkiosroot.sh keys the mgprobe
                  jobs). RunAtLoad only, no KeepAlive: the helper
                  retries its device open internally (sleep 5, reopen)
                  instead of exiting, so a launchd respawn storm is the
                  thing to avoid, not the thing to ask for. The binary
                  comes from --bridge-binary PATH (default: tools/
                  sweetbridge next to this script, staged by CI the way
                  tools/mgprobe is); a missing binary or a cache with no
                  LaunchDaemons parent fails the run instead of shipping
                  an image whose bridge job never runs. Unproven in a
                  booted guest — the virtio-console /dev node is still
                  unknown and the helper's Apple-only code is uncompiled.
  resolv-conf     W2 virtio-net (opt-in with --resolv-conf): write
                  /etc/resolv.conf with `nameserver 10.0.2.3`, QEMU user
                  NAT's DNS. The guest bring-up has no DHCP-learned resolver
                  yet, so the virtio-net interface needs one before a real URL
                  fetch can work. Off by default; rootfs.yml passes it only
                  for net=virtio. Unproven in a booted guest.
  pin-host        W2 virtio-net (opt-in with --pin-host HOST=IP[,IP],
                  repeatable): give /etc/hosts a marked block so the name
                  resolves without configd DNS. iOS resolves through
                  mDNSResponder, which reads /etc/hosts as LocalOnly
                  records; /etc/resolv.conf is not consulted on iOS. The
                  connection still goes to the real address, so the fetch
                  is real even while configd has no DNS server for vnet0.
                  Existing hosts lines are kept, the block is replaced on a
                  re-run, and a bad host/IP or missing /etc fails loudly.
"""
import glob, ipaddress, os, plistlib, re, shutil, sys

BUILD, VERSION = '20H392', '16.7.16'
MOBILE = 501
RESOLV_CONF = 'nameserver 10.0.2.3\n'
HOSTS_BEGIN = '# BEGIN SWEET pinned hosts (issue #5)'
HOSTS_END = '# END SWEET pinned hosts'

# The four apps mkiosroot.sh keeps for first boot (docs/LS-PRESEED.md):
# (app directory in the image, known CFBundleIdentifier fallback).
KEPT_APPS = [
    ('Applications/Preferences.app', 'com.apple.Preferences'),
    ('Applications/Setup.app', 'com.apple.purplebuddy'),
    ('Applications/MobileSafari.app', 'com.apple.mobilesafari'),
    ('Applications/PosterBoard.app', 'com.apple.PosterBoard'),
]

# W8 rung 2 guest bridge (docs/GUEST-BRIDGE.md checklist item 4).
BRIDGE_LABEL = 'com.sweet.bridge'
BRIDGE_BIN_REL = 'usr/local/bin/sweetbridge'
BRIDGE_PLIST_REL = 'Library/LaunchDaemons/com.sweet.bridge.plist'
BRIDGE_CACHE_KEY = '/Library/LaunchDaemons/com.sweet.bridge.plist'

# W2 virtio-net bring-up (issue #5): the driver only attaches the link,
# so a LaunchDaemon sets the slirp address and default route at boot.
VNET_LABEL = 'com.sweet.vnet'
VNET_BIN_REL = 'usr/local/bin/sweet-vnet-up'
VNET_PLIST_REL = 'Library/LaunchDaemons/com.sweet.vnet.plist'
VNET_CACHE_KEY = '/Library/LaunchDaemons/com.sweet.vnet.plist'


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


def find_daemons_parent(obj):
    """Find the dict in the compiled launchd cache that holds the
    LaunchDaemons jobs keyed by plist path (the dict that contains a
    '/System/Library/LaunchDaemons/...' key whose value is a job dict
    with a Label, the shape mkiosroot.sh matches for the mgprobe jobs).
    Returns that dict, or None. The nesting is not assumed: the cache
    is searched recursively, the way the mgprobe edit does."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if (isinstance(k, str) and k.startswith('/System/Library/LaunchDaemons/')
                    and isinstance(v, dict) and isinstance(v.get('Label'), str)):
                return obj
        for v in obj.values():
            found = find_daemons_parent(v)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = find_daemons_parent(v)
            if found is not None:
                return found
    return None


def install_bridge(root, binary=None):
    """W8 rung 2, docs/GUEST-BRIDGE.md checklist item 4 (opt-in,
    --install-bridge only).

    Installs the compiled sweetbridge helper plus its launchd job, so
    `sweetctl launch` / `install` can reach the guest without driving
    the touchscreen:

      * binary -> /usr/local/bin/sweetbridge, root:root 0755
        (default source: tools/sweetbridge next to this script, staged
        by CI the way tools/mgprobe is; --bridge-binary overrides it).
      * LaunchDaemon plist -> /Library/LaunchDaemons/
        com.sweet.bridge.plist, root:root 0644, RunAtLoad, no
        KeepAlive (the helper retries its device open internally).
      * the same job, keyed by its exact plist path, inserted into
        the compiled launchd cache (System/Library/xpc/launchd.plist)
        — launchd reads its job set from the cache, not the plists,
        so a plist without a cache entry would never run (the lsd /
        containermanagerd lesson in mkiosroot.sh).

    Fails loudly instead of shipping a half-installed bridge: a
    missing binary, a missing cache file, or a cache with no
    LaunchDaemons parent all exit non-zero before anything is
    written. Idempotent: re-running replaces the binary and updates
    the one cache entry in place, never duplicating it.

    Still unproven in a booted guest: the virtio-console /dev node
    is unknown, the helper's Apple-only code is uncompiled, and
    whether launchd picks up a /Library/LaunchDaemons job from the
    cache is untested. If the job does not start, the fallback is
    the mgprobe pattern — repurpose one free existing job instead of
    adding a new cache entry.
    """
    if binary is None:
        binary = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              'sweetbridge')
    if not os.path.isfile(binary):
        print(f'error: no compiled sweetbridge at {binary}; build '
              'tools/sweetbridge.c on the macOS runner and stage it as '
              'tools/sweetbridge first', file=sys.stderr)
        sys.exit(1)
    cache_path = os.path.join(root, 'System/Library/xpc/launchd.plist')
    if not os.path.isfile(cache_path):
        print(f'error: no compiled launchd cache at {cache_path}; the '
              'bridge job has nowhere to go', file=sys.stderr)
        sys.exit(1)
    job = {'Label': BRIDGE_LABEL,
           'ProgramArguments': ['/' + BRIDGE_BIN_REL],
           'RunAtLoad': True}
    cache = load(cache_path)
    parent = find_daemons_parent(cache)
    if parent is None:
        print('error: no LaunchDaemons parent dict in the compiled '
              'launchd cache; refusing to guess where the bridge job '
              'belongs', file=sys.stderr)
        sys.exit(1)
    bin_dst = os.path.join(root, BRIDGE_BIN_REL)
    os.makedirs(os.path.dirname(bin_dst), exist_ok=True)
    shutil.copyfile(binary, bin_dst)
    os.chown(bin_dst, 0, 0)
    os.chmod(bin_dst, 0o755)
    print('bridge binary', os.path.relpath(bin_dst, root))
    plist_dst = os.path.join(root, BRIDGE_PLIST_REL)
    os.makedirs(os.path.dirname(plist_dst), exist_ok=True)
    save(plist_dst, dict(job), 0, 0, 0o644)
    print('bridge plist', os.path.relpath(plist_dst, root))
    parent[BRIDGE_CACHE_KEY] = dict(job)
    st = os.stat(cache_path)
    save(cache_path, cache, st.st_uid, st.st_gid, st.st_mode & 0o7777)
    print('bridge job in compiled cache:', BRIDGE_CACHE_KEY)


def resolv_conf(root):
    """W2 virtio-net (opt-in, --resolv-conf only): give the guest a resolver.

    QEMU's user NAT answers DNS on 10.0.2.3, but the bring-up has no
    DHCP-learned resolver yet, so a URL fetch can fail at name resolution
    even when the virtio-net interface is up. This writes the one-line
    resolver the virtio path needs:

        nameserver 10.0.2.3

    /etc is a symlink to private/etc on iOS; os.path.isdir follows it, and
    the open below follows it too, so the file lands in the mounted root
    either way. Off by default: only rootfs.yml's net=virtio choice passes
    the flag. Fails loudly, before shipping a half-configured image, when
    /etc is missing or the file cannot be written. Idempotent: the content
    is replaced, not appended. Unproven in a booted guest.
    """
    etc = os.path.join(root, 'etc')
    if not os.path.isdir(etc):
        print(f'error: no /etc directory at {etc}; cannot write '
              'resolv.conf', file=sys.stderr)
        sys.exit(1)
    path = os.path.join(etc, 'resolv.conf')
    try:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(RESOLV_CONF)
        os.chown(path, 0, 0)
        os.chmod(path, 0o644)
    except OSError as e:
        print(f'error: could not write {path}: {e}', file=sys.stderr)
        sys.exit(1)
    print('resolv.conf', os.path.relpath(path, root))


def parse_pin_hosts(values):
    """Validate --pin-host HOST=IP[,IP] values into [(host, [ip, ...])]."""
    entries = []
    for value in values:
        if '=' not in value:
            print(f'error: --pin-host needs HOST=IP[,IP], got {value!r}',
                  file=sys.stderr)
            sys.exit(1)
        host, ips = value.split('=', 1)
        host = host.strip()
        ip_list = [ip.strip() for ip in ips.split(',') if ip.strip()]
        labels = host.split('.')
        ok_host = (0 < len(host) <= 253 and all(
            0 < len(label) <= 63
            and label[0] != '-' and label[-1] != '-'
            and re.fullmatch(r'[A-Za-z0-9-]+', label)
            for label in labels))
        if not ok_host or not ip_list:
            print(f'error: --pin-host needs a valid host name and at least '
                  f'one IP, got {value!r}', file=sys.stderr)
            sys.exit(1)
        for ip in ip_list:
            raw = ip
            try:
                ipaddress.ip_address(raw)
            except ValueError:
                raw = None
            if raw is None or '%' in raw or any(ord(ch) > 127 for ch in raw):
                print(f'error: --pin-host {host} has an invalid IP: {ip!r}',
                      file=sys.stderr)
                sys.exit(1)
        entries.append((host, ip_list))
    return entries


def pin_hosts(root, entries):
    """W2 virtio-net (opt-in, --pin-host only): static name resolution.

    iOS resolves names through mDNSResponder, which reads /etc/hosts as
    LocalOnly records; configd, not /etc/resolv.conf, supplies unicast DNS.
    Until configd has a DNS server for vnet0, pin the URL's name here so a
    fetch can be real (the connection still goes to the pinned address).

    The lines live in a marked block. Bytes outside the block are copied
    verbatim - no UTF-8 decode, no line-ending rewrite, no dropping of a
    guest entry - and an incomplete or duplicated marker pair is refused
    without touching the file (#116, #117). /etc is a symlink to private/etc
    on iOS; os.path.isdir and the open below follow it. Fails loudly on a
    missing /etc or an unwritable hosts file. Idempotent. Unproven in a
    booted guest.
    """
    etc = os.path.join(root, 'etc')
    if not os.path.isdir(etc):
        print(f'error: no /etc directory at {etc}; cannot write hosts',
              file=sys.stderr)
        sys.exit(1)
    path = os.path.join(etc, 'hosts')
    old = b''
    if os.path.isfile(path):
        try:
            with open(path, 'rb') as f:
                old = f.read()
        except OSError as e:
            print(f'error: could not read {path}: {e}', file=sys.stderr)
            sys.exit(1)

    begin, end = HOSTS_BEGIN.encode(), HOSTS_END.encode()
    lines = old.split(b'\n')
    begins = [i for i, line in enumerate(lines) if line.strip() == begin]
    ends = [i for i, line in enumerate(lines) if line.strip() == end]
    if len(begins) != len(ends) or len(begins) > 1 or (
            begins and begins[0] > ends[0]):
        print(f'error: {path} has an incomplete or duplicated SWEET pin '
              'block; refusing to rewrite it (fix the markers by hand)',
              file=sys.stderr)
        sys.exit(1)

    crlf = b'\r\n' in old
    block = []
    for text in [HOSTS_BEGIN] + [
            f'{ip} {host}' for host, ips in entries for ip in ips
    ] + [HOSTS_END]:
        block.append(text.encode('ascii') + (b'\r' if crlf else b''))
    if begins:
        new_lines = lines[:begins[0]] + block + lines[ends[0] + 1:]
    elif lines[-1] == b'':
        new_lines = lines[:-1] + block + [b'']
    else:
        new_lines = lines + block + [b'']
    try:
        with open(path, 'wb') as f:
            f.write(b'\n'.join(new_lines))
        os.chown(path, 0, 0)
        os.chmod(path, 0o644)
    except OSError as e:
        print(f'error: could not write {path}: {e}', file=sys.stderr)
        sys.exit(1)
    print('hosts', os.path.relpath(path, root))


def vnet_up(root, binary=None):
    """W2 virtio-net (opt-in, --install-vnet-up only): address the link.

    The kernel driver attaches `vnet0` and marks it up, but it does not
    own an IPv4 address and iOS has no DHCP client for a raw KPI ifnet.
    The staged image also has no ifconfig/route, so the bring-up is a
    small ioctl helper (tools/sweet-vnet-up.c, built by xnu.yml):

        vnet0 inet 10.0.2.15/24 up; default route via 10.0.2.2

    Installs /usr/local/bin/sweet-vnet-up (root:root 0755, source
    --vnet-up-binary or tools/sweet-vnet-up next to this script) and
    /Library/LaunchDaemons/com.sweet.vnet.plist (0644, RunAtLoad), and
    inserts the job into the compiled launchd cache by its exact plist
    path - launchd reads its job set from the cache, not the plists
    (the same rule the bridge install documents). Fails before writing
    anything when the binary or the cache is missing, or the cache has
    no LaunchDaemons parent, so a half-configured image cannot ship.
    Idempotent: the binary and the one cache entry are replaced, not
    duplicated. Unproven in a booted guest.
    """
    if binary is None:
        binary = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              'sweet-vnet-up')
    if not os.path.isfile(binary):
        print(f'error: no compiled sweet-vnet-up at {binary}; build '
              'tools/sweet-vnet-up.c on the macOS runner and stage it as '
              'tools/sweet-vnet-up first', file=sys.stderr)
        sys.exit(1)
    cache_path = os.path.join(root, 'System/Library/xpc/launchd.plist')
    if not os.path.isfile(cache_path):
        print(f'error: no compiled launchd cache at {cache_path}; the '
              'vnet job has nowhere to go', file=sys.stderr)
        sys.exit(1)
    cache = load(cache_path)
    parent = find_daemons_parent(cache)
    if parent is None:
        print('error: no LaunchDaemons parent dict in the compiled '
              'launchd cache; refusing to guess where the vnet job '
              'belongs', file=sys.stderr)
        sys.exit(1)
    bin_dst = os.path.join(root, VNET_BIN_REL)
    os.makedirs(os.path.dirname(bin_dst), exist_ok=True)
    shutil.copyfile(binary, bin_dst)
    os.chown(bin_dst, 0, 0)
    os.chmod(bin_dst, 0o755)
    print('vnet binary', os.path.relpath(bin_dst, root))
    job = {'Label': VNET_LABEL,
           'ProgramArguments': ['/' + VNET_BIN_REL],
           'RunAtLoad': True}
    plist_dst = os.path.join(root, VNET_PLIST_REL)
    os.makedirs(os.path.dirname(plist_dst), exist_ok=True)
    save(plist_dst, dict(job), 0, 0, 0o644)
    print('vnet plist', os.path.relpath(plist_dst, root))
    parent[VNET_CACHE_KEY] = dict(job)
    st = os.stat(cache_path)
    save(cache_path, cache, st.st_uid, st.st_gid, st.st_mode & 0o7777)
    print('vnet job in compiled cache:', VNET_CACHE_KEY)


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
    argv = sys.argv[1:]
    ls_preseed_flag = '--ls-preseed' in argv
    install_bridge_flag = '--install-bridge' in argv
    resolv_conf_flag = '--resolv-conf' in argv
    install_vnet_up_flag = '--install-vnet-up' in argv
    pin_host_values = []
    bridge_binary = None
    vnet_up_binary = None
    args = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ('--ls-preseed', '--install-bridge', '--resolv-conf',
                 '--install-vnet-up'):
            i += 1
        elif a == '--pin-host' and i + 1 < len(argv):
            pin_host_values.append(argv[i + 1])
            i += 2
        elif a.startswith('--pin-host='):
            pin_host_values.append(a.split('=', 1)[1])
            i += 1
        elif a == '--bridge-binary' and i + 1 < len(argv):
            bridge_binary = argv[i + 1]
            i += 2
        elif a.startswith('--bridge-binary='):
            bridge_binary = a.split('=', 1)[1]
            i += 1
        elif a == '--vnet-up-binary' and i + 1 < len(argv):
            vnet_up_binary = argv[i + 1]
            i += 2
        elif a.startswith('--vnet-up-binary='):
            vnet_up_binary = a.split('=', 1)[1]
            i += 1
        else:
            args.append(a)
            i += 1
    if len(args) != 1 or not os.path.isdir(os.path.join(args[0], 'System/Library/xpc')):
        sys.exit(__doc__)
    root = args[0]
    # Validate every pin before the first filesystem write: a typo must not
    # leave a half-tweaked mounted image (#121).
    pin_entries = parse_pin_hosts(pin_host_values) if pin_host_values else []
    launchd(root)
    containers(root)
    if ls_preseed_flag:
        ls_preseed(root)
    if install_bridge_flag:
        install_bridge(root, bridge_binary)
    if resolv_conf_flag:
        resolv_conf(root)
    if pin_entries:
        pin_hosts(root, pin_entries)
    if install_vnet_up_flag:
        vnet_up(root, vnet_up_binary)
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
        'MCForceShowCloudConfigurationUI': False,
        # Keep the panel awake by disabling idle sleep/dim, not by setting
        # SBDeviceLockBlocked: that key is SpringBoard's lockout *state*, so
        # True put every CI boot on the "iPhone Unavailable" screen where
        # no key or tap can reach an app (runs 47621812614/47634272986).
        # These are the documented SpringBoardFoundation defaults (#5).
        'SBDeviceLockBlocked': False,
        'SBDeviceLockFailedAttempts': 0,
        'SBDeviceLockBlockTimeIntervalSinceReferenceDate': 0,
        'SBAutoLockTime': 0,
        'SBDontLockEver': True,
        'SBDisableIdleSleep': True,
        'SBDisableAutoDim': True,
        'SBDontDimOrLockOnAC': True,
        'SBDisableAttentionAwareness': True,
        'SBSupportTapToWake': True})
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
