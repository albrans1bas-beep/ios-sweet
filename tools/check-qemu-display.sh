#!/usr/bin/env bash
# Check the same emulator selected by the rootfs launcher before fetching inputs.
set -eu
qemu=${QEMU_SYSTEM_AARCH64:-qemu-system-aarch64}
backends=$("$qemu" -display help)
if ! grep -Fxq -- "${QEMU_DISPLAY:?}" <<< "$backends"; then
    printf '%s lacks display backend %s. Available backends:\n%s\n' \
        "$qemu" "$QEMU_DISPLAY" "$backends" >&2
    exit 1
fi
