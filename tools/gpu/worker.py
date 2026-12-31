#!/usr/bin/env python3
"""Render one take on whatever CUDA GPU this runs on. Standard library only.

Every provider runs this same file: the Hugging Face Space (space/app.py)
and Kaggle (sent as the kernel), so a take is the same take wherever it renders.

  ensure(root)            the engine, the CUDA runtime and the 4B models, downloaded once and verified
  ready(payload, root)    what a render needs, fetched and in memory before the GPU's clock starts
  render(payload, root)   payload {"request": {...}, "ref_url": "https://...", "src_name": "backing.mp3",
                          "src_b64": "..."} -> (wav path, stats); only the request is required

It never renders on a CPU: GGML_BACKEND=CUDA0 makes the engine stop when it finds no GPU.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

# built by .github/workflows/gpu-engine.yml from acestep.cpp c9045e2 with CUDA 12.8
ENGINE_URL = ("https://github.com/Anchit-AI-Hustle/anchor-autopilot/releases/download/"
              "gpu-engine-c9045e2-cu128/ace-cuda.tar.gz")
ENGINE_SHA256 = "74d8b141962ec7bdb68b8b3b861df49cf7398fd93af7523984c27c4bdeb9c57a"
CUDA_LIBS = ["nvidia-cuda-runtime-cu12==12.8.90", "nvidia-cublas-cu12==12.8.4.1", "nvidia-nccl-cu12==2.27.7"]
MODELS_URL = "https://huggingface.co/Serveurperso/ACE-Step-1.5-GGUF/resolve/main/"
MODELS = {
    "acestep-v15-xl-sft-Q8_0.gguf": 5305828704,
    "acestep-v15-xl-base-Q8_0.gguf": 5305828704,      # lego (a track over a backing) is a base-model task
    "acestep-5Hz-lm-4B-Q8_0.gguf": 4457323648,
    "Qwen3-Embedding-0.6B-Q8_0.gguf": 784144960,
    "vae-BF16.gguf": 337420928,
}


def log(message: str) -> None:
    print(f"[anchor-gpu] {message}", flush=True)


def fetch(url: str, dest: Path, tries: int = 4) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=60) as src, open(part, "wb") as out:
                shutil.copyfileobj(src, out, 8 << 20)
            part.replace(dest)
            return
        except OSError as exc:
            if attempt == tries - 1:
                raise RuntimeError(f"could not download {url}: {exc}") from exc
            time.sleep(5 * (attempt + 1))


def engine_dir(root: Path) -> Path:
    return Path(root) / f"engine-{ENGINE_SHA256[:12]}"      # a new build never reuses an old one


def needed_models(request: dict | None = None) -> list[str]:
    """Only the GGUF models this request actually uses (skips unused 5.3 GB xl-base on full renders)."""
    if not request:
        return list(MODELS)
    names = {f"{str(request[k]).removesuffix('.gguf')}.gguf" for k in ("lm_model", "synth_model") if request.get(k)}
    names |= {"Qwen3-Embedding-0.6B-Q8_0.gguf", "vae-BF16.gguf"}
    return [m for m in MODELS if m in names]


def _find_cached(name: str, size: int | None, dirs: list[Path]) -> Path | None:
    for d in dirs:
        candidate = d / name
        if candidate.is_file() and (size is None or candidate.stat().st_size == size):
            return candidate
    return None


def _default_cache_dirs() -> list[Path]:
    kaggle_in = Path("/kaggle/input")
    if kaggle_in.is_dir():
        return sorted(p for p in kaggle_in.iterdir() if p.is_dir())
    return []


def ensure(root: Path, need: list[str] | None = None, model_dirs: list[Path] | None = None) -> None:
    root = Path(root)
    cache_dirs = list(model_dirs) if model_dirs is not None else _default_cache_dirs()
    engine = engine_dir(root)
    if not engine.exists():
        cached_archive = _find_cached("ace-cuda.tar.gz", None, cache_dirs)
        archive = cached_archive or (root / "ace-cuda.tar.gz")
        if not cached_archive:
            fetch(ENGINE_URL, archive)
        got = hashlib.sha256(archive.read_bytes()).hexdigest()
        if got != ENGINE_SHA256:
            raise RuntimeError(f"the engine download is not the pinned build (sha256 {got})")
        part = engine.with_name(engine.name + ".part")
        shutil.rmtree(part, ignore_errors=True)
        with tarfile.open(archive) as tar:
            tar.extractall(part, filter="data")
        for name in ("ace-lm", "ace-synth"):
            (part / name).chmod(0o755)
        part.rename(engine)
        if not cached_archive:
            archive.unlink()
    if not (root / "libs" / "nvidia").is_dir():
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-deps", "--target",
                        str(root / "libs"), *CUDA_LIBS], check=True)
    want = list(MODELS) if need is None else [m for m in need if m in MODELS]
    (root / "models").mkdir(parents=True, exist_ok=True)
    for name in want:
        size = MODELS[name]
        path = root / "models" / name
        if path.exists() and path.stat().st_size == size:
            continue
        cached = _find_cached(name, size, cache_dirs)
        if cached is not None:
            if path.exists() or path.is_symlink():
                path.unlink()
            path.symlink_to(cached)
            log(f"using cached {name} from {cached.parent.name}")
            continue
        log(f"downloading {name}")
        fetch(MODELS_URL + name, path)
        if path.stat().st_size != size:
            raise RuntimeError(f"{name} is {path.stat().st_size} bytes, expected {size}")


def _ref_name(url: str) -> str:
    if not url.startswith("https://"):
        raise ValueError("ref_url must be https")
    return "ref" + (Path(url.split("?")[0]).suffix or ".mp3")


def ready(payload: dict, root: Path, folder: Path) -> dict:
    """The payload with its reference already downloaded to folder, and the engine and the models it
    names read once, so they load from memory. Neither needs a GPU, and GPU seconds are what runs
    out: on 2026-12-25 one take held the GPU for 122 s and the models worked for 15 of them."""
    request = payload["request"]
    names = {f"{str(request[k]).removesuffix('.gguf')}.gguf" for k in ("lm_model", "synth_model") if request.get(k)}
    names |= {"Qwen3-Embedding-0.6B-Q8_0.gguf", "vae-BF16.gguf"}
    root = Path(root)
    files = [root / "models" / name for name in sorted(names)]
    files += [p for part in (engine_dir(root), root / "libs") for p in part.rglob("*")]
    for path in files:
        if path.is_file():
            with open(path, "rb", buffering=0) as f:
                while f.read(16 << 20):
                    pass
    if not payload.get("ref_url"):
        return payload
    ref = Path(folder) / _ref_name(payload["ref_url"])
    fetch(payload["ref_url"], ref)
    return {**payload, "ref_url": None, "ref_path": str(ref)}


def _run(cmd: list, cwd: Path, root: Path, timeout: float) -> str:
    libs = sorted(str(p) for p in (root / "libs" / "nvidia").glob("*/lib"))
    env = {**os.environ, "GGML_BACKEND": "CUDA0",
           "LD_LIBRARY_PATH": ":".join([*libs, os.environ.get("LD_LIBRARY_PATH", "")])}
    proc = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, text=True, timeout=timeout,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} exited {proc.returncode}: {proc.stdout[-600:]}")
    return proc.stdout


def _ms(text: str, pattern: str) -> int | None:
    found = re.findall(pattern, text)
    return round(float(found[-1])) if found else None


def join(wavs: list[Path], out: Path) -> Path:
    """Takes of one length, one after the other in one file: the services hand back a single WAV."""
    with wave.open(str(out), "wb") as to:
        for i, path in enumerate(wavs):
            with wave.open(str(path), "rb") as src:
                if i == 0:
                    to.setparams(src.getparams())
                    n = src.getnframes()
                elif src.getnframes() != n:
                    raise RuntimeError(f"{path.name} is not as long as {wavs[0].name}")
                to.writeframes(src.readframes(n))
    return out


def gpu_name() -> str:
    try:
        return subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.total",
                                        "--format=csv,noheader"], text=True, timeout=10).splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        return "unknown GPU"


def render(payload: dict, root: Path, timeout: float = 1500) -> tuple[Path, dict]:
    """One take. The caller owns (and removes) the folder the WAV is in."""
    root = Path(root)
    work = Path(tempfile.mkdtemp(prefix="anchor-take-"))
    started = time.monotonic()
    try:
        request = payload["request"]
        (work / "gen.json").write_text(json.dumps(request))
        models, engine = root / "models", engine_dir(root)
        stats = {"gpu": gpu_name()}
        synth_input = "gen.json"
        if request.get("lm_model"):
            out = _run([engine / "ace-lm", "--models", models, "--request", "gen.json"], work, root, timeout)
            stats["lm_ms"] = _ms(out, r"\[Ace-LM\] Total (\d+)ms")
            synth_input = "gen0.json"
        cmd = [engine / "ace-synth", "--models", models, "--request", synth_input,
               "--vae-chunk", str(payload.get("vae_chunk") or 1024), "--vae-overlap", "64"]
        if payload.get("ref_url"):
            ref = work / _ref_name(payload["ref_url"])
            fetch(payload["ref_url"], ref)
            cmd += ["--ref-audio", ref]
        elif payload.get("ref_path"):
            cmd += ["--ref-audio", payload["ref_path"]]
        if payload.get("src_b64"):
            src = work / ("src-" + Path(payload["src_name"]).name)
            src.write_bytes(base64.b64decode(payload["src_b64"]))
            cmd += ["--src-audio", src]
        elif payload.get("src_path"):
            src = Path(payload["src_path"])
            if not src.exists():
                raise FileNotFoundError(f"src_path not found: {src}")
            cmd += ["--src-audio", src]
        out = _run(cmd, work, root, timeout)
        stats["dit_ms"] = _ms(out, r"\[DiT-Generate\] Total: ([\d.]+) ms")
        stats["vae_ms"] = _ms(out, r"Decode: ([\d.]+) ms")
        wavs = sorted(work.glob("gen*.wav"))
        if not wavs:
            raise RuntimeError(f"ace-synth wrote no WAV: {out[-400:]}")
        # synth_batch_size takes, sung in one pass of the GPU: joined, and "batch" says how many
        batch = len(wavs) if int(request.get("synth_batch_size") or 1) > 1 else 1
        wav = join(wavs, work / "takes.wav") if batch > 1 else wavs[0]
        stats["batch"] = batch if batch > 1 else None
        stats["gpu_s"] = round(time.monotonic() - started, 1)
        return wav, stats
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
