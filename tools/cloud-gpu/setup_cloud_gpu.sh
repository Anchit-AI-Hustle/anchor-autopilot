#!/usr/bin/env bash
# One-command setup for a GPU machine of your own (16 GB or more). Not for Colab notebooks:
# the FAQ there does not allow serving other apps from a notebook (docs/CLOUD-GPU.md).
# Starts server.py, which downloads the engine and the models, behind a free Cloudflare Quick Tunnel.
#
#   ANCHOR_CLOUD_GPU_TOKEN   required: the same string as the GitHub secret ANCHOR_CLOUD_GPU_TOKEN
#   GH_TOKEN                 optional: also writes the address to the repo variable ANCHOR_CLOUD_GPU_URL
#   GH_REPO                  default: Anchit-AI-Hustle/anchor-autopilot
set -euo pipefail

: "${ANCHOR_CLOUD_GPU_TOKEN:?set it to the same string as the GitHub secret}"
export ANCHOR_CLOUD_GPU_TOKEN
WORK="${ANCHOR_GPU_ROOT:-$HOME/anchor-gpu}"
GH_REPO="${GH_REPO:-Anchit-AI-Hustle/anchor-autopilot}"
PORT="${PORT:-8787}"
export ANCHOR_GPU_ROOT="$WORK" PORT
mkdir -p "$WORK"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "==> Installing cloudflared (free Quick Tunnel, no account needed)..."
  curl -fsSL -o /usr/local/bin/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
  chmod +x /usr/local/bin/cloudflared
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "==> Starting the worker on :$PORT (the first start downloads about 17 GB)..."
python3 "$SCRIPT_DIR/server.py" > "$WORK/server.log" 2>&1 &
SRV_PID=$!
until curl -fsS -H "Authorization: Bearer $ANCHOR_CLOUD_GPU_TOKEN" "http://127.0.0.1:$PORT/health" 2>/dev/null; do
  kill -0 "$SRV_PID" 2>/dev/null || { cat "$WORK/server.log"; exit 1; }
  sleep 5
done
echo ""

echo "==> Opening free Cloudflare Quick Tunnel..."
cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" > "$WORK/tunnel.log" 2>&1 &
TUN_PID=$!

URL=""
for _ in $(seq 1 30); do
  URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$WORK/tunnel.log" | head -n 1 || true)"
  [ -n "$URL" ] && break
  sleep 1
done
[ -n "$URL" ] || { echo "Tunnel failed to start; see $WORK/tunnel.log"; exit 1; }

echo "================================================================"
echo "ANCHOR GPU WORKER READY: $URL"
echo "Health check: curl $URL/health"
echo "================================================================"

if [ -n "${GH_TOKEN:-}" ]; then
  echo "==> Syncing ANCHOR_CLOUD_GPU_URL to GitHub Actions ($GH_REPO)..."
  curl -fsSL -X PATCH \
    -H "Authorization: Bearer $GH_TOKEN" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/$GH_REPO/actions/variables/ANCHOR_CLOUD_GPU_URL" \
    -d "{\"name\":\"ANCHOR_CLOUD_GPU_URL\",\"value\":\"$URL\"}" \
  || curl -fsSL -X POST \
    -H "Authorization: Bearer $GH_TOKEN" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/$GH_REPO/actions/variables" \
    -d "{\"name\":\"ANCHOR_CLOUD_GPU_URL\",\"value\":\"$URL\"}"
  echo "==> GitHub Actions will now route drops to this GPU when the other services are out."
else
  echo "Set GitHub repo variable ANCHOR_CLOUD_GPU_URL=$URL (Settings -> Secrets and variables -> Actions -> Variables)"
fi

wait "$SRV_PID" "$TUN_PID"
