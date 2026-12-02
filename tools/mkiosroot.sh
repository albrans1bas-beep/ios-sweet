#!/bin/bash
# Build the SWEET iOS root: one case-sensitive HFS+ image holding an iOS OS
# root filesystem plus its cryptexes, for the userdata partition (rd=ufsroot0).
#
#   mkiosroot.sh OS.dmg SYSTEMOS.dmg APPOS.dmg OUT.img [SIZE]     (SIZE default 16G)
#
# The IPSW images are raw APFS with LZBITMAP-compressed files: they are read
# through apfs-fuse (decompressing), so the HFS+ copy is uncompressed. On a
# device /private/preboot is its own volume holding the cryptexes, which
# /System/Cryptexes/{OS,App} link to; here they live inside the one volume.
# Owners, modes, symlinks and hard links are preserved (rsync -aH as root).
#
# The volume is journaled (XNU replays the journal after a panic; Linux only
# mounts it read-write with -o force and leaves the journal empty). SWEET
# additions: /System/Library/Caches/com.apple.dyld hard-links the SystemOS
# cryptex shared cache (ignition_level=1 looks there), and
# /private/var/keybags/systembag.kb is the plain-plist system keybag that
# keybagd reads with /defaults/no-effaceable-storage (tools/mkadt.py).
set -euo pipefail

