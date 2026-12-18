#!/bin/bash
# Opportunistic local Apple-Silicon Metal rendering. Background QoS/nice keeps interactive
# apps ahead; sustained critical pressure pauses only ANCHOR render processes and resumes them
# automatically when the Mac recovers. No cloud GPU, paid API, or third-party daemon is required.
set -u
BASE="${ANCHOR_GPU_DIR:-$HOME/anchor-gpu}"
LOG="$BASE/yield.log"
DONE="$BASE/yield.done"
PAUSED="$BASE/yield.paused"
LOAD_STREAK="$BASE/yield.load-streak"
PATTERN='^[^ ]*/ace-(synth|lm)( |$)|^[^ ]*/[Pp]ython[0-9.]* -m anchor (make|studio)( |$)|^ffmpeg .*(build/|_work/)|^[^ ]*/[Pp]ython[^ ]* [^ ]*cinematic/worker[.]py'
mkdir -p "$BASE"
pids() { pgrep -f "$PATTERN" 2>/dev/null | grep -v "^$$\$" || true; }
log() { echo "$(date -u +%FT%TZ) $*" >> "$LOG"; }

pressure() {
  local ncpu load free thermal speed streak
  ncpu="$(sysctl -n hw.ncpu 2>/dev/null || echo 4)"
  load="$(sysctl -n vm.loadavg 2>/dev/null | awk '{print $2}')"
  free="$(memory_pressure 2>/dev/null | awk -F': ' '/System-wide memory free percentage/ {gsub(/%/,"",$2); print int($2); exit}')"
  thermal="$(pmset -g therm 2>/dev/null || true)"
  speed="$(printf '%s\\n' "$thermal" | awk -F'= ' '/CPU_Speed_Limit/ {print $2; exit}')"
  streak="$(cat "$LOAD_STREAK" 2>/dev/null || echo 0)"
  if [ -n "${load:-}" ] && awk -v l="$load" -v n="$ncpu" 'BEGIN{exit !(l > n*3.0)}'; then
    streak=$((streak + 1))
  else
    streak=0
  fi
  echo "$streak" > "$LOAD_STREAK"
  # Emergency resource protection: memory <12%, thermal CPU cap <80%, or extreme load
  # sustained for 3 watcher intervals. Missing telemetry never triggers a pause.
  [ -n "${free:-}" ] && [ "$free" -lt 12 ] && return 0
  [ -n "${speed:-}" ] && [ "$speed" -lt 80 ] && return 0
  [ "$streak" -ge 3 ] && return 0
  return 1
}

apply_background_priority() {
  local p
  for p in $(pids); do
    grep -qx "$p" "$DONE" 2>/dev/null && continue
    taskpolicy -b -p "$p" 2>/dev/null || true
    renice -n 19 -p "$p" >/dev/null 2>&1 || true
    echo "$p" >> "$DONE"
    tail -n 500 "$DONE" > "$DONE.tmp" && mv "$DONE.tmp" "$DONE"
    log "background priority for $p $(ps -o comm= -p "$p" 2>/dev/null | head -c 80)"
  done
}

pause_renders() {
  local p
  for p in $(pids); do
    if ! grep -qx "$p" "$PAUSED" 2>/dev/null; then
      kill -STOP "$p" 2>/dev/null && { echo "$p" >> "$PAUSED"; log "paused render pid=$p for critical system pressure"; }
    fi
  done
}

resume_renders() {
  local p tmp="$PAUSED.tmp"
  [ -f "$PAUSED" ] || return 0
  : > "$tmp"
  while read -r p; do
    [ -n "$p" ] || continue
    if kill -0 "$p" 2>/dev/null && ps -p "$p" -o command= 2>/dev/null | grep -Eq "$PATTERN"; then
      kill -CONT "$p" 2>/dev/null || true
      log "resumed render pid=$p after system pressure cleared"
    fi
  done < "$PAUSED"
  mv "$tmp" "$PAUSED"
  echo 0 > "$LOAD_STREAK"
}

step() {
  if [ -f "$BASE/yield.off" ]; then resume_renders; return; fi
  apply_background_priority
  if pressure; then pause_renders; else resume_renders; fi
}
if [ "${1:-}" = "--loop" ]; then
  while true; do step; sleep 10; done
else
  step
fi
