"""Render each take on a free cloud GPU, moving to the next service when one is out.

A song is several takes, and every take is offered to the services in ORDER until one renders
it: Modal, Hugging Face ZeroGPU, Kaggle, then any GPU machine that runs tools/cloud-gpu/server.py.
A service that is out of quota or broken is left alone for the rest of the run. When none is
left, NoGpuLeft says why for each one; the slot stays empty and the hourly run tries it again.

Only the model runs remotely. The brief, the gates, the master and the videos stay on the
GitHub runner. Setup, limits and terms: docs/CLOUD-GPU.md.
"""
from __future__ import annotations

import base64
import importlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from .config import ROOT, env
from .music import AceStepCpp
from .util import log

ORDER = ("modal", "huggingface", "kaggle", "worker")
WORKER = ROOT / "tools" / "gpu" / "worker.py"


class NoGpuLeft(RuntimeError):
    """Every configured GPU service is out of quota, broken or not set up."""


class ProviderDown(RuntimeError):
    """This service cannot render now; the message says why."""


def _get_json(url: str, token: str = "", timeout_s: float = 10.0) -> dict:
    req = urllib.request.Request(url)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read())


class Modal:
    """tools/gpu/modal_app.py on the Starter plan's monthly credit. The app itself refuses a take
    that could go over its own cap, so the card on file is not charged."""

    name = "modal"
    needs = ("MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET")
    timeout_s = 2400                # its queue for a GPU and the take

    def _call(self, name: str, *args, timeout: float):
        """The result, or ProviderDown: a plain .remote() would wait for a GPU without a limit."""
        call = importlib.import_module("modal").Function.from_name("anchor-gpu", name).spawn(*args)
        try:
            return call.get(timeout=timeout)
        except TimeoutError as exc:
            call.cancel()
            raise ProviderDown(f"no answer in {timeout:.0f}s") from exc

    def check(self) -> None:
        if self._call("budget_left", timeout=120) <= 0:
            raise ProviderDown("this month's free credit is used")

    def render(self, payload: dict, out: Path) -> dict:
        wav, stats = self._call("render", payload, timeout=self.timeout_s)
        out.write_bytes(wav)
        return stats


class HuggingFace:
    """The private ZeroGPU Space tools/gpu/space, on the account's free daily GPU minutes. How many
    are left is only known when a take is refused."""

    name = "huggingface"
    needs = ("HF_TOKEN", "ANCHOR_HF_SPACE")
    # a Space that slept or was just updated downloads the models before it runs
    on_its_way = ("SLEEPING", "BUILDING", "APP_STARTING", "RUNNING_BUILDING", "RUNNING_APP_STARTING")
    wake_s = 1500
    timeout_s = 1200
    poll_s = 20

    def _stage(self) -> str:
        return _get_json(f"https://huggingface.co/api/spaces/{env('ANCHOR_HF_SPACE')}/runtime",
                         env("HF_TOKEN")).get("stage") or "unknown"

    def check(self) -> None:
        stage = self._stage()
        if stage != "RUNNING" and stage not in self.on_its_way:
            raise ProviderDown(f"the Space is {stage}")

    def _wake(self) -> None:
        deadline = time.monotonic() + self.wake_s
        while (stage := self._stage()) != "RUNNING":
            if stage not in self.on_its_way or time.monotonic() > deadline:
                raise ProviderDown(f"the Space is {stage}")
            if stage == "SLEEPING":         # any visit starts it
                host = env("ANCHOR_HF_SPACE").lower().replace("/", "-").replace("_", "-").replace(".", "-")
                req = urllib.request.Request(f"https://{host}.hf.space/",
                                             headers={"Authorization": f"Bearer {env('HF_TOKEN')}"})
                try:
                    urllib.request.urlopen(req, timeout=30).close()
                except OSError:
                    pass                    # it answers with an error until it is up
            time.sleep(self.poll_s)

    def render(self, payload: dict, out: Path) -> dict:
        self._wake()
        with tempfile.TemporaryDirectory() as tmp:
            sent = Path(tmp) / "payload.json"
            sent.write_text(json.dumps(payload))
            try:
                done = subprocess.run([sys.executable, "-m", "anchor.hf_call", str(sent), str(out.resolve())],
                                      cwd=ROOT, capture_output=True, text=True, timeout=self.timeout_s)
            except subprocess.TimeoutExpired as exc:
                raise ProviderDown(f"no answer in {self.timeout_s}s") from exc
        if done.returncode != 0:
            raise ProviderDown((done.stderr.strip().splitlines() or ["the call failed"])[-1][-300:])
        return json.loads(done.stdout.strip().splitlines()[-1])


