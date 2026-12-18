#!/usr/bin/env bash
# sweet-wait-guest.sh - wait until the guest has drawn its home screen, then
# let the caller snapshot it (issue #1, item 3 of #30).
#
# Why this exists: the CI job used to take its snapshot at two fixed fractions
# of --secs. Run 46942612833 read 0.8 % lit at 33.75 min AND at 41.4 min -- the
# guest was still on the Apple logo -- so both passes missed the window and no
# snapshot was published. A guest that boots in 30 minutes on a workstation and
# slower on a shared runner cannot be caught by a schedule; it has to be polled
# for.
#
# The signal is the same one tools/sweet-latency.py --probe reports: the share of
# panel pixels that are not near-black (home screen ~28.8 %, drawn Settings
# ~98.3 %, black ~0.4 %).
#
# Every poll prints a line, so a failed run shows the boot curve instead of going
# silent. Exit codes: 0 ready (and snapshotted), 3 deadline, 4 probe could not
# read the panel, 5 snapshot-save failed, 2 usage. The 3/4 split is the
# diagnosis rootfs.yml prints: 3 means the deadline passed before any probe
# ran, or the panel was readable but the guest never reached the home band;
# 4 means a probe ran but none ever read the panel.
#
# The deadline is a wall-clock budget from the moment this script starts
# (issue #50): the old loop advanced a logical clock by POLL per cycle, so a
# 25 s settle plus the probe/gesture time on every cycle ran long past the
# deadline it printed -- --deadline 1 took 3.08 s. Every sleep below is capped
# by the time left, and the loop re-checks the clock before each probe, so the
# script stops at the deadline plus at most one probe/gesture invocation.
# date +%s is seconds-granular, which is fine: every duration here is whole
# seconds, and the regression check allows a second of slack.
#
# The caps alone are not enough: a probe or a gesture is a blocking call, and
# it can return after the deadline has already passed. So the budget is
# re-checked after every blocking call (check_deadline) -- a late probe is
# never accepted as ready, never snapshotted, and never triggers gestures.
# A late first probe exits 3 before any gesture runs; a late second probe
# exits 3 before its reading is accepted.
#
# A probe that cannot read the panel is not a verdict, it is an outage
# (issue #51): the old script exited 4 on the first empty probe, so one
# transient failure -- a monitor hiccup after a readable panel -- reported
# "could not read the panel at all" and never retried. Now a failed read
# is retried within the deadline, and the exit code is decided at the
# deadline from whether any probe ever succeeded (EVER_READ): never
# readable is 4, readable but never in band is 3. A probe that was never
# attempted at all is a timeout (3), not probe_failed (#59): the deadline
# can fall between the startup check and the first loop condition, and a
# probe that never ran is not a probe failure. PROBE_TRIED tracks attempts
# separately from successes, so the verdict never confuses the two.
# A probe that fails after a successful read is the same outage, not a new
# failure mode.
set -u

T0=$(date +%s)

elapsed() { echo $(( $(date +%s) - T0 )); }
remaining() { echo $(( DEADLINE - $(elapsed) )); }

sleep_capped() {
  # Sleep at most $1 seconds, and never past the deadline.
  local secs="$1" rem
  rem=$(remaining)
  if [ "$rem" -le 0 ]; then return 0; fi
  if [ "$secs" -gt "$rem" ]; then secs="$rem"; fi
  if [ "$secs" -gt 0 ]; then sleep "$secs"; fi
}

check_deadline() {
  # Exit when the wall-clock budget is spent. Called after every blocking
  # call (probe, gestures): a call that returns after the deadline must not
  # be accepted as ready and must not trigger more work (#50 follow-up).
  # The code is the verdict (#51): 4 when a probe was attempted but none
  # ever read the panel, 3 when the panel was readable but never reached
  # the home band -- or when no probe was attempted at all (#59).
  if [ "$(remaining)" -le 0 ]; then
    if [ "$EVER_READ" -eq 0 ] && [ "$PROBE_TRIED" -eq 1 ]; then
      echo "wait-guest: deadline reached at ${DEADLINE}s without ever reading the panel"
      echo "WAIT_GUEST=probe_failed"
      exit 4
    fi
    echo "wait-guest: deadline reached at ${DEADLINE}s without the home band"
    echo "WAIT_GUEST=timeout"
    exit 3
  fi
}

