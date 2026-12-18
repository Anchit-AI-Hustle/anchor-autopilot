"""Free cloud GPU integration tests (Colab T4 / Kaggle P100-T4 / Lightning.ai L4):
zero Mac slowdown while preserving flagship 4B XL SFT + 4B LM quality."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from anchor import cloud_gpu, config, music, brief
from anchor.music import write_wav

ROOT = Path(__file__).resolve().parent.parent


def _start_fake_worker(tmp_path: Path, *, token: str = "secret123"):
    received: list[dict] = []
    wav_path = tmp_path / "sample.wav"
    sr = 48_000
    t = np.arange(sr // 2) / sr
    tone = (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    write_wav(wav_path, np.stack([tone, tone], axis=1), sr=sr)
    wav_bytes = wav_path.read_bytes()

    class FakeHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                body = json.dumps({"ok": True, "gpu": "Tesla T4, 15360 MiB", "busy": False}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):  # noqa: N802
            if token and self.headers.get("Authorization") != f"Bearer {token}":
                self.send_response(401)
                self.end_headers()
                return
            n = int(self.headers.get("Content-Length") or 0)
            received.append(json.loads(self.rfile.read(n).decode()))
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(wav_bytes)))
            self.send_header("X-Anchor-GPU", "Tesla T4, 15360 MiB")
            self.send_header("X-Anchor-LM-Ms", "3100")
            self.send_header("X-Anchor-DiT-Ms", "19500")
            self.end_headers()
            self.wfile.write(wav_bytes)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{port}", received


def test_cloud_gpu_renderer_settings_and_engine_routing(monkeypatch):
    p = config.load_profile()
    cg = music.renderer_settings(p.music, "cloud_gpu")
    assert cg["dit_model"] == "acestep-v15-xl-sft-Q8_0"
    assert cg["lm_model"] == "acestep-5Hz-lm-4B-Q8_0"
    assert cg["steps"] == 50 and cg["guidance"] == 5.2 and cg["takes"] == 6 and cg["best_of"] == 3

    monkeypatch.setenv("ANCHOR_RENDERER", "cloud_gpu")
    monkeypatch.setenv("ANCHOR_CLOUD_GPU_URL", "https://example.trycloudflare.com")
    monkeypatch.setenv("ANCHOR_CLOUD_GPU_TOKEN", "tok")
    eng = music.one_engine(p.music, "acestep_cpp")
    assert isinstance(eng, cloud_gpu.CloudGpuAceStepEngine)
    assert eng.endpoint_url == "https://example.trycloudflare.com"
    assert eng.guidance == 5.2


def test_cloud_gpu_engine_health_and_render_roundtrip(tmp_path):
    srv, url, received = _start_fake_worker(tmp_path, token="my-tok")
    try:
        info = cloud_gpu.health(url, token="my-tok")
        assert info and info["ok"] is True and "Tesla T4" in info["gpu"]

        ref_dir = tmp_path / "refs"
        ref_dir.mkdir()
        (ref_dir / "ANCHOR-2026-09-13-project-mayhem.mp3").write_bytes(b"FAKE-MP3-DATA")

        p = config.load_profile()
        b = brief.make_brief(p, "2026-12-18", [], lane_id="hardtech")
        eng = cloud_gpu.CloudGpuAceStepEngine(
            endpoint_url=url,
            token="my-tok",
            dit_model="acestep-v15-xl-sft-Q8_0",
            lm_model="acestep-5Hz-lm-4B-Q8_0",
            steps=50,
            guidance=5.2,
            ref_dir=ref_dir,
            ref_groups=p.music["ref_groups"],
        )
        wav, stats = eng.generate(b, tmp_path / "out")
        assert wav.exists() and wav.read_bytes()[:4] == b"RIFF"
        assert stats["engine"] == "acestep_cloud_gpu"
        assert stats["lm_ms"] == 3100 and stats["dit_ms"] == 19500
        assert stats["ref_audio"] == "ANCHOR-2026-09-13-project-mayhem.mp3"
        assert len(received) == 1
        assert received[0]["request"]["use_cot_caption"] is False
        assert received[0]["request"]["use_cot_metas"] is False
        assert received[0]["ref_name"] == "ANCHOR-2026-09-13-project-mayhem.mp3"

        bad_eng = cloud_gpu.CloudGpuAceStepEngine(endpoint_url=url, token="wrong", dit_model="m", lm_model=None)
        with pytest.raises(RuntimeError, match="401"):
            bad_eng.generate(b, tmp_path / "out2")
    finally:
        srv.shutdown()


def test_daily_workflow_prefers_healthy_cloud_gpu_over_mac(tmp_path):
    from test_mac_first import where_script
    srv, url, _ = _start_fake_worker(tmp_path, token="")
    try:
        out = tmp_path / "out.txt"
        out.write_text("")
        seen = str(int(time.time()) - 60)  # Mac is also awake
        env = {
            **os.environ,
            "SEEN": seen,
            "CLOUD_URL": url,
            "CLOUD_TOKEN": "",
            "WANT": "auto",
            "EVENT": "schedule",
            "GITHUB_OUTPUT": str(out),
        }
        subprocess.run(["bash", "-e", "-c", where_script()], env=env, check=True, capture_output=True)
        got = dict(line.split("=", 1) for line in out.read_text().splitlines())
        assert got["renderer"] == "cloud_gpu"
        assert got["runs_on"] == '"ubuntu-24.04"'
    finally:
        srv.shutdown()


def test_cloud_gpu_worker_scripts_and_notebook_are_valid():
    script = ROOT / "tools" / "cloud-gpu" / "setup_cloud_gpu.sh"
    server = ROOT / "tools" / "cloud-gpu" / "server.py"
    nb = ROOT / "tools" / "cloud-gpu" / "anchor_colab_gpu.ipynb"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    assert subprocess.run(["python3", "-m", "py_compile", str(server)]).returncode == 0
    parsed = json.loads(nb.read_text())
    assert parsed["nbformat"] == 4 and len(parsed["cells"]) >= 2
