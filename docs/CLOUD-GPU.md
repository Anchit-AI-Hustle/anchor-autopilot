# Cloud GPUs, Mac GPU and Optimised CPU

Songs render automatically in priority order so continuous generation never stalls:

1. **Free Cloud GPUs** (`huggingface` → `kaggle` → `worker` pool). Each take goes to the first healthy service; if one runs out of quota or errors mid-render, the take fails over to the next.
2. **Mac GPU** (when `ANCHOR_MAC_SEEN` heartbeat is fresh, ≤ 20 min). Runs the 4B XL SFT + 4B XL base + 4B LM models on Metal. If the Mac is on battery/hot or goes to sleep mid-song on an `auto` run, it hands off cleanly to GitHub's optimised CPU. The Mac can also start runs itself (`tools/mac-autostart.sh`); those use this same order.
3. **Optimised GitHub CPU** (`-DGGML_NATIVE=ON`, 2B SFT + 2B base + 0.6B LM). Always-on fallback when no cloud GPU or awake Mac is available.

| Order | Service | GPU | Free allowance | Needs |
|---|---|---|---|---|
| 1 | Hugging Face ZeroGPU (primary + backups) | RTX Pro 6000 share, 48 GB | 5 GPU minutes/day per account | `HF_TOKEN`, `ANCHOR_HF_SPACE` (+ optional `_2`, `_3`) |
| 2 | Kaggle (primary + backups) | T4, 16 GB | ~30 GPU hours/week per account | `KAGGLE_USERNAME`, `KAGGLE_KEY` (+ optional `_2`, `_3`; **personal, non-commercial use only**) |
| 3 | Worker pool (your own / backup GPUs) | any CUDA GPU of 16 GB+ | unlimited | `ANCHOR_CLOUD_GPU_URL` or `ANCHOR_CLOUD_GPU_URLS` (+ `_2`, `_3`), `ANCHOR_CLOUD_GPU_TOKEN` |
| 4 | Mac GPU (self-hosted runner) | Apple Silicon Metal | local | fresh `ANCHOR_MAC_SEEN` heartbeat |
| 5 | GitHub optimised CPU | GitHub runner CPU | built-in | nothing (always ready) |

Allowances checked on 2026-12-23:
[ZeroGPU](https://huggingface.co/docs/hub/spaces-zerogpu), [Kaggle](https://www.kaggle.com/docs/notebooks).

A service without its keys is skipped, so one is enough to start.

## Setup

Secrets and variables go in
[Settings → Secrets and variables → Actions](https://github.com/Anchit-AI-Hustle/anchor-autopilot/settings/secrets/actions).
Never paste them into a chat, an issue or a file.

**Hugging Face (primary + backups).**
1. Create a token with write access: https://huggingface.co/settings/tokens
2. Add the secret `HF_TOKEN`, and `ANCHOR_HF_SPACE` with `<user>/anchor-gpu` (a variable or a secret).
3. Optional backups: add `ANCHOR_HF_SPACE_2`, `HF_TOKEN_2` (and `_3`). When the primary Space hits its daily ZeroGPU quota, rendering automatically fails over to the backup Spaces before moving on to Kaggle.

The free minutes cover about five takes per account, and a test uses the same minutes as the daily song.

**Kaggle (primary + backups).** Its [terms](https://www.kaggle.com/terms) allow only "personal, non-commercial use", so leave it out
if ANCHOR earns money. Otherwise create a key at https://www.kaggle.com/settings and add the secrets
`KAGGLE_USERNAME` and `KAGGLE_KEY`. Optional backups: add `KAGGLE_USERNAME_2`, `KAGGLE_KEY_2` (and `_3`) so
weekly quota exhaustion on one account automatically fails over to the next before falling back to Worker/Mac/CPU.
Producer backing tracks are uploaded automatically to a private `<user>/anchor-backing` dataset and mounted into
the notebook at `/kaggle/input/anchor-backing/`.

**Worker GPU Pool (primary + backups).** Run `tools/cloud-gpu/server.py` on one or more CUDA GPU hosts
and set `ANCHOR_CLOUD_GPU_URLS` (comma-separated) or `ANCHOR_CLOUD_GPU_URL`, `ANCHOR_CLOUD_GPU_URL_2`,
`ANCHOR_CLOUD_GPU_URL_3` along with `ANCHOR_CLOUD_GPU_TOKEN` (and optional `_TOKEN_2`, `_TOKEN_3`).
Health checks pass if any endpoint is healthy, and mid-render failures automatically fail over to the next URL.

Then run [Set up and test a cloud GPU](https://github.com/Anchit-AI-Hustle/anchor-autopilot/actions/workflows/gpu-setup.yml)
for Hugging Face or Kaggle. It installs the worker and renders one take, which is attached to the run.

## When every GPU is out

GitHub's optimised CPU renders instead (`[music.renderers.cpu]`). That also happens automatically on `auto`
runs if cloud GPUs run out part-way through a song, or if the Mac is on battery/hot or falls asleep mid-song.
A run started by hand for one specific service (`huggingface`, `kaggle`, `worker`, `mac`) does not switch: it waits.

A song that is held keeps its sung takes as MP3s in the run's `held-<date>` artifact for 14 days.

## How it fits together

- `anchor/cloud_gpu.py` picks the service. `python -m anchor gpu-status` prints what is ready.
- `tools/gpu/worker.py` is the one renderer every service runs. It never uses a CPU.
- `tools/gpu/space/app.py` downloads and reads everything a take needs before it asks for the GPU, because only
  GPU time counts against the free minutes. A take's log line shows both: `ready_s` and `gpu_s`.
- `gpu-engine.yml` builds the CUDA engine; `worker.py` pins its sha256.

## Services that were checked and left out (2026-12-23)

- Colab: its [FAQ](https://research.google.com/colaboratory/faq.html) forbids serving other apps from a notebook.
- SageMaker Studio Lab: its [FAQ](https://studiolab.sagemaker.aws/faq) forbids production use and any access
  outside its own web page.
- [Lightning AI](https://lightning.ai/pricing), [Beam](https://www.beam.cloud/pricing) and
  [Saturn Cloud](https://saturncloud.io/plans/hosted/): their pages list no free GPU time.
- ModelScope [xGPU](https://www.modelscope.cn/docs/studios/xGPU): a beta that needs an approved application and
  publishes no quota.
- Modal: not wanted by the owner.