# Set to 1 by the first probe that returns a reading. Decides the
# deadline verdict (see check_deadline) and the loop-end exit below.
EVER_READ=0

# Set to 1 before the first probe attempt. A probe runs in a command
# substitution, so the flag is set at the call site, not inside probe_lit.
# It is what separates "a probe ran and could not read" (4) from "the
# deadline passed before any probe ran" (3) at the loop-end exit (#59).
PROBE_TRIED=0

# PYTHON is overridable so the suite can drive this with the interpreter
# that is actually installed (Windows has python, not always python3).
PYTHON="${PYTHON:-python3}"

MON=""
OUTDIR="qemu-out"
DEADLINE=2700
START=900
POLL=120
SETTLE=25
LO=20
HI=45
SNAP_CMD=""
# Seconds before a near-black reading is treated as a sleeping panel, and
# the minimum gap between power presses. A press can turn a black-but-on
# panel off, so pressing on every dark poll bounces it; the local boot
# curve shows one press recovering the panel 120 s later (fb-2640s black
# -> fb-2760s home), so give each press a few polls to take effect.
WAKE_AFTER="${WAKE_AFTER:-900}"
WAKE_EVERY="${WAKE_EVERY:-300}"
LAST_WAKE_AT=-100000

usage() {
  cat >&2 <<'EOF'
usage: sweet-wait-guest.sh --mon ENDPOINT --outdir DIR --deadline SECS
                           [--start SECS] [--poll SECS] [--settle SECS]
                           [--lo PCT] [--hi PCT]
                           [--snap-cmd 'COMMAND']
EOF
  exit 2
}

require_value() {
  # $1 = option, $2 = arguments left. Every option takes a value; when the
  # value is missing, `shift 2` with one argument left fails silently
  # (no set -e), so $1 never moved and the parser looped on the same flag
  # forever (#52). Exit 2 with usage instead.
  if [ "$2" -lt 2 ]; then
    echo "sweet-wait-guest: $1 needs a value" >&2
    usage
  fi
}

to_decimal() {
  # $1 = option name, $2 = value. Validates a numeric option and
  # normalizes it to base 10 in DECIMAL. A zero-padded duration must
  # mean the same as the unpadded one (#61): Bash arithmetic reads 08
  # as octal and errors "value too great for base", so remaining()
  # printed nothing and the post-probe deadline check fell through --
  # the script snapshotted a ready panel after the budget was spent.
  # Durations only: percentages go through to_percent below (#76),
  # because a readiness band like 30.5% is a fraction, not a whole
  # number of seconds.
  case "$2" in
    ''|*[!0-9]*)
      echo "sweet-wait-guest: $1 needs a whole number, got '$2'" >&2
      usage ;;
  esac
  DECIMAL=$((10#$2))
}

to_percent() {
  # $1 = option name, $2 = value. Validates a percentage bound and
  # keeps it as written in PERCENT. Unlike durations (#61), a band
  # bound may be fractional (#76): --lo 30.5 was rejected by
  # to_decimal's whole-number check, so a caller using a fractional
  # readiness band exited with usage before ever probing the guest.
  # A leading zero is fine here -- the value is only ever read by
  # Python's float(), never by Bash arithmetic, so 030.5 means 30.5.
  case "$2" in
    ''|*[!0-9.]*|*.*.*)
      echo "sweet-wait-guest: $1 needs a number, got '$2'" >&2
      usage ;;
  esac
  case "$2" in
    .|*.)  # a lone dot, or digits with nothing after the point
      echo "sweet-wait-guest: $1 needs a number, got '$2'" >&2
      usage ;;
  esac
  PERCENT="$2"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --mon) require_value "$1" "$#"; MON="${2:-}"; shift 2 ;;
    --outdir) require_value "$1" "$#"; OUTDIR="${2:-}"; shift 2 ;;
    --deadline) require_value "$1" "$#"; to_decimal "$1" "$2"; DEADLINE="$DECIMAL"; shift 2 ;;
    --start) require_value "$1" "$#"; to_decimal "$1" "$2"; START="$DECIMAL"; shift 2 ;;
    --poll) require_value "$1" "$#"; to_decimal "$1" "$2"; POLL="$DECIMAL"; shift 2 ;;
    --settle) require_value "$1" "$#"; to_decimal "$1" "$2"; SETTLE="$DECIMAL"; shift 2 ;;
    --lo) require_value "$1" "$#"; to_percent "$1" "$2"; LO="$PERCENT"; shift 2 ;;
    --hi) require_value "$1" "$#"; to_percent "$1" "$2"; HI="$PERCENT"; shift 2 ;;
    --snap-cmd) require_value "$1" "$#"; SNAP_CMD="${2:-}"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "sweet-wait-guest: unknown argument $1" >&2; usage ;;
  esac
