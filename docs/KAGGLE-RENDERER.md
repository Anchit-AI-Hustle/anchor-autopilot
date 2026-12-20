# Rendering on Kaggle (the third path)

ANCHOR renders songs in three places:

| Renderer | What it is | Quality | How a run picks it |
|---|---|---|---|
| `mac` | Anchit's Mac, self-hosted runner, Metal | 4B XL DiT + 4B planner, 6 takes | the default (`auto`) while the Mac's heartbeat is under 20 min old |
| `cpu` | GitHub's CPU runner | 2B SFT DiT + 0.6B planner, 3 takes, about 1 h 50 min a take | only when asked for: `-f renderer=cpu` |
| `kaggle` | Kaggle Notebooks, 2x T4 16 GB | the same 4B XL DiT + 4B planner as the Mac, 5 takes | only when asked for: `-f renderer=kaggle` |

`auto` never picks Kaggle: it spends the free weekly GPU hours, so a run has to ask for it.
Nothing falls back to the CPU, and a Kaggle render that breaks fails the run instead of
quietly producing nothing.

## What one render does

1. the `make` job runs on GitHub's runner as usual (plan, drop date, reservation, release)
2. `tools/kaggle-render.py` writes a kernel (from `tools/kaggle/kernel.py`) and pushes it
   with the GPU on, `machine_shape: NvidiaTeslaT4`, internet on and the private models
   dataset attached
3. the kernel checks out the same commit, installs the dependencies, uses the CUDA build of
   `acestep.cpp` (from the dataset if it carries one, else it builds it once), links the
   models from the dataset, downloads the timbre references and runs
   `python -m anchor make --date <drop>`
4. the job pulls the song back into `build/<drop>` and checks it is whole before the release,
   Pages and YouTube steps run exactly as they do for a Mac render

The kernel writes `kernel-result.json` (`rc` 0 made, 3 held by the song gate). A crash, an
OOM or a 12 hour timeout leaves no result, and the job fails with the kernel's URL.

## Budget

Kaggle gives about 30 GPU hours a week. `tools/kaggle-render.py` refuses more than two renders
in a UTC day or ten in seven days, counting them in the `ANCHOR_KAGGLE_USES` repository
variable. One render is about 1.5 h.

## One-time setup (no Mac required)

1. **Create/verify a Kaggle account.** Kaggle requires a verified phone number before GPU access is enabled.
2. **Create a Kaggle API token:** Kaggle > Settings > API > *Create New Token*. Add the token values to the repository's GitHub Actions secrets as `KAGGLE_USERNAME` and `KAGGLE_KEY`. Never commit the token or paste it into chat.
3. **Create the private model dataset from GitHub Actions:** open Actions > *Prepare Kaggle free GPU* > Run workflow. Enter a dataset ID in the form `<your-kaggle-username>/anchor-models`. The workflow downloads the pinned ACE-Step GGUF files from Hugging Face and uploads them as a private Kaggle dataset; it does not need the Mac.
4. **Add the repository Actions variable** `KAGGLE_DATASET` with the exact dataset ID entered in step 3. The daily workflow checks this variable, the Kaggle credentials and the weekly usage budget before selecting Kaggle automatically.
5. **Optional copy/art integrations:** add `GEMINI_API_KEY`, `CF_ACCOUNT_ID`, `CF_API_TOKEN` and `POLLINATIONS_TOKEN` as Kaggle Notebook Secrets. Without these, the music render can still run, using the configured fallback copy/art paths.

The setup workflow only prepares the model dataset. It does not create a Kaggle account, verify a phone number or create an API token on the user's behalf.

## Running it

```
gh workflow run daily.yml -f renderer=kaggle -f date=2026-12-18
gh workflow run daily.yml -f renderer=kaggle            # whatever the day still needs
```

The kernel's log is at `https://www.kaggle.com/code/<user>/anchor-render-<date>`; the job's
own log shows the push, the poll and the pull.

## What is not proven yet

- No render has run on Kaggle from this repo: the path is built and its wiring tested, but the
  first real run is the proof. Expect the first run to take longer (it builds `acestep.cpp`
  with CUDA for the T4, about 10 min) and to report what it needed.
- The T4 build in the dataset is optional; without it every run builds the engine again.
- The kaggle CLI we tested (1.7.4.5) does not read `machine_shape`: `enable_gpu: true` gives the
  account's default accelerator, which the Kaggle UI shows as T4 x2. Open the kernel page once
  and check the accelerator the notebook ran on.
- Kaggle's terms allow personal, non-commercial data-science use and forbid server farming.
  One or two songs a day is far below that, but it is Anchit's account and his call.
