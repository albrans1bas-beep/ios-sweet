#!/usr/bin/env bash
# Check the QEMU display backend the smoke will actually use (#75, #80).
#
# Usage: bash tools/check-qemu-display.sh <display> [qemu-binary]
#   display: egl-headless | sdl | gtk | none
#   qemu-binary: default ${QEMU_SYSTEM_AARCH64:-qemu-system-aarch64}
#
# Exits 0 when the backend is available, 1 with a clear error otherwise.
# `none` needs no backend and never runs QEMU. The binary matters: the
# stock smoke launches the apt QEMU, the qemu-vphone smoke launches the
# fork build ($BIG/qvp/bin/qemu-system-aarch64) — checking the wrong
# binary fails a run that would have worked, or passes one that would
# die at launch. The caller passes the binary the smoke will use; the
# QEMU_SYSTEM_AARCH64 fallback covers a caller that sets it and passes
# nothing. sdl/gtk are not provisioned on the headless runner, so the
# check fails fast with a clear error instead of dying at launch.
set -eu
display=${1:?usage: check-qemu-display.sh <display> [qemu-binary]}
qemu=${2:-${QEMU_SYSTEM_AARCH64:-qemu-system-aarch64}}
case "$display" in
  egl-headless) WANT=egl-headless ;;
  sdl) WANT=sdl ;;
  gtk) WANT=gtk ;;
  none) echo "display=none: no backend needed"; exit 0 ;;
  *) echo "::error::unknown display '$display'"; exit 1 ;;
esac
# Ask the binary for its backend list, and trust nothing until the probe
# itself succeeds (#82): a missing executable, or a loader error, prints
# the requested name in its own error text, and the old pipeline
# `"$qemu" -display help 2>&1 | grep -q` read grep's exit status, so
# both passed the preflight and died later at the smoke launch.
probe_rc=0
probe_out=$("$qemu" -display help 2>&1) || probe_rc=$?
if [ "$probe_rc" -ne 0 ]; then
  echo "::error::could not list display backends from '$qemu' (exit $probe_rc)"
  printf '%s\n' "$probe_out"
  exit 1
fi
# Match a whole backend entry, not a substring: the listing is one
# backend per line, and a name that merely contains the wanted one must
# not count as available.
if printf '%s\n' "$probe_out" | awk -v want="$WANT" '$1 == want { found=1 } END { exit !found }'; then
  echo "display backend '$WANT' available ($qemu)"
else
  case "$WANT" in
    egl-headless) HINT="install qemu-system-modules-opengl" ;;
    *) HINT="provision the module package for '$WANT' or pick a display this runner supports" ;;
  esac
  echo "::error::QEMU has no '$WANT' display backend - $HINT"
  printf '%s\n' "$probe_out"
  exit 1
fi
