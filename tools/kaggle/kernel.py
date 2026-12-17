# ANCHOR on Kaggle: render one drop on the free GPU. Filled in and pushed by
# tools/kaggle-render.py, which replaces every bracketed placeholder below before the kernel is
# pushed, so this file is never run as it sits here.
#
# Why it exists (Anchit, 2026-12-18: "Do it then"): the Mac renders the good 4B model, but it
# drops offline and scheduled runs then wait; GitHub's CPU renders the smaller model far slower.
# A Kaggle Notebook gives 2x T4 for about 30 GPU hours a week with no card on file.
#
# It never pretends to have worked: a render that fails writes its reason into kernel-result.json
# and exits non-zero, and the make job reads that and fails the run.
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

DATE = "@@DATE@@"
SHA = "@@SHA@@"
REPO = "@@REPO@@"
HF_REPO = "@@HF_REPO@@"
DATASET = Path("@@DATASET@@")          # /kaggle/input/<dataset>, the private models dataset
MODEL_FILES = "@@MODEL_FILES@@".split()
NOQUEUE = "@@NOQUEUE@@".split()
RENDERER = "kaggle"
SECRETS = ("GEMINI_API_KEY", "CF_ACCOUNT_ID", "CF_API_TOKEN", "POLLINATIONS_TOKEN")
DEADLINE_H = 10                        # a Kaggle notebook stops at 12 h; leave room to zip up

WORK = Path("/kaggle/working")
SRC = WORK / "src"
BUILD = WORK / "build" / DATE
REF = WORK / "refs"
RESULT = WORK / "kernel-result.json"


def log(message):
    print(f"[anchor-kaggle] {message}", flush=True)


