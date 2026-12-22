# Cloud GPUs

Songs render on cloud GPUs. Each take goes to the first service that can take it; when one is out of quota
or broken, the take moves to the next and that service is left alone for the rest of the run.
With none left, GitHub's CPU renders.

| Order | Service | GPU | Free allowance | Needs |
|---|---|---|---|---|
| 1 | Modal | A10, 24 GB | 30 USD credit a month | a card on file |
| 2 | Hugging Face ZeroGPU | RTX Pro 6000 share, 48 GB | 5 GPU minutes a day, about 5 takes | a free account |
| 3 | Kaggle | T4, 16 GB | about 30 GPU hours a week | **personal, non-commercial use only** |
| 4 | Your own machine | any CUDA GPU of 16 GB or more | | `tools/cloud-gpu/README.md` |

Allowances checked on 2026-12-22: [Modal](https://modal.com/pricing),
[ZeroGPU](https://huggingface.co/docs/hub/spaces-zerogpu), [Kaggle](https://www.kaggle.com/docs/notebooks).

A service without its keys is skipped, so one is enough to start.

## Setup

Secrets and variables go in
[Settings → Secrets and variables → Actions](https://github.com/Anchit-AI-Hustle/anchor-autopilot/settings/secrets/actions).
Never paste them into a chat, an issue or a file.

**Modal.** Modal charges the card once the credit is used. The app stops itself at 25 USD in any 31 days
(`CAP_USD` in `tools/gpu/modal_app.py`); set a spend limit in Modal as well, because that cap is only an estimate.
1. Create an account and add a card: https://modal.com/settings/billing
2. Create a token: https://modal.com/settings/tokens
3. Add the secrets `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET`.

**Hugging Face.**
1. Create a token with write access: https://huggingface.co/settings/tokens
2. Add the secret `HF_TOKEN`, and the *variable* `ANCHOR_HF_SPACE` with `<user>/anchor-gpu`.

**Kaggle.** Its [terms](https://www.kaggle.com/terms) allow only "personal, non-commercial use", so leave it out
if ANCHOR earns money. Otherwise create a key at https://www.kaggle.com/settings and add the secrets
`KAGGLE_USERNAME` and `KAGGLE_KEY`. It cannot render over a backing track.

Then run [Set up and test a cloud GPU](https://github.com/Anchit-AI-Hustle/anchor-autopilot/actions/workflows/gpu-setup.yml)
once per service. It installs the worker and renders one take, which is attached to the run. `failover` gives
Modal a wrong key on purpose and checks that the take moves on.

## When every service is out

GitHub's own CPU renders instead, slowly and with a smaller model (`[music.renderers.cpu]`). That also happens
when the GPUs run out part-way through a song: the next run takes the same slot on the CPU. The Mac is never used.
A run started by hand for one service does not switch: it waits.

## How it fits together

- `anchor/cloud_gpu.py` picks the service. `python -m anchor gpu-status` prints what is ready.
- `tools/gpu/worker.py` is the one renderer every service runs. It never uses a CPU.
- `gpu-engine.yml` builds the CUDA engine; `worker.py` pins its sha256.
- Colab is not used: its [FAQ](https://research.google.com/colaboratory/faq.html) forbids serving other
  apps from a notebook.
