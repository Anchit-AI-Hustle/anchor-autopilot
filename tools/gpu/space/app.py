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
# takes used 44 to 48 GPU seconds (2026-12-26). Hugging Face starts a take only when 1.5 times this figure is
# left of the day's 300 s, so a lower one fits another take: 70 allows five a day, 90 allowed four
SECONDS = int(os.environ.get("ANCHOR_TAKE_SECONDS", "70"))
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
