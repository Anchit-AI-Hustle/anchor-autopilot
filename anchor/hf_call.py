"""One take on the Hugging Face Space: python -m anchor.hf_call payload.json take.wav (stats on stdout).

A process of its own because gradio_client waits without a limit while a Space builds and leaves a
thread behind when a call times out; cloud_gpu.HuggingFace can stop a process.
"""
import json
import shutil
import sys
from pathlib import Path


def main(payload: str, out: str) -> None:
    from gradio_client import Client

    from .config import env
    client = Client(env("ANCHOR_HF_SPACE"), token=env("HF_TOKEN"), verbose=False)
    wav, stats = client.predict(Path(payload).read_text(), api_name="/render")
    shutil.copyfile(wav, out)
    print(json.dumps(json.loads(stats)))


if __name__ == "__main__":
    main(*sys.argv[1:])