done

[ -n "$MON" ] || usage

probe_state() {
  # Prints "<lit> <lock>" or nothing when the probe cannot read the panel.
  # The lock flag is optional in the line so older stubs/tests that only
  # print "lit N%" still parse (lock defaults to 0). lock=1 means the
  # frame carries the lock screen's centred Emergency pill, so a 20-45%
  # reading is not the home screen and must not be accepted (#5).
  "$PYTHON" tools/sweet-latency.py --mon "$MON" --probe 2>/dev/null \
    | awk '/^probe: panel/ {
        lit = ""; lock = 0;
        for (i = 1; i <= NF; i++) {
          if ($i == "lit") { lit = $(i + 1); gsub(/%/, "", lit) }
          if ($i == "lock") { lock = $(i + 1) }
        }
        if (lit != "") { print lit, lock; exit }
      }'
}

is_dark() {
  # $1 = lit value; 0 when the panel is essentially black. A sleeping
  # display reads ~0.2 %, a booting one shows the Apple logo or console.
  "$PYTHON" -c "import sys; sys.exit(0 if float(sys.argv[1]) < 1.0 else 1)" "$1" 2>/dev/null
}

wake_power() {
  # Tap-to-wake does not wake this guest, the side button does. Press it
  # only on a near-black reading after the boot window, so an awake screen
  # is never turned off by the wake attempt. If it was on-but-black, the
  # press turns it off; the next eligible poll presses it back on.
  #
  # WAKE_EVERY spaces the presses out: a poll is 60 s on the virtio path,
  # and a press that needs a moment to paint must not be followed by
  # another press that flips the panel off again.
  if [ "$(elapsed)" -lt "$WAKE_AFTER" ] || ! is_dark "$1"; then
    return 0
  fi
  if [ $(( $(elapsed) - LAST_WAKE_AT )) -lt "$WAKE_EVERY" ]; then
    return 0
  fi
  local attempted_at rc=0
  attempted_at=$(elapsed)
  "$PYTHON" tools/sweet-input.py --mon "$MON" --outdir "$OUTDIR" key power >/dev/null 2>&1 || rc=$?
  # Only POWER_REJECTED from sweet-input.py confirms the press failed.
  # A lost reply can still mean the toggle reached the guest.
  if [ "$rc" -ne 42 ]; then
    LAST_WAKE_AT=$attempted_at
  fi
  sleep_capped 2
}

in_band() {
  # $1 = lit value; 0 when inside [LO, HI]. The bounds travel as
  # arguments, not as text interpolated into the Python source (#76):
  # a fractional bound is a float either way, but a value pasted into
  # source is a code-injection surface, and argv keeps the comparison
  # honest about what it was given.
  "$PYTHON" -c "import sys; v=float(sys.argv[1]); lo=float(sys.argv[2]); hi=float(sys.argv[3]); sys.exit(0 if lo <= v <= hi else 1)" "$1" "$LO" "$HI" 2>/dev/null
}

save_snapshot() {
  # $1 = lit value. Runs $SNAP_CMD when set; 0 when there is nothing to save
  # or the save worked, 1 when the save failed. Both in-band branches share
  # this one check (#49): a failed save must never look like a ready guest,
  # because rootfs.yml writes SNAPSHOT_TAKEN=1 on exit 0 and publishes the
  # snapshot artifact from it.
  if [ -z "$SNAP_CMD" ]; then
    return 0
  fi
  if eval "$SNAP_CMD"; then
    echo "wait-guest: snapshot taken at $(elapsed)s (lit $1%)"
    return 0
  fi
  echo "wait-guest: snapshot-save failed at $(elapsed)s (lit $1%)"
  return 1
}