[[ $# -ge 4 ]] || { sed -n '2,12p' "$0"; exit 2; }
size=${5:-16G}
# Fail loud and early: a missing dmg used to die inside realpath naming no
# role, and a bad SIZE only died at truncate, after three mounts.
[[ $size =~ ^[0-9]+([KMGT]B?)?$ ]] || { echo "mkiosroot: bad size: $size (want like 16G)" >&2; exit 2; }
[[ -f $1 ]] || { echo "mkiosroot: OS image not found: $1" >&2; exit 2; }
[[ -f $2 ]] || { echo "mkiosroot: SystemOS image not found: $2" >&2; exit 2; }
[[ -f $3 ]] || { echo "mkiosroot: AppOS image not found: $3" >&2; exit 2; }
os=$(realpath "$1") sysos=$(realpath "$2") appos=$(realpath "$3") out=$4
# A block device (QEMU -drive) is formatted in place instead of a loop image.
on_device=0
if [[ -b $out ]]; then
	on_device=1
else
	[[ ! -e $out ]] || { echo "refusing to overwrite $out" >&2; exit 1; }
fi

work=$(mktemp -d)
mounts=()
cleanup() {
	local busy=0
	for m in "${mounts[@]}"; do
		if mountpoint -q "$m"; then
			sudo umount "$m" 2>/dev/null || true
		fi
		mountpoint -q "$m" && busy=1
	done
	# Never recurse into a directory that is still mounted (the root is writable).
	if [[ $busy == 0 ]]; then
		rm -f "$work"/*.dmg
		rmdir "$work"/* "$work" 2>/dev/null || true
	else
		echo "still mounted under $work: left in place" >&2
	fi
}
trap cleanup EXIT

# apfs-fuse splits its options on ',' (e.g. in iPhone10,3 paths): use links.
# Keep the .dmg name: apfs-fuse only parses UDIF images (the OS one is UDIF,
# the cryptexes are raw APFS) when the file name ends in .dmg.
apfs_mount() {
	ln -s "$1" "$work/$2.dmg"
	mkdir "$work/$2"
	# As root: a user's FUSE mount is unreadable to the root rsync below.
	sudo "$(command -v apfs-fuse)" "$work/$2.dmg" "$work/$2"
	mounts+=("$work/$2")
}
apfs_mount "$os" os
apfs_mount "$sysos" sysos
apfs_mount "$appos" appos

if ((on_device)); then
	mkfs.hfsplus -s -v iOSRoot "$out"
else
	truncate -s "$size" "$out"
	mkfs.hfsplus -s -v iOSRoot "$out"
fi
mkdir "$work/root"
if ((on_device)); then
	sudo mount -t hfsplus -o force "$out" "$work/root"
else
	sudo mount -t hfsplus -o loop,force "$out" "$work/root"
fi
mounts=("$work/root" "${mounts[@]}")

copy() {
	echo "copying $1 -> ${2#"$work/root"}"
	sudo mkdir -p "$2"
	sudo rsync -aH --numeric-ids "$1/" "$2/"
}
copy "$work/os/root" "$work/root"
copy "$work/sysos/root" "$work/root/private/preboot/Cryptexes/OS"
copy "$work/appos/root" "$work/root/private/preboot/Cryptexes/App"

# Shared cache where dyld looks at ignition level 1: hard links, no extra space.
dsc=private/preboot/Cryptexes/OS/System/Library/Caches/com.apple.dyld
sudo mkdir -p "$work/root/System/Library/Caches/com.apple.dyld"
for f in "$work/root/$dsc"/*; do
	sudo ln "$f" "$work/root/System/Library/Caches/com.apple.dyld/${f##*/}"
done

# dyld does not search the cryptexes at ignition level 1: hard-link every
# cryptex file that has no counterpart in the OS root (libobjc-trampolines,
# libffi-trampolines, libstdc++, ...) to its root path.
for c in OS App; do
	(cd "$work/root/private/preboot/Cryptexes/$c" && sudo find . ! -type d ! -path './System/Library/Caches/com.apple.dyld/*') |
	while IFS= read -r f; do
		f=${f#./}
		if ! sudo test -e "$work/root/$f" && ! sudo test -L "$work/root/$f"; then
			sudo mkdir -p "$work/root/$(dirname "$f")"
			src="$work/root/private/preboot/Cryptexes/$c/$f"
			# Linux hfsplus cannot hard-link symlinks: copy those.
			if sudo test -L "$src"; then sudo cp -P "$src" "$work/root/$f"; else sudo ln "$src" "$work/root/$f"; fi
			echo "linked $c:/$f"
		fi
	done
done

# DIAG: UIKit's bounding-path data, original vs the HFS+ copy (sizes/md5/mode).
for f in \
    System/Library/PrivateFrameworks/UIKitCore.framework/BoundingPathData.bundle/Assets.car \
    System/Library/PrivateFrameworks/UIKitCore.framework/BoundingPathData.bundle/BoundingPathData \
    System/Library/PrivateFrameworks/UIKitCore.framework/BoundingPathData.bundle/Info.plist \
    System/Library/PrivateFrameworks/UIKitCore.framework/BoundingPathData.bundle/_CodeSignature/CodeResources \
    System/Library/PrivateFrameworks/UIKitCore.framework/Artwork.bundle/Assets.car; do
    echo "DIAG $f"
    sudo md5sum "$work/os/root/$f" "$work/root/$f" 2>&1 || true
    sudo stat -c '%a %s %n' "$work/os/root/$f" "$work/root/$f" 2>&1 || true
    file "$work/root/$f" 2>/dev/null || true
done

# logd's log stores, normally made at restore: it checks owner _logd (272)
# and mode, plus a .migrated marker, else asks a helper and crashes
# ("BUG IN LIBTRACE: Failed to migrate directory").
db="$work/root/private/var/db"
sudo install -d -o 272 -g 272 -m 0751 "$db/diagnostics"
sudo install -d -o 272 -g 272 -m 0755 "$db/uuidtext" "$db/diagnostics/timesync"
for d in diagnostics uuidtext diagnostics/timesync; do
	sudo install -o 272 -g 272 -m 0644 /dev/null "$db/$d/.migrated"
done

# System keybag for the built-in AppleKeyStore (no passcode).
sudo install -d -m 0700 -o 0 -g 0 "$work/root/private/var/keybags"
printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
	'<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' \
	'<plist version="1.0"><dict><key>KeyBagKeys</key><data>U1dFRVQ=</data></dict></plist>' |
	sudo install -m 0600 -o 0 -g 0 /dev/stdin "$work/root/private/var/keybags/systembag.kb"

# First-boot LaunchServices seeding creates one data container per application
# bundle through a synchronous containermanagerd XPC; under TCG that runs at
# roughly one bundle per 7 seconds.  Keep the bundle set that SpringBoard needs
# for first boot and move the rest aside, so the seed scan (and therefore the
# long lsd startup) is short enough to observe the UI.  The full set can be
# restored by moving Applications.disabled entries back.
keep_apps=" Preferences.app Setup.app MobileSafari.app PosterBoard.app "
if sudo test -d "$work/root/Applications"; then
	sudo install -d "$work/root/Applications.disabled"
	for app in "$work/root/Applications"/*.app; do
		sudo test -e "$app" || continue
		case "$keep_apps" in
		*" ${app##*/} "*) continue ;;
		esac
		sudo mv "$app" "$work/root/Applications.disabled/"
	done
	echo "pruned applications; kept:"
	sudo ls "$work/root/Applications" | head -20
fi

# lsd's LaunchDaemon is demand-started by the first LaunchServices client in
# this userland (SpringBoard); its startup journal recovery then deadlocks
# with the queued blocking database fetch (lsd main thread waits in
# dispatch_sync while a worker waits for seeding, SpringBoard waits for lsd).
# Start it at boot so it seeds before any client asks, and drop the factory
# launchd job cache so the edited plist is read.
lsd_plist="$work/root/System/Library/LaunchDaemons/com.apple.lsd.plist"
if sudo test -f "$lsd_plist"; then
	sudo python3 - "$lsd_plist" <<'PY'
import plistlib, sys
p = sys.argv[1]
with open(p, 'rb') as f:
	d = plistlib.load(f)
print('lsd plist before:', d)
d['RunAtLoad'] = True
with open(p, 'wb') as f:
	plistlib.dump(d, f, fmt=plistlib.FMT_BINARY)
print('lsd plist after:', d)
PY
else
	echo "no lsd plist at $lsd_plist; candidates:"
	sudo find "$work/root" -name '*lsd*.plist' | head
fi
# containermanagerd is demand-started by SpringBoard's first container
# lookup, and that first lookup arrives while the daemon is still
# initializing: it answers nil, SpringBoard aborts on
# -[NSURL initFileURLWithPath:] and launchd relaunches it (the second
# instance finds the daemon ready and reaches the lock screen).  Start it
# at boot like lsd, in both the plist and the compiled launchd cache.
for cm_plist in "$work/root/System/Library/LaunchDaemons/"*containermanager*.plist; do
	sudo test -f "$cm_plist" || continue
	echo "containermanagerd plist: $cm_plist"
	sudo python3 - "$cm_plist" <<'PYEOF'
import plistlib, sys
p = sys.argv[1]
with open(p, 'rb') as f:
	d = plistlib.load(f)
print('containermanagerd plist before: RunAtLoad =', d.get('RunAtLoad'))
d['RunAtLoad'] = True
with open(p, 'wb') as f:
	plistlib.dump(d, f, fmt=plistlib.FMT_BINARY)
print('containermanagerd plist after: RunAtLoad =', d.get('RunAtLoad'))
PYEOF
done

# launchd takes its job set from the compiled cache, not the LaunchDaemons
# plists (launchd_cache_loader -> /System/Library/xpc/launchd.plist,
# "Using unsecure cache"). Mark lsd as a boot job there too, otherwise the
# per-daemon edit above is never read.
launchd_cache="$work/root/System/Library/xpc/launchd.plist"
if sudo test -f "$launchd_cache"; then
	sudo python3 - "$launchd_cache" <<'PY'
import plistlib, sys

def find(o):
	if isinstance(o, dict):
		if o.get('Label') == 'com.apple.lsd':
			return o
		for v in o.values():
			r = find(v)
			if r is not None:
				return r
	elif isinstance(o, list):
		for v in o:
			r = find(v)
			if r is not None:
				return r
	return None

p = sys.argv[1]
with open(p, 'rb') as f:
	d = plistlib.load(f)
def find_all(o, out, parent=None, pkey=None):
	if isinstance(o, dict):
		lbl = o.get('Label')
		if isinstance(lbl, str) and (lbl == 'com.apple.lsd' or 'containermanagerd' in lbl):
			out.append((parent, pkey, lbl))
		for k, v in o.items():
			find_all(v, out, o, k)
	elif isinstance(o, list):
		for i, v in enumerate(o):
			find_all(v, out, o, i)

jobs = []
find_all(d, jobs)
if not jobs:
	print('no lsd/containermanagerd job in compiled launchd cache')
	sys.exit(0)
for parent, key, lbl in jobs:
	print('priority job:', lbl, 'parent', type(parent).__name__,
	    'key', repr(key))

def set_ral(o):
	if isinstance(o, dict):
		lbl = o.get('Label')
		if isinstance(lbl, str) and (lbl == 'com.apple.lsd' or 'containermanagerd' in lbl):
			o['RunAtLoad'] = True
		for v in o.values():
			set_ral(v)
	elif isinstance(o, list):
		for v in o:
			set_ral(v)

set_ral(d)

# launchd execs the System daemons in cache-dict order and SpringBoard's
# container query races containermanagerd's init - move the priority jobs
# to the front of whatever dict holds them so they start (and finish
# initializing) before SpringBoard.
def reorder(o):
	if isinstance(o, dict):
		moves = []
		for k in list(o.keys()):
			v = o[k]
			if isinstance(v, dict):
				lbl = v.get('Label')
				if isinstance(lbl, str) and (lbl == 'com.apple.lsd' or 'containermanagerd' in lbl):
					moves.append(k)
		if moves:
			print('reordering dict of', len(o), 'jobs; moving first:', moves)
			for k in moves:
				v = o.pop(k)
				items = [(k, v)] + list(o.items())
				o.clear()
				o.update(items)
		for v in o.values():
			reorder(v)
	elif isinstance(o, list):
		for v in o:
			reorder(v)

reorder(d)

def show(o, depth=0):
	if isinstance(o, dict):
		n = 0
		for k, v in o.items():
			if isinstance(v, dict) and isinstance(v.get('Label'), str):
				print('cache order:', v['Label'])
				n += 1
			if n >= 8:
				return
		for v in o.values():
			show(v, depth + 1)
	elif isinstance(o, list):
		for v in o:
			show(v, depth + 1)

show(d)

with open(p, 'wb') as f:
	plistlib.dump(d, f, fmt=plistlib.FMT_BINARY)
print('compiled cache written')
PY
if [ "${SWEET_SKIP_PROBE:-0}" != "1" ]; then
# Guest-side MobileGestalt probe: a compiled Mach-O (see tools/mgprobe.c) run
# by a hijacked boot task. The image has no shell, launchctl or plutil, so the
# old mgprobe.sh could never execute. CI builds the helper on the macOS runner
# and rootfs.yml stages it as tools/mgprobe before this script runs.
mgprobe_bin="$(dirname "$0")/mgprobe"
[[ -f $mgprobe_bin ]] || { echo "no compiled mgprobe at $mgprobe_bin" >&2; exit 1; }
sudo mkdir -p "$work/root/usr/local/bin" "$work/root/private/var/log"
# The probe job runs as mobile (user/501); make sure it can write its log.
sudo install -d -o 501 -g 501 -m 0755 "$work/root/private/var/mobile/Library/Caches"

# Pre-create the gestalt SystemGroup container.  It is NEVER created at
# runtime (every probe run: lstat -> No such file), and when it is missing
# every MobileGestalt cache write blocks - the whole SpringBoard -> lsd ->
# MGCopyAnswer chain sits in a ~19 minute wait even in a clean image with
# no helper reachable.  The other identifier-named SystemGroup containers
# (systemgroup.com.apple.lsd.iconscache, ...) exist with exactly this
# layout, so mirror it: metadata plist + Library/Caches owned by mobile.
GESTROOT="$work/root/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache"
sudo install -d -o 501 -g 501 -m 0755 "$GESTROOT/Library/Caches"
sudo install -d -o 0 -g 0 -m 0755 "$GESTROOT"
sudo python3 - "$GESTROOT/.com.apple.mobile_container_manager.metadata.plist" <<'PYMCM'
import plistlib, sys, uuid
plist = {
    'MCMMetadataIdentifier': 'systemgroup.com.apple.mobilegestaltcache',
    'MCMMetadataContentClass': 'SystemGroup',
    'MCMMetadataUUID': str(uuid.uuid4()).upper(),
}
with open(sys.argv[1], 'wb') as f:
    plistlib.dump(plist, f, fmt=plistlib.FMT_BINARY)
print('gestalt container metadata written')
PYMCM
# Pre-create the app DATA containers for the apps kept above.  A launch on
# this userland goes SpringBoard -> xpcproxy -> the app, and xpcproxy dies
# before the exec when the bundle's data container is absent, so every tap
# produced "exec xpcproxy" and nothing else.  containermanagerd would create
# them on demand through the same blocked XPC path as the gestalt helper, so
# mirror the containers Apple already ships in this image (for example the
# mobileactivationd one): same metadata schema, identifier swapped.
if [ "${SWEET_APP_CONTAINERS:-1}" = 1 ]; then
sudo python3 - "$work/root" <<'PYAPP'
import glob, os, plistlib, sys, uuid

root = sys.argv[1]
META = '.com.apple.mobile_container_manager.metadata.plist'
base = os.path.join(root, 'private/var/containers')
os.makedirs(os.path.join(base, 'Bundle', 'Application'), exist_ok=True)
os.chmod(os.path.join(base, 'Bundle', 'Application'), 0o755)

# The schema: take whatever the image's own Apple containers use.
template = None
for kind in ('Data', 'Data/System', 'Shared/SystemGroup'):
    for meta in glob.glob(os.path.join(base, kind, '*', META)):
        try:
            d = plistlib.load(open(meta, 'rb'))
        except Exception:
            continue
        if d.get('MCMMetadataIdentifier'):
            template = d
            print('container metadata template:', meta)
            print('  keys:', sorted(template))
            break
    if template:
        break

apps = {
    'com.apple.Preferences': 'Preferences.app',
    'com.apple.mobilesafari': 'MobileSafari.app',
    'com.apple.purplebuddy': 'Setup.app',
    'com.apple.PosterBoard': 'PosterBoard.app',
}
made = 0
for ident, bundle in apps.items():
    if not os.path.isdir(os.path.join(root, 'Applications', bundle)):
        print('skip (not in image):', bundle)
        continue
    uid = str(uuid.uuid4()).upper()
    d = os.path.join(base, 'Data', 'Application', uid)
    os.makedirs(os.path.join(d, 'Documents'), exist_ok=True)
    os.makedirs(os.path.join(d, 'Library', 'Caches'), exist_ok=True)
    os.makedirs(os.path.join(d, 'tmp'), exist_ok=True)
    meta = dict(template) if template else {
        'MCMMetadataContentClass': 'Data',
        'MCMMetadataVersion': 1,
    }
    meta['MCMMetadataIdentifier'] = ident
    meta['MCMMetadataUUID'] = uid
    if 'MCMMetadataContentClass' not in meta:
        meta['MCMMetadataContentClass'] = 'Data'
    info = meta.get('MCMMetadataInfo')
    if isinstance(info, dict):
        info = dict(info)
        info.pop('MCMMetadataInfoIdentifier', None)
        meta['MCMMetadataInfo'] = info
    with open(os.path.join(d, META), 'wb') as f:
        plistlib.dump(meta, f, fmt=plistlib.FMT_BINARY)
    for dirpath, dirnames, filenames in os.walk(d):
        os.chown(dirpath, 501, 501)
        os.chmod(dirpath, 0o755)
        for fn in filenames:
            os.chown(os.path.join(dirpath, fn), 501, 501)
    print('app data container:', ident, uid, 'from', bundle)
    made += 1
print('app data containers created:', made)
PYAPP
fi

sudo install -m 755 "$mgprobe_bin" "$work/root/usr/local/bin/mgprobe"

# Pre-seed the client-side gestalt cache.  On a real device
# /private/var/preferences/com.apple.MobileGestalt.plist holds a CacheExtra
# dict that MGCopyAnswer consults BEFORE asking the helper; our image has
# neither the file nor the helper's SystemGroup container (the probe
# confirmed both missing), and SpringBoard's -[ISDefaults init] blocks
# ~19 minutes in libMobileGestalt waiting on the helper round trip.
# CacheExtra-only plists are what jailbreak device spoofers write, so a
# minimal one is a known-good shape; if MobileGestalt rejects it, nothing
# changes (it falls back to today's behaviour).
sudo install -d -o 501 -g 501 -m 0755 "$work/root/private/var/preferences"
sudo python3 - "$work/root/private/var/preferences/com.apple.MobileGestalt.plist" <<'PYMG'
import plistlib, sys
extra = {
    # d22ap (iPhone X) facts; scale/size must match the panel we report
    'ProductType': 'iPhone10,3',
    'HardwareModel': 'D22AP',
    'ModelNumber': 'MQA82LL/A',
    'RegionCode': 'LL/A',
    'MainScreenScale': 3,
    'MainScreenWidth': 1125,
    'MainScreenHeight': 2436,
    'MainScreenWidthPoints': 375,
    'MainScreenHeightPoints': 812,
    'MainScreenPPI': 458,
    'ArtworkDevice1ProductDescription': 'D22AP',
    'ArtworkDevice2ProductDescription': 'D22AP',
    'DeviceColor': '1',
    'DeviceEnclosureColor': '1',
    'UserAssignedDeviceName': 'iPhone',
    'DeviceClass': 'iPhone',
    'DeviceName': 'iPhone X',
    'CPUArchitecture': 'arm64e',
    'ChipID': 24576,          # 0x6000 = A11
    'BoardId': 6,
    'BatterySerialNumber': 'SWEET0001',
    'MobileEquipmentIdentifier': '3532871100000000',
    'SerialNumber': 'SWEET0000000001',
    'UniqueDeviceID': '0000000000000000000000000000000000000001',
    'UniqueChipID': 0,
}
plist = {'CacheExtra': extra, 'CacheVersion': 1}
with open(sys.argv[1], 'wb') as f:
    plistlib.dump(plist, f, fmt=plistlib.FMT_BINARY)
print('gestalt CacheExtra seeded:', len(extra), 'keys')
PYMG

# Repurpose exactly ONE job - the demoted demo-store job - to run the probe.
# An earlier attempt matched boot-task jobs by substring ('restore',
# 'obliterat', 'demo') and hijacked ~12 unrelated framework binaries without
# any evidence it started containermanagerd earlier, so those edits are gone.
# The compiled cache is what launchd reads; match the exact plist-path key.
sudo python3 - "$launchd_cache" <<'PYEOF2'
import plistlib, sys

p = sys.argv[1]
key = '/System/Library/LaunchDaemons/com.apple.mobilestoredemod.plist'
with open(p, 'rb') as f:
	d = plistlib.load(f)

# The demoted demo-store job is free to use: point it at the guest-side
# MobileGestalt probe instead (it runs early, the script sleeps first).
# Only the exact cache key is eligible - no substring recursion - and a
# missing key fails the build, so a silent no-probe image is impossible.
found = 0

def probe(o):
	global found
	if isinstance(o, dict):
		for k, v in list(o.items()):
			if k == key and isinstance(v, dict):
				v['ProgramArguments'] = ['/usr/local/bin/mgprobe']
				v.pop('MachServices', None)
				v['RunAtLoad'] = True
				found += 1
				print('probe job set:', k)
			else:
				probe(v)
	elif isinstance(o, list):
		for v in o:
			probe(v)

probe(d)
if found != 1:
	sys.exit('expected exactly one probe job (%s), found %d' % (key, found))

# MobileGestaltHelper experiment: the helper sits idle in its run loop
# (CFRunLoopRun -> mach_msg, symbolicated) while every client that asks it a
# question blocks forever, and the cascade is SpringBoard -> lsd ->
# MGCopyAnswer -> helper.  The job is an unusual cross-user demand start
# (UserName: mobile inside a SYSTEM-domain daemon), which is exactly where
# launchd's port check-in/transfer can fail silently in this port.  Run it
# as root instead and see whether clients unblock.
mgkey = '/System/Library/LaunchDaemons/com.apple.mobilegestalt.xpc.plist'
mgfound = 0

def mgjob(o):
	global mgfound
	if isinstance(o, dict):
		for k, v in list(o.items()):
			if k == mgkey and isinstance(v, dict):
				print('mobilegestalt job: UserName', v.get('UserName'),
				      'MachServices', v.get('MachServices'))
				# Leave the job alone: unregistering MachServices did NOT
				# stop MG from blocking (run 46290821893 still hung on
				# DeviceColor and the panel never woke), so the fix is the
				# libMobileGestalt waiter stub patched into the dyld cache
				# by rootfs.yml instead.  Printed for the record only.
				mgfound += 1
			else:
				mgjob(v)
	elif isinstance(o, list):
		for v in o:
			mgjob(v)

mgjob(d)
print('mobilegestalt jobs unregistered:', mgfound)
# Second probe in the SYSTEM domain (root, no UserName): compares what the
# system bootstrap namespace can see (cfprefsd vs the gestalt service).
# The mobile-domain probe cannot even see cfprefsd, which points at the
# gestalt job's MachServices port being registered in the wrong namespace.
syskey = '/System/Library/LaunchDaemons/com.apple.mobilestoredemodhelper.plist'
sysfound = 0

def sysprobe(o):
	global sysfound
	if isinstance(o, dict):
		for k, v in list(o.items()):
			if k == syskey and isinstance(v, dict):
				v['ProgramArguments'] = ['/usr/local/bin/mgprobe', '--system']
				v.pop('MachServices', None)
				v['RunAtLoad'] = True
				v.pop('UserName', None)
				sysfound += 1
				print('system probe job set:', k)
			else:
				sysprobe(v)
	elif isinstance(o, list):
		for v in o:
			sysprobe(v)

sysprobe(d)
if sysfound != 1:
	sys.exit('expected exactly one system probe job (%s), found %d' % (syskey, sysfound))
with open(p, 'wb') as f:
	plistlib.dump(d, f, fmt=plistlib.FMT_BINARY)
print('compiled cache with mgprobe job written')

PYEOF2
fi
else
	echo "no compiled launchd cache at $launchd_cache"
fi

sudo find "$work/root/private/var/db" -maxdepth 2 -iname '*launchd*' -print 2>/dev/null || true
sudo rm -rf "$work/root/private/var/db/com.apple.xpc.launchd" \
	"$work/root/private/var/db/launchd.db"

df -h "$work/root"
sudo umount "$work/root"
# Linux hfsplus decomposes some non-ASCII names (localized Shortcuts examples)
# differently from Apple's tables; let fsck_hfs rewrite them, then verify.
fsck.hfsplus -f -y "$out" | grep -v 'Illegal name' || true
fsck.hfsplus -f -n "$out"
