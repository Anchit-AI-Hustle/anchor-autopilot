# A GPU machine of your own

The last service in the list (`docs/CLOUD-GPU.md`): any machine you control with an NVIDIA GPU of 16 GB or more.

1. Add a random string as the repository secret `ANCHOR_CLOUD_GPU_TOKEN`.
2. On the machine, run `ANCHOR_CLOUD_GPU_TOKEN=<the same string> bash tools/cloud-gpu/setup_cloud_gpu.sh`.
   It downloads the engine and the models, starts `server.py` and prints an https address.
3. Put that address in the repository variable `ANCHOR_CLOUD_GPU_URL`.

The address changes every time the script starts. Do not run it in a Colab notebook: its FAQ does not
allow serving other apps from one. Kaggle has its own route in `docs/CLOUD-GPU.md`.
