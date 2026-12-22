"""ANCHOR's take renderer on Modal's free monthly credit.

    modal run tools/gpu/modal_app.py::prepare     once: engine and models onto the volume (no GPU)
    modal deploy tools/gpu/modal_app.py

Modal charges the card on file once the credit is used, so the app keeps its own ledger and
refuses a take when the last 31 days reach CAP_USD. A rolling window is never looser than the
billing month, whatever day that starts on.
"""
import json
import shutil
import time
from pathlib import Path

import modal

ROOT = Path("/gpu")
LEDGER = ROOT / "spend.json"
CAP_USD = 25.0                 # of the 30 USD credit
# https://modal.com/pricing, 2026-12-22: A10 + 4 cores + 16 GiB, per second
USD_PER_S = 0.000275 + 4 * 0.0000131 + 16 * 0.00000222
IDLE_S = 60
START_S = 60                   # container start, counted because it is billed
TIMEOUT_S = 1500
MAX_TAKE_USD = (TIMEOUT_S + IDLE_S + START_S) * USD_PER_S

app = modal.App("anchor-gpu")
volume = modal.Volume.from_name("anchor-gpu", create_if_missing=True)
image = (modal.Image.debian_slim(python_version="3.12").apt_install("libgomp1")
         .add_local_file(Path(__file__).with_name("worker.py"), "/root/worker.py"))


def spent() -> list[list[float]]:
    rows = json.loads(LEDGER.read_text()) if LEDGER.exists() else []
    return [r for r in rows if r[0] > time.time() - 31 * 86400]


def left() -> float:
    """What is left after the most a take can cost: above 0, one more take fits under the cap."""
    return CAP_USD - MAX_TAKE_USD - sum(usd for _, usd in spent())


@app.function(image=image, volumes={str(ROOT): volume}, timeout=3600)
def prepare():
    import worker
    worker.ensure(ROOT)
    volume.commit()


@app.function(image=image, volumes={str(ROOT): volume}, timeout=60)
def budget_left() -> float:
    volume.reload()
    return left()


# one container: takes queue behind each other, so two never write the ledger at once
@app.function(image=image, volumes={str(ROOT): volume}, gpu="A10", cpu=4.0, memory=16384,
              timeout=TIMEOUT_S, scaledown_window=IDLE_S, max_containers=1)
def render(payload: dict) -> tuple[bytes, dict]:
    import worker
    started = time.time()
    volume.reload()
    try:
        if left() <= 0:
            raise RuntimeError("this month's free credit is used")
        # the most it can cost, replaced by the real cost below: a killed container is counted too
        LEDGER.write_text(json.dumps([*spent(), [started, MAX_TAKE_USD]]))
        volume.commit()
        wav, stats = worker.render(payload, ROOT, timeout=TIMEOUT_S / 2 - 60)
        data = wav.read_bytes()
        shutil.rmtree(wav.parent, ignore_errors=True)
        return data, stats
    finally:
        cost = (time.time() - started + IDLE_S + START_S) * USD_PER_S
        LEDGER.write_text(json.dumps([*(r for r in spent() if r[0] != started), [started, round(cost, 5)]]))
        volume.commit()