def run(cmd, **kw):
    log("+ " + " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def result(rc, note=""):
    """The one thing the make job reads: did this render a song (0), hold it (3) or break."""
    RESULT.write_text(json.dumps({"date": DATE, "sha": SHA, "rc": rc, "note": note}))
    log(f"result: rc={rc} {note}".strip())


def secrets():
    """Full-quality copy and art need the same keys the GitHub run has. They are Kaggle Secrets
    (Add-ons > Secrets, attached to this notebook); without them the song still renders, with
    template copy and fallback art, and the run says so."""
    try:
        from kaggle_secrets import UserSecretsClient

        client = UserSecretsClient()
    except Exception as exc:                                    # noqa: BLE001
        log(f"no Kaggle secrets ({str(exc)[:120]}): copy and art use the fallbacks")
        return
    got = []
    for name in SECRETS:
        try:
            os.environ[name] = client.get_secret(name)
            got.append(name)
        except Exception:                                       # noqa: BLE001
            pass
    log(f"secrets attached: {', '.join(got) or 'none (copy and art use the fallbacks)'}")


def clone():
    if not (SRC / ".git").exists():
        SRC.mkdir(parents=True, exist_ok=True)
        run(["git", "init", "-q", SRC])
        run(["git", "-C", SRC, "remote", "add", "origin", REPO])
    run(["git", "-C", SRC, "fetch", "-q", "--depth", "1", "origin", SHA])
    run(["git", "-C", SRC, "checkout", "-q", "--detach", "FETCH_HEAD"])
    log(f"checked out {SHA[:8]}")


def deps():
    for name in ("requirements.txt", "requirements-gate.txt", "requirements-lyrics.txt"):
        run([sys.executable, "-m", "pip", "install", "-q", "-r", SRC / name])
    if not shutil.which("ffmpeg"):
        run(["bash", SRC / "scripts" / "install-ffmpeg.sh"])


def engine():
    """ace-synth/ace-lm built for CUDA. The dataset may carry a build made for this GPU (fast
    path); otherwise it is built here once, about 10 min, and the next run reuses the dataset."""
    bin_dir = SRC / "vendor" / "acestep.cpp" / "build"
    prebuilt = DATASET / "acestep-build"
    if (prebuilt / "ace-synth").exists():
        bin_dir.mkdir(parents=True, exist_ok=True)
        for name in ("ace-synth", "ace-lm"):
            shutil.copy2(prebuilt / name, bin_dir / name)
            (bin_dir / name).chmod(0o755)
        log("using the prebuilt CUDA engine from the dataset")
        return bin_dir
    source = SRC / "vendor" / "acestep.cpp"
    if not (source / ".git").exists():
        source.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--recurse-submodules", os.environ["ACESTEP_CPP_REPO"], source])
    run(["git", "-C", source, "fetch", "-q", "--depth", "1", "origin", os.environ["ACESTEP_CPP_REF"]])
    run(["git", "-C", source, "checkout", "-q", os.environ["ACESTEP_CPP_REF"]])
    run(["git", "-C", source, "submodule", "update", "--init", "--recursive"])
    run(["cmake", "-S", source, "-B", bin_dir, "-DCMAKE_BUILD_TYPE=Release", "-DGGML_CUDA=ON"])
    run(["cmake", "--build", bin_dir, "--config", "Release", "-j", str(os.cpu_count()),
         "--target", "ace-synth", "ace-lm"])
    return bin_dir


def models():
    """The 4B XL DiT and 4B planner from the private dataset, never re-downloaded per run."""
    dest = SRC / "vendor" / "models"
    dest.mkdir(parents=True, exist_ok=True)
    for entry in MODEL_FILES:
        name, want = entry.split(":")
        want = int(want)
        have = DATASET / name
        if have.exists() and have.stat().st_size == want:
            if not (dest / name).exists():
                os.symlink(have, dest / name)
            continue
        log(f"{name} is not in {DATASET}: downloading it from {HF_REPO} for this run only")
        run(["curl", "-fL", "--retry", "5", "--retry-delay", "10", "-o", dest / name,
             f"https://huggingface.co/{HF_REPO}/resolve/main/{name}"])
        got = (dest / name).stat().st_size
        if got != want:
            raise RuntimeError(f"{name} is {got} bytes, expected {want}")
    return dest


def refs():
    """Anchit's own Suno songs, the timbre reference each take leans on ([music] reference_songs)."""
    import tomllib

    REF.mkdir(parents=True, exist_ok=True)
    profile = tomllib.load(open(SRC / "artist" / "anchor.toml", "rb"))
    for url in profile["music"].get("reference_songs", []):
        target = REF / os.path.basename(url.split("?")[0])
        if not target.exists():
            run(["curl", "-fsSL", "--retry", "3", "-o", target, url])
    return REF


def make(bin_dir, models_dir):
    BUILD.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "ANCHOR_RENDERER": RENDERER,
        "ACESTEP_BIN": str(bin_dir),
        "ACESTEP_MODELS": str(models_dir),
        "ACE_THREADS": str(os.cpu_count() or 2),
        "ANCHOR_VAE_CHUNK": "1024",
        "ANCHOR_REF_DIR": str(REF),
        "ANCHOR_SEED_SALT": os.environ.get("ANCHOR_SEED_SALT") or SHA,
        "ANCHOR_MAKE_DEADLINE": str(int(time.time() + DEADLINE_H * 3600)),
    }
    log(f"rendering {DATE} on {RENDERER} (deadline in {DEADLINE_H} h)")
    proc = subprocess.run([sys.executable, "-m", "anchor", "make", "--date", DATE,
                           "--out", str(BUILD), *NOQUEUE], cwd=SRC, env=env)
    return proc.returncode


def main():
    started = time.time()
    try:
        log(f"python {sys.version.split()[0]}, {os.cpu_count()} cores, date {DATE}, sha {SHA[:8]}")
        secrets()
        clone()
        deps()
        bin_dir = engine()
        models_dir = models()
        refs()
        rc = make(bin_dir, models_dir)
    except Exception as exc:                                    # noqa: BLE001
        result(1, f"{type(exc).__name__}: {str(exc)[:400]}")
        raise
    result(rc, f"{int(time.time() - started)} s")
    if rc in (0, 3):
        return 0
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
