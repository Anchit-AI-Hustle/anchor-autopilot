#!/usr/bin/env python3
"""Render one ANCHOR drop on Kaggle's free GPU (Anchit, 2026-12-18: "Do it then").

The third rendering path beside the Mac (self-hosted, label anchor-mac) and GitHub's CPU.
It is an explicit opt-in - ``-f renderer=kaggle`` - and ``auto`` never picks it.

Kaggle Notebooks give 2x T4 16 GB, about 30 GPU hours a week and 12 hour runs, with no card
on file, and the kaggle CLI pushes a kernel headlessly and pulls its output back, so the make
job can drive it like a local render:

  1. writes the kernel (tools/kaggle/kernel.py, filled in) and its kernel-metadata.json:
     GPU on, machine_shape NvidiaTeslaT4, internet on, the private models dataset attached
  2. ``kaggle kernels push``, then ``kaggle kernels status`` until it ends
  3. ``kaggle kernels output`` into build/<date> and checks the drop is whole

It fails loudly: a kernel that errors, times out or comes back without a song exits non-zero,
which fails the make job and the run. Nothing here falls back to the CPU and nothing here
signs up, accepts Kaggle's terms or creates an account - without KAGGLE_USERNAME/KAGGLE_KEY
it names what is missing and stops.

Usage (in the make job):
    python tools/kaggle-render.py --mode check          # is a render inside the weekly budget
    python tools/kaggle-render.py --mode render --date 2026-12-18 --out build/2026-12-18
    python tools/kaggle-render.py --mode build-dataset  # one-time: upload the models
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KERNEL_SRC = ROOT / "tools" / "kaggle" / "kernel.py"
HF_REPO = "Serveurperso/ACE-Step-1.5-GGUF"
# the 4B XL DiT and the 4B planner, the models the Mac renders with ([music.renderers.kaggle]).
# file:bytes, the same sizes daily.yml checks after a download.
MODEL_FILES = [
    ("acestep-v15-xl-sft-Q8_0.gguf", 5305828704),
    ("acestep-5Hz-lm-4B-Q8_0.gguf", 4457323648),
    ("Qwen3-Embedding-0.6B-Q8_0.gguf", 784144960),
    ("vae-BF16.gguf", 337420928),
]
KERNEL_SLUG = "anchor-render"
MAX_PER_DAY = 2          # one or two renders a day: the weekly cap is never near
MAX_PER_WEEK = 10        # 30 GPU hours a week, a render is about 1.5 h
USES_VAR = "ANCHOR_KAGGLE_USES"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name) or default


def error(message: str) -> None:
    print(f"::error::{message}", flush=True)


def log(message: str) -> None:
    print(f"[kaggle-render] {message}", flush=True)


def die(message: str, code: int = 1) -> "None":
    error(message)
    print(message, file=sys.stderr, flush=True)
    raise SystemExit(code)


def kaggle_cmd() -> list[str]:
    """The kaggle CLI. The pip package has no ``__main__``, so ``python -m kaggle`` does not run:
    without the console script this stops instead of pretending to have pushed anything."""
    exe = shutil.which("kaggle")
    if not exe:
        die("the kaggle CLI is not installed on this runner (pip install kaggle); nothing was "
            "pushed and nothing was rendered")
    return [exe]


def kaggle(args: list[str], *, check: bool = True, timeout: int | None = None) -> subprocess.CompletedProcess:
    cmd = [*kaggle_cmd(), *args]
    log("+ " + " ".join(cmd))
    return subprocess.run(cmd, capture_output=True, text=True, check=check, timeout=timeout)


def credentials() -> tuple[str, str]:
    user, key = env("KAGGLE_USERNAME"), env("KAGGLE_KEY")
    if not user or not key:
        die("Kaggle credentials are missing: add the repository secrets KAGGLE_USERNAME and "
            "KAGGLE_KEY (Kaggle > Settings > Create New Token). Nothing was pushed and nothing "
            "was rendered; see docs/KAGGLE-RENDERER.md for the one-time setup.")
    return user, key


def dataset_slug() -> str:
    """owner/dataset of the private models dataset, e.g. anchit-tandon/anchor-models."""
    slug = env("KAGGLE_DATASET") or env("KAGGLE_MODELS_DATASET")
    if not slug or "/" not in slug:
        die("KAGGLE_DATASET is not set (owner/dataset, e.g. anchit-tandon/anchor-models): the "
            "models live in a private Kaggle Dataset so every render does not download them "
            "again. Build it once with --mode build-dataset, then set the repository variable.")
    return slug.strip().strip("/")


# --------------------------------------------------------------------------- budget

def uses() -> list[str]:
    out = subprocess.run(["gh", "variable", "get", USES_VAR], capture_output=True, text=True)
    if out.returncode != 0:
        return []
    return [d for d in out.stdout.split() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)]


def save_uses(days: list[str]) -> None:
    body = " ".join(days[-60:]) or "none"
    subprocess.run(["gh", "variable", "set", USES_VAR, "--body", body], capture_output=True, text=True)


def budget_refusal(days: list[str], today: str) -> str:
    """Why this render is over the weekly budget, or "" when it fits. One or two renders a day,
    ten a week: Kaggle gives about 30 GPU hours a week and a render is about 1.5 h."""
    week_ago = (dt.date.fromisoformat(today) - dt.timedelta(days=6)).isoformat()
    per_day = sum(1 for d in days if d == today)
    per_week = sum(1 for d in days if week_ago <= d <= today)
    if per_day >= MAX_PER_DAY:
        return f"{per_day} renders already today ({MAX_PER_DAY} a day is the limit)"
    if per_week >= MAX_PER_WEEK:
        return f"{per_week} renders in the last 7 days ({MAX_PER_WEEK} is the limit)"
    return ""


def mode_check() -> None:
    credentials()
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    days = uses()
    why = budget_refusal(days, today)
    if why:
        log(f"over budget: {why}")
        print("no")
        return
    print("yes")


# --------------------------------------------------------------------------- kernel

def kernel_slug(date: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", f"{KERNEL_SLUG}-{date.lower()}").strip("-")


def metadata(user: str, date: str) -> dict:
    """kernel-metadata.json: GPU, 2x T4, internet (the timbre references), the models dataset."""
    slug = kernel_slug(date)
    return {
        "id": f"{user}/{slug}",
        "title": f"ANCHOR render {date}",
        "code_file": "kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_tpu": False,
        "enable_internet": True,
        "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [dataset_slug()],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }


def kernel_text(date: str, sha: str, repo: str, noqueue: str = "") -> str:
    text = KERNEL_SRC.read_text()
    models = " ".join(f"{name}:{size}" for name, size in MODEL_FILES)
    for token, value in {
        "@@DATE@@": date,
        "@@SHA@@": sha,
        "@@REPO@@": repo,
        "@@HF_REPO@@": HF_REPO,
        "@@MODEL_FILES@@": models,
        # a dataset mounts at /kaggle/input/<dataset name>, without its owner
        "@@DATASET@@": f"/kaggle/input/{dataset_slug().split('/')[-1]}",
        "@@NOQUEUE@@": noqueue,
    }.items():
        text = text.replace(token, value)
    if "@@" in text:
        die(f"tools/kaggle/kernel.py still holds a placeholder: {re.findall(r'@@[A-Z_]+@@', text)}")
    return text


def write_kernel(workdir: Path, user: str, date: str, sha: str, repo: str, noqueue: str = "") -> str:
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "kernel.py").write_text(kernel_text(date, sha, repo, noqueue))
    (workdir / "kernel-metadata.json").write_text(json.dumps(metadata(user, date), indent=2) + "\n")
    return f"{user}/{kernel_slug(date)}"


def parse_status(text: str) -> str:
    """The CLI prints '<owner>/<kernel> has status "KernelWorkerStatus.COMPLETE"'; a different
    build may print the bare word, so match on the name itself."""
    for name in ("COMPLETE", "ERROR", "CANCEL_ACKNOWLEDGED", "CANCEL_REQUESTED", "RUNNING", "QUEUED"):
        if re.search(rf"\b{name}\b", text):
            return name
    return "UNKNOWN"


def kernel_status(slug: str) -> str:
    out = kaggle(["kernels", "status", slug], check=False)
    text = (out.stdout or "") + (out.stderr or "")
    status = parse_status(text)
    if status == "UNKNOWN" and out.returncode != 0:
        die(f"could not read the kernel status of {slug}: {text.strip()[:300]}")
    return status


def wait_for_kernel(slug: str, timeout_min: int) -> str:
    """COMPLETE, ERROR or TIMEOUT. Kaggle runs a notebook for at most 12 h; the GitHub job's own
    limit sits under that, so a stuck kernel is reported here rather than killing the runner."""
    deadline = time.time() + timeout_min * 60
    status = "UNKNOWN"
    while time.time() < deadline:
        status = kernel_status(slug)
        log(f"{slug}: {status}")
        if status in ("COMPLETE", "ERROR", "CANCEL_ACKNOWLEDGED", "CANCEL_REQUESTED"):
            return status
        time.sleep(60)
    return "TIMEOUT"


def pull_output(slug: str, out_dir: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        res = kaggle(["kernels", "output", slug, "-p", tmp], check=False, timeout=3600)
        if res.returncode != 0:
            die(f"could not pull the kernel output of {slug}: {(res.stderr or res.stdout).strip()[:300]}")
        got = Path(tmp) / "build" / out_dir.name
        if not got.is_dir():
            die(f"the kernel of {slug} produced no build/{out_dir.name} (its log is on "
                f"https://www.kaggle.com/code/{slug}); nothing was rendered")
        out_dir.parent.mkdir(parents=True, exist_ok=True)
        if out_dir.exists():
            shutil.rmtree(out_dir)
        shutil.copytree(got, out_dir)
        result = Path(tmp) / "kernel-result.json"
        if result.exists():
            (out_dir.parent / "kernel-result.json").write_text(result.read_text())


def verify_drop(out_dir: Path) -> None:
    """The drop is whole: meta.json plus every file it names. A half-pulled drop must never reach
    the release step, where it would post a song with no video."""
    meta_path = out_dir / "meta.json"
    if not meta_path.exists():
        die(f"{out_dir} has no meta.json: the Kaggle render did not finish a song")
    meta = json.loads(meta_path.read_text())
    files = meta.get("files") or {}
    # "base" is the drop's file stem (the release step builds <base>.mp3 from it), not a file
    missing = [name for key, name in files.items()
               if key != "base" and name and not (out_dir / name).exists()]
    if missing:
        die(f"{out_dir} is missing {', '.join(missing)}: the Kaggle render came back incomplete")


def render(date: str, out: Path, timeout_min: int, repo_dir: Path, noqueue: str = "") -> int:
    """Push the kernel, wait, pull. Returns the drop's exit code: 0 made, 3 held by the song gate."""
    user, _ = credentials()
    dataset_slug()  # fails early, before anything is pushed
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    why = budget_refusal(uses(), today)
    if why:
        die(f"not rendering on Kaggle: {why}. Run it on the Mac, or wait: the weekly GPU budget "
            "is what keeps this path free.")
    sha = env("GITHUB_SHA") or subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    if not sha:
        die("no commit to render: GITHUB_SHA is empty")
    repo = env("GITHUB_REPOSITORY", "Anchit-AI-Hustle/anchor-autopilot")
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        slug = write_kernel(workdir, user, date, sha, repo, noqueue)
        log(f"pushing {slug} (commit {sha[:8]}, {dataset_slug()})")
        # -t caps the kernel's own run time: a runaway render stops instead of holding a worker
        res = kaggle(["kernels", "push", "-p", str(workdir), "-t",
                      str(min(timeout_min * 60, 43200))], check=False)
        if res.returncode != 0:
            die(f"kaggle kernels push failed: {(res.stderr or res.stdout).strip()[:400]}")
        save_uses([*uses(), today])
        status = wait_for_kernel(slug, timeout_min)
        if status != "COMPLETE":
            die(f"the Kaggle kernel ended {status} (log: https://www.kaggle.com/code/{slug}). "
                "Nothing was posted and nothing fell back to the CPU.")
        pull_output(slug, out)
    result_path = out.parent / "kernel-result.json"
    rc = 0
    if result_path.exists():
        rc = int(json.loads(result_path.read_text()).get("rc") or 0)
    if rc == 3:
        log(f"{date}: held by the song gate on Kaggle (nothing posted)")
        return 3
    if rc != 0:
        die(f"the Kaggle render of {date} exited {rc}: the kernel log is on "
            f"https://www.kaggle.com/code/{user}/{kernel_slug(date)}")
    verify_drop(out)
    log(f"{date}: rendered on Kaggle into {out}")
    return 0