class Kaggle:
    """One private notebook run a take. Kaggle's terms allow personal, non-commercial use only."""

    name = "kaggle"
    needs = ("KAGGLE_USERNAME", "KAGGLE_KEY")
    poll_s = 30
    timeout_s = 3600

    def _cli(self, *args: str, timeout: int = 600) -> str:
        done = subprocess.run(["kaggle", *args], capture_output=True, text=True, timeout=timeout)
        text = (done.stdout + done.stderr).strip()
        if done.returncode != 0:
            raise ProviderDown(text[-300:] or f"kaggle {args[0]} failed")
        return text

    def check(self) -> None:
        rows = json.loads(self._cli("quota", "--format", "json"))
        left = next(float(r["remaining"].rstrip("h")) for r in rows if r["resource"] == "GPU")
        if left < 0.5:
            raise ProviderDown("this week's GPU hours are used")

    def render(self, payload: dict, out: Path) -> dict:
        if payload.get("src_b64"):
            raise ProviderDown("a notebook cannot be sent a backing track")   # its source is the upload
        kernel = f"{env('KAGGLE_USERNAME')}/anchor-take-{payload['request']['seed']}"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "kernel.py").write_text(kernel_source(payload))
            (folder / "kernel-metadata.json").write_text(json.dumps({
                "id": kernel, "title": kernel.split("/")[1], "code_file": "kernel.py",
                "language": "python", "kernel_type": "script", "is_private": True,
                "enable_gpu": True, "enable_internet": True,
                "dataset_sources": [], "competition_sources": [], "kernel_sources": [], "model_sources": [],
            }))
            pushed = self._cli("kernels", "push", "-p", tmp, "--accelerator", "NvidiaTeslaT4",
                               "-t", str(self.timeout_s))
            if "error" in pushed.lower():
                raise ProviderDown(pushed[-300:])
            deadline = time.monotonic() + self.timeout_s + 1800      # its queue comes on top of the run
            misses = 0
            while True:
                try:
                    status, misses = self._cli("kernels", "status", kernel).upper(), 0
                except (ProviderDown, subprocess.TimeoutExpired):
                    status, misses = "", misses + 1     # one bad answer is not a failed notebook
                    if misses == 5:
                        raise
                if "COMPLETE" in status:
                    break
                if "ERROR" in status or "CANCEL" in status:
                    raise ProviderDown(f"the notebook {kernel.split('/')[1]} failed")
                if time.monotonic() > deadline:
                    raise ProviderDown(f"the notebook {kernel.split('/')[1]} never finished")
                time.sleep(self.poll_s)
            self._cli("kernels", "output", kernel, "-p", str(folder / "out"), timeout=1800)
            shutil.copyfile(folder / "out" / "take.wav", out)
            stats = json.loads((folder / "out" / "stats.json").read_text())
        try:
            self._cli("kernels", "delete", kernel, "-y")
        except (ProviderDown, subprocess.SubprocessError) as exc:
            log(f"kaggle: the finished notebook {kernel} was not removed: {exc}")
        return stats


def kernel_source(payload: dict) -> str:
    """worker.py followed by one take: the whole notebook."""
    return WORKER.read_text() + f'''

if __name__ == "__main__":
    ROOT = Path("/tmp/anchor-gpu")
    ensure(ROOT)
    wav, stats = render(json.loads({json.dumps(json.dumps(payload))}), ROOT)
    shutil.copyfile(wav, "/kaggle/working/take.wav")
    Path("/kaggle/working/stats.json").write_text(json.dumps(stats))
'''


