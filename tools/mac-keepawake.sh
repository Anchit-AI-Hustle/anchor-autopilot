#!/bin/bash
# The Mac stays awake across the drop windows (Anchit, 2026-12-18: "make the Mac reliable so it
# stops dropping"). Ten closed issues since 2026-11-30 (#120, #127, #133, #134, #135, #139,
# #140, #142, #143, #144) are the same failure: the Mac's heartbeat was 6 to 11 hours old when a
# scheduled run fired, so the songs waited instead of rendering.
#
# The heartbeat (scripts/mac-runner-setup.sh, every 5 min) runs this. Inside a window around each
# scheduled drop in daily.yml it holds a caffeinate assertion, so an idle Mac does not sleep
# through the run. It re-asserts every 25 min while the window is open.
#
# What this cannot do, and does not pretend to: caffeinate cannot wake a Mac that is already
# asleep, and a closed lid sleeps it whatever this says. It removes the idle sleep that has been
# eating the windows, and the alert in daily.yml covers the rest.
# Off: touch ~/anchor-gpu/keepawake.off    Log: ~/anchor-gpu/keepawake.log
set -u
export PATH="${ANCHOR_PATH_PREFIX:+$ANCHOR_PATH_PREFIX:}/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
BASE="${ANCHOR_GPU_DIR:-$HOME/anchor-gpu}"
LOG="$BASE/keepawake.log"
REPO="Anchit-AI-Hustle/anchor-autopilot"
WORKFLOW="${ANCHOR_DAILY_WORKFLOW:-$BASE/autostart-repo/.github/workflows/daily.yml}"
LEAD=25          # minutes before a scheduled run the Mac is held awake
HOLD=75          # and how long after it starts
ASSERT_SECONDS=1500   # 25 min: the heartbeat re-asserts long before this runs out

log() { echo "$(date -u +%FT%TZ) $*" >> "$LOG"; }

[ -f "$BASE/keepawake.off" ] && exit 0

# the hours daily.yml runs at (all its crons fire at :37 or :07; the hour is what matters here)
hours() {
  if [ -r "$WORKFLOW" ]; then
    sed -n 's/^ *- cron: "[0-9]\+ \([0-9]\+\) .*/\1/p' "$WORKFLOW" | sort -un
  else
    printf '%s\n' 8 10 13 16 19 22 23
  fi
}

# now, in minutes since UTC midnight
NOW_MIN=$(( 10#${ANCHOR_NOW_HM:-$(date -u +%H%M)} / 100 * 60 + 10#${ANCHOR_NOW_HM:-$(date -u +%H%M)} % 100 ))

in_window() {
  local h start end
  for h in $(hours); do
    start=$(( 10#$h * 60 - LEAD ))
    end=$(( 10#$h * 60 + HOLD ))
    [ "$start" -lt 0 ] && start=0
    if [ "$NOW_MIN" -ge "$start" ] && [ "$NOW_MIN" -le "$end" ]; then
      echo "$h"
      return 0
    fi
  done
  return 1
}

WINDOW="$(in_window)" || { exit 0; }

if [ "${ANCHOR_KEEP_AWAKE_DRY:-0}" = 1 ]; then
  echo "awake for the ${WINDOW}:00 UTC drop"
  exit 0
fi

# already asserting: nothing to do (one assertion at a time)
if pgrep -f "caffeinate -s -i -t $ASSERT_SECONDS" >/dev/null; then
  exit 0
fi

# -s keeps the system up on power, -i the disk; a battery Mac sleeps anyway, which is his call
nohup caffeinate -s -i -t "$ASSERT_SECONDS" >/dev/null 2>&1 &
log "holding the Mac awake for the ${WINDOW}:00 UTC drop (${ASSERT_SECONDS}s assertion)"
