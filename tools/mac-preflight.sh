#!/bin/bash
# Lightweight pre-render health check for Mac GPU renders (anchor-autopilot).
# Never kills user apps or competes with interactive work. It checks CPU load, competing
# GPU models, Storage scans, memory, AC power and thermal throttling. It waits up to
# ANCHOR_PREFLIGHT_MAX_WAIT seconds (default 300); if the Mac is still busy it exits 75
# so the scheduled run skips this batch and the next hourly check can retry.
set -u

MAX_WAIT="${ANCHOR_PREFLIGHT_MAX_WAIT:-300}"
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

  # A resident Ollama daemon is not GPU work: `ollama ps` is the source of truth for
  # loaded models. Treat llama-server as active, but do not block on an idle Ollama app.
  local gpu_hogs ollama_models ollama_rc
  gpu_hogs="$(pgrep -il 'llama-server' 2>/dev/null || true)"
  if command -v ollama >/dev/null 2>&1; then
    ollama_models="$(ollama ps 2>/dev/null)"
    ollama_rc=$?
    if [ "$ollama_rc" -eq 0 ]; then
      ollama_models="$(printf '%s\n' "$ollama_models" | awk 'NR > 1 && NF {print}')"
      if [ -n "$ollama_models" ]; then
        gpu_hogs="${gpu_hogs:+$gpu_hogs; }Ollama models: $(echo "$ollama_models" | tr '\n' ' ')"
      fi
    else
      # If Ollama cannot report its loaded models, fail closed rather than risk GPU contention.
      local ollama_processes
      ollama_processes="$(pgrep -il 'ollama' 2>/dev/null || true)"
      [ -z "$ollama_processes" ] || gpu_hogs="${gpu_hogs:+$gpu_hogs; }$ollama_processes"
    fi
  else
    local ollama_processes
    ollama_processes="$(pgrep -il 'ollama' 2>/dev/null || true)"
    [ -z "$ollama_processes" ] || gpu_hogs="${gpu_hogs:+$gpu_hogs; }$ollama_processes"
  fi
  if [ -n "$gpu_hogs" ]; then
    echo "::warning::Competing local GPU workload(s) active: $(echo "$gpu_hogs" | tr '\n' ' '). Stop them before heavy renders to avoid GPU contention."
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

  local power_state
  power_state="$(pmset -g batt 2>/dev/null | sed -n '1p' || true)"
  if echo "$power_state" | grep -q "Battery Power"; then
    echo "::warning::Mac is on battery power; skip heavy rendering until it is connected to AC."
    issues=$((issues + 1))
  fi

  local thermal cpu_limit
  thermal="$(pmset -g therm 2>/dev/null || true)"
  cpu_limit="$(printf '%s\n' "$thermal" | awk -F'= ' '/CPU_Speed_Limit/ {print $2; exit}')"
  if [ -n "${cpu_limit:-}" ] && [ "$cpu_limit" -lt 100 ]; then
    echo "::warning::Mac thermal pressure is throttling the CPU (speed limit ${cpu_limit}%)."
    issues=$((issues + 1))
  fi

  return "$issues"
}

while true; do
  if check_once; then
    echo "mac-preflight: ready to render"
    exit 0
  fi
  if [ "$waited" -ge "$MAX_WAIT" ]; then
    echo "::error::Mac remains busy after ${waited}s; skipping this render to protect interactive use. The next hourly run will retry."
    exit 75
  fi
  sleep_s="$STEP"
  [ $((waited + sleep_s)) -gt "$MAX_WAIT" ] && sleep_s=$((MAX_WAIT - waited))
  echo "mac-preflight: waiting ${sleep_s}s for load to settle (${waited}/${MAX_WAIT}s)..."
  sleep "$sleep_s"
  waited=$((waited + sleep_s))
done
