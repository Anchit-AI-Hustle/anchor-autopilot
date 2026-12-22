#!/usr/bin/env python3
"""Create or update the private ZeroGPU Space: HF_TOKEN=... python tools/gpu/deploy_space.py <user>/anchor-gpu"""
import sys
from pathlib import Path

from huggingface_hub import HfApi

HERE = Path(__file__).resolve().parent


def main(space: str) -> None:
    api = HfApi()
    api.create_repo(space, repo_type="space", space_sdk="gradio", space_hardware="zero-a10g",
                    private=True, exist_ok=True)
    for path in (HERE / "worker.py", *sorted((HERE / "space").glob("*.*"))):
        api.upload_file(path_or_fileobj=path, path_in_repo=path.name, repo_id=space, repo_type="space")
    print(f"https://huggingface.co/spaces/{space}")


if __name__ == "__main__":
    main(sys.argv[1])
