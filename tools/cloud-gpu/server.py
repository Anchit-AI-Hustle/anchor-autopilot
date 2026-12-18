#!/usr/bin/env python3
"""Zero-dependency HTTP worker for free cloud GPUs (Google Colab T4, Kaggle P100/T4, Lightning.ai L4).

Runs CUDA-compiled ``ace-lm`` + ``ace-synth`` from ``acestep.cpp`` and serves:
  - ``GET  /health`` -> JSON GPU & model status
  - ``POST /render`` -> accepts ``{"request": {...}, "ref_name"?: str, "ref_b64"?: str}``,
                        returns 16-bit WAV audio + timing headers.

Environment variables:
  ACESTEP_BIN            Path containing ace-synth and ace-lm (default: ./acestep.cpp/build)
  ACESTEP_MODELS         Path containing GGUF models (default: ./models)
  ANCHOR_CLOUD_GPU_TOKEN Optional Bearer token required on /render (recommended!)
  PORT                   Listen port (default: 8787)
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BIN_DIR = Path(os.environ.get("ACESTEP_BIN", "acestep.cpp/build")).expanduser().resolve()
MODELS_DIR = Path(os.environ.get("ACESTEP_MODELS", "models")).expanduser().resolve()
TOKEN = os.environ.get("ANCHOR_CLOUD_GPU_TOKEN", "").strip()
PORT = int(os.environ.get("PORT", "8787"))
RENDER_LOCK = threading.Lock()


def _gpu_name() -> str:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            text=True,
            timeout=5,
        ).strip()
        return out.splitlines()[0] if out else "cuda-gpu"
    except Exception:  # noqa: BLE001
        return "unknown-gpu"


def _ms(text: str, pattern: str) -> str:
    m = re.search(pattern, text or "")
    return m.group(1) if m else ""


def _ready() -> tuple[bool, list[str]]:
    missing = [str(p) for p in (BIN_DIR / "ace-synth", BIN_DIR / "ace-lm") if not p.exists()]
    if not MODELS_DIR.is_dir() or not any(MODELS_DIR.glob("*.gguf")):
        missing.append(f"gguf models in {MODELS_DIR}")
    return (not missing), missing


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _auth_ok(self) -> bool:
        if not TOKEN:
            return True
        return self.headers.get("Authorization", "").strip() == f"Bearer {TOKEN}"

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/health":
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        ok, missing = _ready()
        self._send_json(200 if ok else 503, {
            "ok": ok,
            "gpu": _gpu_name(),
            "missing": missing,
            "busy": RENDER_LOCK.locked(),
        })

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/render":
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        if not self._auth_ok():
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return
        ok, missing = _ready()
        if not ok:
            self._send_json(503, {"ok": False, "error": f"worker not ready: {missing}"})
            return

        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            req = body["request"]
        except Exception as exc:  # noqa: BLE001
            self._send_json(400, {"ok": False, "error": f"bad json: {exc}"})
            return

        with RENDER_LOCK, tempfile.TemporaryDirectory(prefix="anchor-gpu-") as td:
            work = Path(td)
            req_path = work / "gen.json"
            req_path.write_text(json.dumps(req, indent=2))
            synth_input = req_path.name
            lm_ms, dit_ms = "", ""
            t0 = time.monotonic()

            if req.get("lm_model"):
                p = subprocess.run(
                    [str(BIN_DIR / "ace-lm"), "--models", str(MODELS_DIR), "--request", req_path.name],
                    cwd=work, capture_output=True, text=True, timeout=600,
                )
                if p.returncode != 0 or not (work / "gen0.json").exists():
                    self._send_json(500, {"ok": False, "error": f"ace-lm failed: {(p.stderr or p.stdout)[-400:]}"})
                    return
                lm_ms = _ms(p.stdout, r"\[Ace-LM\] Total (\d+)ms")
                synth_input = "gen0.json"

            cmd = [
                str(BIN_DIR / "ace-synth"),
                "--models", str(MODELS_DIR),
                "--request", synth_input,
                "--vae-chunk", os.environ.get("ANCHOR_VAE_CHUNK", "512"),
            ]
            if body.get("ref_b64"):
                ref_name = Path(body.get("ref_name") or "ref.mp3").name
                ref_path = work / ref_name
                ref_path.write_bytes(base64.b64decode(body["ref_b64"]))
                cmd += ["--ref-audio", str(ref_path)]

            p = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=1800)
            wavs = sorted(work.glob("*.wav"))
            if p.returncode != 0 or not wavs:
                self._send_json(500, {"ok": False, "error": f"ace-synth failed: {(p.stderr or p.stdout)[-400:]}"})
                return
            dit_ms = _ms(p.stdout, r"\[Ace-Synth\] Total (\d+)ms")
            wav_bytes = wavs[0].read_bytes()
            elapsed = round(time.monotonic() - t0, 1)
            print(f"[anchor-cloud-gpu] rendered {len(wav_bytes) // 1024} KB in {elapsed}s (lm={lm_ms}ms dit={dit_ms}ms)", flush=True)

            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(wav_bytes)))
            self.send_header("X-Anchor-GPU", _gpu_name())
            if lm_ms:
                self.send_header("X-Anchor-LM-Ms", lm_ms)
            if dit_ms:
                self.send_header("X-Anchor-DiT-Ms", dit_ms)
            self.end_headers()
            self.wfile.write(wav_bytes)


def main() -> None:
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[anchor-cloud-gpu] listening on :{PORT} | gpu={_gpu_name()} | bin={BIN_DIR} | models={MODELS_DIR}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
