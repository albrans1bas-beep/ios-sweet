#!/usr/bin/env bash
# Probe the executable that will run the rootfs smoke.
set -eu
qemu=${1:?missing QEMU executable}
case "${QEMU_DISPLAY:?}" in
    none) exit 0 ;;
    egl-headless|gtk|sdl) ;;
    *) echo "::error::unknown display '$QEMU_DISPLAY'"; exit 1 ;;
esac

backends=$("$qemu" -display help)
if ! grep -Fxq -- "$QEMU_DISPLAY" <<< "$backends"; then
    printf "::error::%s has no '%s' display backend\n%s\n" "$qemu" "$QEMU_DISPLAY" "$backends" >&2
    exit 1
fi
