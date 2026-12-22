#!/usr/bin/env python3
"""HTTP front of tools/gpu/worker.py for a GPU machine of your own (docs/CLOUD-GPU.md). Standard library only.

  GET  /health      {"ok": true, "gpu": "..."}
  POST /render      the worker's payload -> {"job": "<id>"}
  GET  /take/<id>   202 while it renders, then once: the WAV (X-Anchor-Stats has the times), or 500 with the reason

Every address needs "Authorization: Bearer $ANCHOR_CLOUD_GPU_TOKEN". PORT defaults to 8787 and
ANCHOR_GPU_ROOT, where the engine and the models live, to ~/anchor-gpu.
"""
from __future__ import annotations

import hmac
import json
import os
import shutil
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gpu"))
import worker  # noqa: E402

ROOT = Path(os.environ.get("ANCHOR_GPU_ROOT", "~/anchor-gpu")).expanduser()
TOKEN = os.environ.get("ANCHOR_CLOUD_GPU_TOKEN", "").strip()
RENDER_LOCK = threading.Lock()          # one take at a time on the GPU
JOBS: dict[str, tuple[int, bytes, dict]] = {}


def work(job: str, payload: dict) -> None:
    with RENDER_LOCK:
        try:
            wav, stats = worker.render(payload, ROOT)
            JOBS[job] = (200, wav.read_bytes(), stats)
            shutil.rmtree(wav.parent, ignore_errors=True)
        except Exception as exc:  # noqa: BLE001 - the caller gets the reason
            JOBS[job] = (500, json.dumps({"error": str(exc)[-400:]}).encode(), {})


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, stats: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Anchor-Stats", json.dumps(stats or {}))
        self.end_headers()
        self.wfile.write(body)

    def _known(self) -> bool:
        if hmac.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {TOKEN}".encode()):
            return True
        self._send(401, b"")
        return False

    def do_GET(self) -> None:  # noqa: N802
        if not self._known():
            return
        job = self.path.removeprefix("/take/")
        if self.path == "/health":
            self._send(200, json.dumps({"ok": True, "gpu": worker.gpu_name()}).encode())
        elif job not in JOBS:
            self._send(404, b"")
        elif JOBS[job][0] == 202:
            self._send(*JOBS[job])
        else:
            self._send(*JOBS.pop(job))

    def do_POST(self) -> None:  # noqa: N802
        if not self._known():
            return
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        job = uuid.uuid4().hex
        JOBS[job] = (202, b"", {})
        threading.Thread(target=work, args=(job, payload), daemon=True).start()
        self._send(200, json.dumps({"job": job}).encode())


if __name__ == "__main__":
    if not TOKEN:
        sys.exit("set ANCHOR_CLOUD_GPU_TOKEN: the address is public")
    worker.ensure(ROOT)
    ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PORT", "8787"))), Handler).serve_forever()