class Worker:
    """Any GPU machine that runs tools/cloud-gpu/server.py behind an https address."""

    name = "worker"
    needs = ("ANCHOR_CLOUD_GPU_URL", "ANCHOR_CLOUD_GPU_TOKEN")
    poll_s = 10
    timeout_s = 2400

    def _open(self, path: str, body: bytes | None = None):
        req = urllib.request.Request(env("ANCHOR_CLOUD_GPU_URL").strip().rstrip("/") + path, data=body, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {env('ANCHOR_CLOUD_GPU_TOKEN')}"})
        return urllib.request.urlopen(req, timeout=120)

    def check(self) -> None:
        with self._open("/health") as resp:
            if not json.loads(resp.read()).get("ok"):
                raise ProviderDown("the machine is not ready")

    def render(self, payload: dict, out: Path) -> dict:
        # a job and short polls: a tunnel closes a request that says nothing for minutes
        with self._open("/render", json.dumps(payload).encode()) as resp:
            job = json.loads(resp.read())["job"]
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            with self._open(f"/take/{job}") as resp:
                if resp.status == 200:
                    out.write_bytes(resp.read())
                    return json.loads(resp.headers["X-Anchor-Stats"])
            time.sleep(self.poll_s)
        raise ProviderDown(f"no take in {self.timeout_s}s")


PROVIDERS = {p.name: p for p in (Modal, HuggingFace, Kaggle, Worker)}


def order() -> list[str]:
    """The services to try. ANCHOR_GPU_PROVIDERS (a run's own choice) replaces the whole list."""
    names = [n.strip() for n in env("ANCHOR_GPU_PROVIDERS", "").split(",") if n.strip()] or list(ORDER)
    unknown = [n for n in names if n not in PROVIDERS]
    if unknown:
        raise ValueError(f"unknown GPU service {', '.join(unknown)}; there are {', '.join(ORDER)}")
    return names


def why(provider, exc: BaseException) -> str:
    """The reason in one line. It ends up in public issues and artifacts, where GitHub masks nothing."""
    text = (str(exc) or type(exc).__name__)[-300:]
    for name in provider.needs:
        if env(name, ""):
            text = text.replace(env(name), "***")
    return text


def status() -> dict[str, str]:
    """{service: "" when it can render now, else why not}, in order."""
    out = {}
    for name in order():
        provider = PROVIDERS[name]()
        missing = [n for n in provider.needs if not env(n, "")]
        if missing:
            out[name] = "not set up (" + ", ".join(missing) + ")"
            continue
        try:
            provider.check()
            out[name] = ""
        except Exception as exc:  # noqa: BLE001 - any failure means the next service is tried
            out[name] = why(provider, exc)
    return out


class CloudGpuEngine(AceStepCpp):
    """ACE-Step with the model on a cloud GPU: the same request as a local render. The engine keeps
    the name ``acestep_cpp`` because the release checks approve that engine; ``provider`` in the
    stats says where a take was rendered."""

    def __init__(self, ref_urls: list[str], **kwargs):
        super().__init__(bin_dir=".", models_dir=".", **kwargs)
        self.ref_urls = {url.split("?")[0].rsplit("/", 1)[-1]: url for url in ref_urls}
        self.down: dict[str, str] | None = None

    def check(self) -> None:
        if self.down is None:
            self.down = {name: why for name, why in status().items() if why}
        if len(self.down) == len(order()):
            raise NoGpuLeft("no cloud GPU is free: " + "; ".join(f"{n}: {w}" for n, w in self.down.items()))

    def generate(self, brief: dict, out_dir: Path) -> tuple[Path, dict]:
        self.check()
        out_dir.mkdir(parents=True, exist_ok=True)
        request = self.request(brief)
        (out_dir / "gen.json").write_text(json.dumps(request, indent=2))
        payload = {"request": request, "vae_chunk": self.vae_chunk}
        ref = self.reference_url(brief)
        if ref:
            payload["ref_url"] = ref
        if brief.get("src_audio"):          # the finished backing the model sings or plays over
            src = Path(brief["src_audio"])
            payload |= {"src_name": src.name, "src_b64": base64.b64encode(src.read_bytes()).decode()}
        raw = out_dir / "raw.wav"
        for name in order():
            if name in self.down:
                continue
            started = time.monotonic()
            provider = PROVIDERS[name]()
            try:
                remote = provider.render(payload, raw)
                if raw.read_bytes()[:4] != b"RIFF":
                    raise ProviderDown("it did not return a WAV")
            except Exception as exc:  # noqa: BLE001 - any failure means the next service is tried
                self.down[name] = why(provider, exc)
                log(f"cloud gpu: {name} failed, trying the next service: {self.down[name]}")
                continue
            stats = {"engine": self.name, "model": request["synth_model"],
                     "steps": request["inference_steps"], "guidance": request["guidance_scale"],
                     "provider": name,
                     **{k: v for k, v in remote.items() if v is not None},
                     "total_s": round(time.monotonic() - started, 1)}
            if self.down:
                stats["skipped_providers"] = dict(self.down)
            if ref:
                stats["ref_audio"] = ref.rsplit("/", 1)[-1]
            log(f"cloud gpu: {name} ({stats.get('gpu')}) rendered the take in {stats['total_s']}s")
            return raw, stats
        self.check()
        raise AssertionError("unreachable: check() raises when every service is down")

    def reference_url(self, brief: dict) -> str | None:
        """The same choice as AceStepCpp.reference(), as an address the GPU machine downloads."""
        names = sorted(self.ref_urls)
        if self.ref_groups is not None:
            keys = self.ref_groups.get(brief.get("genre_group") or "", ())
            names = [n for n in names if any(k in n for k in keys)]
        return self.ref_urls[names[int(brief["seed"]) % len(names)]] if names else None
