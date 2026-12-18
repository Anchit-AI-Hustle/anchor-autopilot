#!/bin/bash
# The Mac stays awake across the drop windows (Anchit, 2026-12-18: "make the Mac reliable so it
# stops dropping"). Ten closed issues since 2026-11-30 (#120, #127, #133, #134, #135, #139,
# #140, #142, #143, #144) are the same failure: the Mac's heartbeat was 6 to 11 hours old when a
# scheduled run fired, so the songs waited instead of rendering.
#
# The heartbeat (scripts/mac-runner-setup.sh, every 5 min) runs this. During the daytime render
# window it holds a caffeinate assertion, so an idle Mac does not sleep through the hourly runs
# daily.yml schedules. It re-asserts every 25 min while the window is open.
#
# What this cannot do, and does not pretend to: caffeinate cannot wake a Mac that is already
# asleep, and a closed lid sleeps it whatever this says. It removes the idle sleep that has been
# eating the windows, and the alert in daily.yml covers the rest.
# Off: touch ~/anchor-gpu/keepawake.off    Log: ~/anchor-gpu/keepawake.log
set -u
export PATH="${ANCHOR_PATH_PREFIX:+$ANCHOR_PATH_PREFIX:}/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
BASE="${ANCHOR_GPU_DIR:-$HOME/anchor-gpu}"
LOG="$BASE/keepawake.log"
# the daytime render window, UTC: after the Pacific YouTube quota reset, until the evening
FROM="${ANCHOR_KEEP_AWAKE_FROM:-0800}"
TO="${ANCHOR_KEEP_AWAKE_TO:-2100}"
ASSERT_SECONDS=1500   # 25 min: the heartbeat re-asserts long before this runs out

log() { echo "$(date -u +%FT%TZ) $*" >> "$LOG"; }

[ -f "$BASE/keepawake.off" ] && exit 0

# minutes since UTC midnight, for "now" or for ANCHOR_NOW_HM in a test
minutes() { echo $(( 10#$1 / 100 * 60 + 10#$1 % 100 )); }
NOW_MIN=$(minutes "${ANCHOR_NOW_HM:-$(date -u +%H%M)}")
FROM_MIN=$(minutes "$FROM")
TO_MIN=$(minutes "$TO")

[ "$NOW_MIN" -ge "$FROM_MIN" ] && [ "$NOW_MIN" -lt "$TO_MIN" ] || exit 0

if [ "${ANCHOR_KEEP_AWAKE_DRY:-0}" = 1 ]; then
  echo "holding the Mac awake in the $FROM-$TO UTC render window"
  exit 0
fi

# already asserting: nothing to do (one assertion at a time)
if pgrep -f "caffeinate -s -i -t $ASSERT_SECONDS" >/dev/null; then
  exit 0
fi

# -s keeps the system up on power, -i the disk; a battery Mac sleeps anyway, which is his call
nohup caffeinate -s -i -t "$ASSERT_SECONDS" >/dev/null 2>&1 &
log "holding the Mac awake in the $FROM-$TO UTC render window (${ASSERT_SECONDS}s assertion)"
