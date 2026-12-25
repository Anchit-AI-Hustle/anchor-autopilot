"""ANCHOR's take renderer on Hugging Face ZeroGPU. tools/gpu/deploy_space.py uploads it with worker.py."""
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import gradio as gr
import spaces
import worker

ROOT = Path(os.environ.get("ANCHOR_GPU_ROOT", "/tmp/anchor-gpu"))
# a 212 s song took 52 s (2026-12-22); the day's free minutes must cover this whole figure to start a take
SECONDS = int(os.environ.get("ANCHOR_TAKE_SECONDS", "90"))
worker.ensure(ROOT)


@spaces.GPU(duration=SECONDS)
def on_gpu(payload: dict):
    wav, stats = worker.render(payload, ROOT, timeout=SECONDS)
    return str(wav), stats


def render(payload_json: str):
    try:
        with tempfile.TemporaryDirectory() as folder:
            started = time.monotonic()
            payload = worker.ready(json.loads(payload_json), ROOT, Path(folder))
            ready_s = round(time.monotonic() - started, 1)
            wav, stats = on_gpu(payload)
            stats["ready_s"] = ready_s
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        raise gr.Error(str(exc)[-600:]) from exc
    return wav, json.dumps(stats)


gr.Interface(render, gr.Textbox(label="take request"), [gr.File(label="wav"), gr.Textbox(label="stats")],
             api_name="render", title="ANCHOR take renderer").launch()