# --------------------------------------------------------------------------- dataset

def mode_build_dataset(workdir: Path) -> None:
    """One-time: the four model files as a private Kaggle Dataset, so a render never downloads
    them again. Run it where the files already are (the Mac keeps them in ~/anchor-gpu/models)."""
    credentials()
    source = Path(env("ANCHOR_MODEL_DIR", str(Path.home() / "anchor-gpu" / "models")))
    workdir.mkdir(parents=True, exist_ok=True)
    for name, size in MODEL_FILES:
        have = source / name
        if not have.exists() or (size and have.stat().st_size != size):
            log(f"downloading {name} ({size} bytes)")
            subprocess.run(["curl", "-fL", "--retry", "5", "-o", str(workdir / name),
                            f"https://huggingface.co/{HF_REPO}/resolve/main/{name}"], check=True)
        else:
            log(f"using {have}")
            os.symlink(have, workdir / name)
    meta = {"title": "anchor-models", "id": dataset_slug(), "licenses": [{"name": "MIT"}]}
    (workdir / "dataset-metadata.json").write_text(json.dumps(meta, indent=2) + "\n")
    res = kaggle(["datasets", "create", "-p", str(workdir), "--dir-mode", "zip"], check=False)
    if res.returncode != 0:
        die(f"kaggle datasets create failed: {(res.stderr or res.stdout).strip()[:400]}")
    log(f"dataset {dataset_slug()} is ready; set the repository variable KAGGLE_DATASET={dataset_slug()}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=["render", "check", "build-dataset"], default="render")
    ap.add_argument("--date", default="", help="drop id to render, YYYY-MM-DD[-N]")
    ap.add_argument("--out", default="", help="where the drop lands (default build/<date>)")
    ap.add_argument("--repo-dir", default=str(ROOT), help="the checkout whose commit renders")
    ap.add_argument("--no-queue", action="store_true",
                    help="never take a queued Suno song (only the first song of a plan may)")
    ap.add_argument("--timeout-min", type=int, default=660,
                    help="how long to wait for the kernel (Kaggle stops at 12 h)")
    args = ap.parse_args(argv)
    if args.mode == "check":
        mode_check()
        return 0
    if args.mode == "build-dataset":
        with tempfile.TemporaryDirectory() as tmp:
            mode_build_dataset(Path(tmp))
        return 0
    if not args.date:
        die("--date is required to render")
    out = Path(args.out or f"build/{args.date}")
    return render(args.date, out, args.timeout_min, Path(args.repo_dir),
                  "--no-queue" if args.no_queue else "")


if __name__ == "__main__":
    raise SystemExit(main())
