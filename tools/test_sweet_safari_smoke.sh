#!/usr/bin/env bash
# Replay the workflow's input scheduling without starting QEMU.
set -eu
workflow=$(cd "$(dirname "$0")/.." && pwd)/.github/workflows/rootfs.yml
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
mkdir qemu-out
echo 'tcp:127.0.0.1:4444' > qemu-out/mon.txt
export GITHUB_ENV="$tmp/env"

sleep() { echo "$1" >> sleeps; }
timeout() { shift; "$@"; }
bash() { echo "$*" >> calls; }
python3() {
    if [[ $1 == -c ]]; then command python3 "$@"; else echo "$*" >> calls; fi
}

replay() {
    SMOKE_SECS=$1
    smoke_start=$SECONDS
    : > sleeps
    : > calls
    sed -n '/^          MON=""$/,/^          # W8 rung 2/{p;}' "$workflow" |
        sed -e 's/${{ inputs.secs }}/'"$1"'/g' -e 's/${{ inputs.net }}/'"$2"'/g' > drive.sh
    source drive.sh
    grep -E 'sweet-(input|keys|shot)\.py' calls | grep -v 'tap 172 875' > safari || true
}

cat > expected <<'EOF'
tools/sweet-input.py --mon tcp:127.0.0.1:4444 --outdir qemu-out home
tools/sweet-input.py --mon tcp:127.0.0.1:4444 --outdir qemu-out tap 562 2265
tools/sweet-input.py --mon tcp:127.0.0.1:4444 --outdir qemu-out tap 562 2320
tools/sweet-keys.py --mon tcp:127.0.0.1:4444 --outdir qemu-out cmd+l
tools/sweet-keys.py --mon tcp:127.0.0.1:4444 --outdir qemu-out --type example.com
tools/sweet-keys.py --mon tcp:127.0.0.1:4444 --outdir qemu-out ret
tools/sweet-shot.py --mon tcp:127.0.0.1:4444 --out qemu-out/safari.png
EOF
replay 1800 virtio
diff -u expected safari
grep -qx 90 sleeps
grep -q 'sweet-wait-guest.sh' calls
[[ ! -s "$GITHUB_ENV" ]]
replay 2400 virtio
diff -u expected safari
grep -qx 90 sleeps
grep -q 'SNAPSHOT_TAKEN=1' "$GITHUB_ENV"
grep -q 'sweet-metrics.py .*scroll-fps' calls
for net in usb none; do
    replay 2400 "$net"
    [[ ! -s safari ]]
    grep -q -- '--deadline 2400' calls
done
replay 1800 usb
[[ ! -s calls ]]
replay 120 virtio
[[ ! -s calls ]]
echo 'PASS: default and long virtio navigation, short USB and insufficient-time controls'
