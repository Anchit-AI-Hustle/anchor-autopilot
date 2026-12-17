#!/bin/bash
# Lightweight pre-render health check for Mac GPU renders (anchor-autopilot).
# Never kills user apps or stalls forever: logs clear warnings when competing GPU
# models (e.g. llama-server), System Settings Storage scans, or high CPU load are
# active, and optionally waits up to ANCHOR_PREFLIGHT_MAX_WAIT seconds (default 0
# = warn only; set e.g. 600 to let short spikes clear before starting ace-synth).
set -u

MAX_WAIT="${ANCHOR_PREFLIGHT_MAX_WAIT:-0}"
STEP="${ANCHOR_PREFLIGHT_STEP:-30}"
LOAD_FACTOR="${ANCHOR_PREFLIGHT_LOAD_FACTOR:-1.5}"

ncpu="$(sysctl -n hw.ncpu 2>/dev/null || echo 4)"
waited=0

check_once() {
  local issues=0
  local load1
  load1="$(sysctl -n vm.loadavg 2>/dev/null | awk '{print $2}')"
  if [ -n "${load1:-}" ]; then
    local high
    high="$(awk -v l="$load1" -v n="$ncpu" -v f="$LOAD_FACTOR" 'BEGIN { print (l > n * f) ? 1 : 0 }')"
    if [ "$high" = "1" ]; then
      echo "::warning::Mac CPU load is high (${load1} on ${ncpu} cores, threshold $(awk -v n="$ncpu" -v f="$LOAD_FACTOR" 'BEGIN { printf "%.1f", n * f }'))."
      issues=$((issues + 1))
    else
      echo "mac-preflight: CPU load OK (${load1} on ${ncpu} cores)"
    fi
  fi

  local gpu_hogs
  gpu_hogs="$(pgrep -il 'llama-server|ollama' 2>/dev/null || true)"
  if [ -n "$gpu_hogs" ]; then
    echo "::warning::Competing local GPU process(es) active: $(echo "$gpu_hogs" | tr '\n' ' '). Stop them before heavy renders to avoid GPU contention."
    issues=$((issues + 1))
  fi

  local storage_scan
  storage_scan="$(pgrep -il 'ApplicationsStorageExtension' 2>/dev/null || true)"
  if [ -n "$storage_scan" ]; then
    echo "::warning::System Settings Storage scan is active (ApplicationsStorageExtension). Close System Settings -> Storage to free CPU and disk I/O."
    issues=$((issues + 1))
  fi

  if command -v memory_pressure >/dev/null 2>&1; then
    local free_pct
    free_pct="$(memory_pressure 2>/dev/null | awk -F': ' '/System-wide memory free percentage/ {gsub(/%/,"",$2); print int($2); exit}')"
    if [ -n "${free_pct:-}" ]; then
      if [ "$free_pct" -lt 20 ]; then
        echo "::warning::Mac memory free percentage is low (${free_pct}%). Quit idle Electron/browser apps to reduce kernel_task pressure."
        issues=$((issues + 1))
      else
        echo "mac-preflight: memory free ${free_pct}%"
      fi
    fi
  fi

  return "$issues"
}

while true; do
  if check_once; then
    echo "mac-preflight: ready to render"
    exit 0
  fi
  if [ "$waited" -ge "$MAX_WAIT" ]; then
    [ "$MAX_WAIT" -gt 0 ] && echo "::notice::mac-preflight: proceeding after waiting ${waited}s (background QoS active)."
    exit 0
  fi
  sleep_s="$STEP"
  [ $((waited + sleep_s)) -gt "$MAX_WAIT" ] && sleep_s=$((MAX_WAIT - waited))
  echo "mac-preflight: waiting ${sleep_s}s for load to settle (${waited}/${MAX_WAIT}s)..."
  sleep "$sleep_s"
  waited=$((waited + sleep_s))
done
