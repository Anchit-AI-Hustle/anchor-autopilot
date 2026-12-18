# ANCHOR Free Cloud GPU Worker (Zero Mac Slowdown)

Run ANCHOR's flagship **4B XL SFT + 4B LM** ACE-Step 1.5 renders on a **free cloud GPU** instead of your Mac:

| Platform | Free GPU | Free Quota | Setup |
|---|---|---|---|
| **Google Colab** | NVIDIA T4 (16 GB VRAM) | Daily free GPU sessions | Open `tools/cloud-gpu/anchor_colab_gpu.ipynb` → Runtime: T4 GPU → Run all |
| **Kaggle Notebooks** | NVIDIA P100 / T4×2 (16–30 GB) | **30 hrs/week free** | Upload `anchor_colab_gpu.ipynb` → Accelerator: GPU → Run all |
| **Lightning.ai Studio** | NVIDIA T4 / L4 (16–24 GB) | Free monthly GPU credits | Run `bash tools/cloud-gpu/setup_cloud_gpu.sh` |

## How GitHub Actions Routes Automatically (`daily.yml`)

In `auto` mode, `daily.yml` checks renderers in priority order:
1. **Free Cloud GPU (`cloud_gpu`)** — If repo variable `ANCHOR_CLOUD_GPU_URL` responds HTTP 200 on `/health` (or self-hosted `ANCHOR_CLOUD_GPU_SEEN` heartbeat is fresh), the drop renders on the cloud GPU with **0% load on your Mac** and **zero local model download** on GitHub Actions.
2. **Mac GPU (`mac`)** — If no cloud GPU is online and your Mac heartbeat (`ANCHOR_MAC_SEEN`) is fresh, it uses your Mac (protected by `tools/mac-yield.sh`).
3. **Wait (`wait`)** — Never auto-falls back to lower-quality GitHub CPU.

## One-Time GitHub Setup (30 seconds)
1. Optional security token: add repo secret `ANCHOR_CLOUD_GPU_TOKEN` (any random string) in **Settings → Secrets and variables → Actions → Secrets**.
2. Start `setup_cloud_gpu.sh` on Colab/Kaggle/Lightning with `ANCHOR_CLOUD_GPU_TOKEN` (and optionally `GH_TOKEN` to auto-update `ANCHOR_CLOUD_GPU_URL`), or paste the printed `https://....trycloudflare.com` URL into **Settings → Secrets and variables → Actions → Variables → `ANCHOR_CLOUD_GPU_URL`**.
