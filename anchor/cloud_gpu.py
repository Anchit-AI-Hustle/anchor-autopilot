"""Free cloud GPU engine for ACE-Step 1.5 (Google Colab T4, Kaggle P100/T4, Lightning.ai L4).

Offloads 4B XL SFT + 4B LM generation completely off the user's Mac so the laptop never slows
down during renders, while keeping the exact same 4B flagship audio quality as the Mac GPU.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from .music import AceStepCpp
from .util import log


def health(url: str, token: str = "", timeout_s: float = 8.0) -> dict | None:
    """Return the worker's ``/health`` JSON dict if reachable and ready, else ``None``."""
    base = (url or "").strip().rstrip("/")
    if not base:
        return None
    req = urllib.request.Request(f"{base}/health", method="GET")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
            return data if data.get("ok") else None
    except Exception:  # noqa: BLE001
        return None


class CloudGpuAceStepEngine(AceStepCpp):
    """Remote ACE-Step 1.5 CUDA worker client (free Colab / Kaggle / Lightning.ai GPU).

    Inherits ``request()`` and ``reference()`` from ``AceStepCpp`` so the prompt, locked CoT
    flags, guidance, and genre-true timbre reference selection stay 100% identical to local GPU
    renders.
    """

    name = "acestep_cloud_gpu"
    built_in_run = True

    def __init__(self, endpoint_url: str, token: str = "", **kwargs):
        # bin_dir / models_dir live on the remote GPU worker, not locally
        kwargs.setdefault("bin_dir", ".")
        kwargs.setdefault("models_dir", ".")
        super().__init__(**kwargs)
        self.endpoint_url = (endpoint_url or "").strip().rstrip("/")
        self.token = (token or "").strip()

    def check(self) -> None:
        if not self.endpoint_url:
            raise RuntimeError("ANCHOR_CLOUD_GPU_URL is not set")
        info = health(self.endpoint_url, self.token)
        if not info:
            raise RuntimeError(f"cloud GPU worker at {self.endpoint_url} is offline or not ready")

    def generate(self, brief: dict, out_dir: Path) -> tuple[Path, dict]:
        self.check()
        out_dir.mkdir(parents=True, exist_ok=True)
        req_body = self.request(brief)
        (out_dir / "gen.json").write_text(json.dumps(req_body, indent=2))
        payload: dict = {"request": req_body}
        ref = self.reference(brief)
        if ref and ref.exists():
            payload["ref_name"] = ref.name
            payload["ref_b64"] = base64.b64encode(ref.read_bytes()).decode("ascii")
            log(f"cloud_gpu: sending timbre reference {ref.name}")

        body_bytes = json.dumps(payload).encode("utf-8")
        http_req = urllib.request.Request(
            f"{self.endpoint_url}/render",
            data=body_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        if self.token:
            http_req.add_header("Authorization", f"Bearer {self.token}")

        started = time.monotonic()
        try:
            with urllib.request.urlopen(http_req, timeout=self.timeout_s) as resp:
                wav_bytes = resp.read()
                gpu_name = resp.headers.get("X-Anchor-GPU", "cloud-gpu")
                lm_ms = resp.headers.get("X-Anchor-LM-Ms")
                dit_ms = resp.headers.get("X-Anchor-DiT-Ms")
        except urllib.error.HTTPError as exc:
            # Some reverse proxies close/reset the response stream after sending the status
            # (notably 401/403). Reading the body must never mask the original HTTP failure.
            try:
                detail = exc.read(300).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - preserve the HTTP status even on a broken body
                detail = "response body unavailable"
            raise RuntimeError(f"cloud GPU render failed ({exc.code}): {detail}") from exc
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"cloud GPU render error: {exc}") from exc

        if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF":
            raise RuntimeError(f"cloud GPU worker returned invalid WAV ({len(wav_bytes)} bytes)")

        raw = out_dir / "raw.wav"
        raw.write_bytes(wav_bytes)
        total_s = round(time.monotonic() - started, 1)
        stats: dict = {
            "engine": self.name,
            "model": self.dit_model,
            "steps": self.steps,
            "guidance": self.guidance,
            "gpu": gpu_name,
            "total_s": total_s,
        }
        if lm_ms and lm_ms.isdigit():
            stats["lm_ms"] = int(lm_ms)
        if dit_ms and dit_ms.isdigit():
            stats["dit_ms"] = int(dit_ms)
        if ref:
            stats["ref_audio"] = ref.name
        log(f"cloud_gpu: rendered on {gpu_name} in {total_s}s ({len(wav_bytes) // 1024} KB)")
        return raw, stats
