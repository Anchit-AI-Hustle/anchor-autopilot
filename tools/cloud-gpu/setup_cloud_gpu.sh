#!/usr/bin/env bash
# One-command setup for a FREE cloud GPU worker (Google Colab T4, Kaggle P100/T4, Lightning.ai L4).
# Compiles acestep.cpp with CUDA, downloads the 4B XL SFT + 4B LM GGUF models (MIT),
# starts the ANCHOR HTTP worker, and exposes it over a free Cloudflare Quick Tunnel.
#
# Optional env vars:
#   ANCHOR_CLOUD_GPU_TOKEN   Shared secret matching GitHub secret ANCHOR_CLOUD_GPU_TOKEN
#   GH_TOKEN                 If set, auto-updates repo variable ANCHOR_CLOUD_GPU_URL in GitHub Actions!
#   GH_REPO                  Default: Anchit-AI-Hustle/anchor-autopilot
set -euo pipefail

WORK="${ANCHOR_CLOUD_WORK:-$PWD/anchor-cloud-gpu}"
ACESTEP_REF="${ACESTEP_CPP_REF:-c9045e270c3145a288579fee4f298286e03aa881}"
HF_REPO="${HF_REPO:-Serveurperso/ACE-Step-1.5-GGUF}"
GH_REPO="${GH_REPO:-Anchit-AI-Hustle/anchor-autopilot}"
PORT="${PORT:-8787}"

mkdir -p "$WORK/models"
echo "==> GPU:"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || true

if [ ! -x "$WORK/acestep.cpp/build/ace-synth" ]; then
  echo "==> Building acestep.cpp with CUDA..."
  rm -rf "$WORK/acestep.cpp"
  git clone --recurse-submodules https://github.com/ServeurpersoCom/acestep.cpp.git "$WORK/acestep.cpp"
  git -C "$WORK/acestep.cpp" checkout "$ACESTEP_REF"
  git -C "$WORK/acestep.cpp" submodule update --init --recursive
  cmake -S "$WORK/acestep.cpp" -B "$WORK/acestep.cpp/build" -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=ON
  cmake --build "$WORK/acestep.cpp/build" --config Release -j "$(nproc)" --target ace-synth ace-lm
fi

echo "==> Checking 4B XL SFT + 4B LM models..."
for entry in \
  "acestep-v15-xl-sft-Q8_0.gguf:5305828704" \
  "acestep-5Hz-lm-4B-Q8_0.gguf:4457323648" \
  "Qwen3-Embedding-0.6B-Q8_0.gguf:784144960" \
  "vae-BF16.gguf:337420928"; do
  f="${entry%%:*}"; want="${entry##*:}"
  got="$(stat -c %s "$WORK/models/$f" 2>/dev/null || echo 0)"
  if [ "$got" != "$want" ]; then
    echo "    Downloading $f..."
    curl -fL --retry 5 --retry-delay 10 -o "$WORK/models/$f" "https://huggingface.co/$HF_REPO/resolve/main/$f"
  fi
done

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "==> Installing cloudflared (free Quick Tunnel, no account needed)..."
  curl -fsSL -o /usr/local/bin/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
  chmod +x /usr/local/bin/cloudflared
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export ACESTEP_BIN="$WORK/acestep.cpp/build"
export ACESTEP_MODELS="$WORK/models"
export PORT

echo "==> Starting ANCHOR cloud GPU worker on :$PORT..."
python3 "$SCRIPT_DIR/server.py" > "$WORK/server.log" 2>&1 &
SRV_PID=$!
sleep 2
curl -fsS "http://127.0.0.1:$PORT/health" && echo ""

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
echo "ANCHOR FREE CLOUD GPU READY: $URL"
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
  echo "==> GitHub Actions will now route drops to this free GPU automatically (0% Mac load)!"
else
  echo "Set GitHub repo variable ANCHOR_CLOUD_GPU_URL=$URL (Settings -> Secrets and variables -> Actions -> Variables)"
fi

wait "$SRV_PID" "$TUN_PID"
