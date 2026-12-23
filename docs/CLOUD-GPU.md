# Cloud GPUs

Songs render on cloud GPUs. Each take goes to the first service that can take it; when one is out of quota
or broken, the take moves to the next and that service is left alone for the rest of the run.
With none left, GitHub's CPU renders.

| Order | Service | GPU | Free allowance | Needs |
|---|---|---|---|---|
| 1 | Hugging Face ZeroGPU | RTX Pro 6000 share, 48 GB | 5 GPU minutes a day, about 3 takes | a free account |
| 2 | Kaggle | T4, 16 GB | about 30 GPU hours a week | **personal, non-commercial use only** |
| 3 | Your own machine | any CUDA GPU of 16 GB or more | | `tools/cloud-gpu/README.md` |

Allowances checked on 2026-12-23:
[ZeroGPU](https://huggingface.co/docs/hub/spaces-zerogpu), [Kaggle](https://www.kaggle.com/docs/notebooks).

A service without its keys is skipped, so one is enough to start.

## Setup

Secrets and variables go in
[Settings → Secrets and variables → Actions](https://github.com/Anchit-AI-Hustle/anchor-autopilot/settings/secrets/actions).
Never paste them into a chat, an issue or a file.

**Hugging Face.**
1. Create a token with write access: https://huggingface.co/settings/tokens
2. Add the secret `HF_TOKEN`, and `ANCHOR_HF_SPACE` with `<user>/anchor-gpu` (a variable or a secret).

The free minutes cover about three takes, and a test uses the same minutes as the daily song.

**Kaggle.** Its [terms](https://www.kaggle.com/terms) allow only "personal, non-commercial use", so leave it out
if ANCHOR earns money. Otherwise create a key at https://www.kaggle.com/settings and add the secrets
`KAGGLE_USERNAME` and `KAGGLE_KEY`. It cannot sing over a backing track yet, which every song now needs, so for now
it passes each take on. Sending the backing as a private Kaggle dataset would solve that.

Then run [Set up and test a cloud GPU](https://github.com/Anchit-AI-Hustle/anchor-autopilot/actions/workflows/gpu-setup.yml)
for Hugging Face or Kaggle. It installs the worker and renders one take, which is attached to the run.

## When every service is out

GitHub's own CPU renders instead, slowly and with a smaller model (`[music.renderers.cpu]`). That also happens
when the GPUs run out part-way through a song: the next run takes the same slot on the CPU. The Mac is never used.
A run started by hand for one service does not switch: it waits.

A song that is held keeps its sung takes as MP3s in the run's `held-<date>` artifact for 14 days.

## How it fits together

- `anchor/cloud_gpu.py` picks the service. `python -m anchor gpu-status` prints what is ready.
- `tools/gpu/worker.py` is the one renderer every service runs. It never uses a CPU.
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