echo "wait-guest: starting at ${START}s, polling every ${POLL}s until ${DEADLINE}s (band ${LO}-${HI}%)"
sleep_capped "$START"
# Not check_deadline: if the start sleep ate the whole budget no probe was
# ever attempted, so the honest verdict is a timeout, not probe_failed.
if [ "$(remaining)" -le 0 ]; then
  echo "wait-guest: deadline reached at ${DEADLINE}s without the home band"
  echo "WAIT_GUEST=timeout"
  exit 3
fi

while [ "$(elapsed)" -lt "$DEADLINE" ]; do
  PROBE_TRIED=1
  STATE=$(probe_state)
  case "$STATE" in
    *' '*) LIT=${STATE%% *}; LOCK=${STATE##* } ;;
    *) LIT=$STATE; LOCK=0 ;;
  esac
  if [ -n "$STATE" ]; then
    EVER_READ=1
  fi
  check_deadline
  if [ -z "$LIT" ]; then
    # A failed read is an outage, not a verdict (#51): keep polling inside
    # the deadline. Only the deadline decides, from EVER_READ, whether the
    # panel was never readable (4) or readable but out of band (3).
    echo "wait-guest: $(elapsed)s probe could not read the panel, retrying"
    sleep_capped "$POLL"
    continue
  fi
  echo "wait-guest: $(elapsed)s lit ${LIT}% lock ${LOCK}"
  if in_band "$LIT"; then
    if [ "$LOCK" = "1" ]; then
      echo "wait-guest: $(elapsed)s lit ${LIT}% is the lock screen, not the home screen"
    else
      if save_snapshot "$LIT"; then
        echo "WAIT_GUEST=ready lit=${LIT}% at=$(elapsed)s"
        exit 0
      fi
      echo "WAIT_GUEST=snapshot_failed"
      exit 5
    fi
  fi

  # Not there yet. Wake the display and try the unlock gesture, which the guest
  # drops before the screen is on -- then look again, because the gesture can
  # take the panel from "logo" to "home" between two polls. The tap and the
  # swipe are two separate blocking calls, so the deadline is re-checked
  # between them (#50 follow-up): a slow tap can return after the budget is
  # spent, and the swipe must not start after the deadline.
  wake_power "$LIT"
  check_deadline
  "$PYTHON" tools/sweet-input.py --mon "$MON" --outdir "$OUTDIR" tap 562 1218 >/dev/null 2>&1 || true
  check_deadline
  "$PYTHON" tools/sweet-input.py --mon "$MON" --outdir "$OUTDIR" --steps 60 --ms 45 \
      swipe 562 2380 562 400 >/dev/null 2>&1 || true
  check_deadline
  sleep_capped "$SETTLE"
  if [ "$(remaining)" -le 0 ]; then
    break
  fi
  PROBE_TRIED=1
  STATE2=$(probe_state)
  case "$STATE2" in
    *' '*) LIT2=${STATE2%% *}; LOCK2=${STATE2##* } ;;
    *) LIT2=$STATE2; LOCK2=0 ;;
  esac
  if [ -n "$STATE2" ]; then
    EVER_READ=1
  fi
  check_deadline
  if [ -n "$LIT2" ]; then
    echo "wait-guest: $(elapsed)s after the gesture lit ${LIT2}% lock ${LOCK2}"
    if in_band "$LIT2"; then
      if [ "$LOCK2" = "1" ]; then
        echo "wait-guest: $(elapsed)s lit ${LIT2}% is the lock screen, not the home screen"
      else
        if save_snapshot "$LIT2"; then
          echo "WAIT_GUEST=ready lit=${LIT2}% at=$(elapsed)s"
          exit 0
        fi
        echo "WAIT_GUEST=snapshot_failed"
        exit 5
      fi
    fi
  else
    # Same outage as the first probe (#51): the gesture may have landed
    # the panel in band, so a failed read here must not end the run.
    echo "wait-guest: $(elapsed)s probe could not read the panel after the gesture, retrying"
  fi

  sleep_capped "$POLL"
done

if [ "$EVER_READ" -eq 0 ] && [ "$PROBE_TRIED" -eq 1 ]; then
  echo "wait-guest: deadline reached at ${DEADLINE}s without ever reading the panel"
  echo "WAIT_GUEST=probe_failed"
  exit 4
fi
echo "wait-guest: deadline reached at ${DEADLINE}s without the home band"
echo "WAIT_GUEST=timeout"
exit 3
