"""Render each take on a free cloud GPU, moving to the next service when one is out.

A song is several takes, and every take is offered to the services in ORDER until one renders
it: Hugging Face ZeroGPU, Kaggle, then any GPU machine that runs tools/cloud-gpu/server.py.
A service that is out of quota or broken is left alone for the rest of the run. When none is
left, NoGpuLeft says why for each one and GitHub's CPU takes the slot (daily.yml).

Only the model runs remotely. The brief, the gates, the master and the videos stay on the
GitHub runner. Setup, limits and terms: docs/CLOUD-GPU.md.
"""
from __future__ import annotations

import base64
import json
import os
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

ORDER = ("huggingface", "kaggle", "worker")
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


def hf_endpoints() -> list[tuple[str, str]]:
    """Configured Hugging Face ZeroGPU Spaces as (space_id, token) pairs, primary first then backups.

    Reads ANCHOR_HF_SPACE + HF_TOKEN and optional indexed backups ANCHOR_HF_SPACE_2.._3
    (with optional HF_TOKEN_2.._3, falling back to HF_TOKEN).
    """
    default_tok = env("HF_TOKEN", "").strip()
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(raw_space: str, raw_token: str) -> None:
        space = raw_space.strip()
        token = raw_token.strip()
        if space and token and space not in seen:
            seen.add(space)
            pairs.append((space, token))

    add(env("ANCHOR_HF_SPACE", ""), default_tok)
    for idx in (2, 3):
        add(env(f"ANCHOR_HF_SPACE_{idx}", ""), env(f"HF_TOKEN_{idx}", "") or default_tok)
    return pairs


class HuggingFace:
    """One or more private ZeroGPU Spaces (tools/gpu/space), on each account's free daily GPU minutes.
    When backup Spaces are configured (ANCHOR_HF_SPACE_2/_3), check() passes if any Space is healthy
    and render() fails over across Spaces automatically before handing off to Kaggle."""

    name = "huggingface"
    needs = ("HF_TOKEN", "ANCHOR_HF_SPACE")
    token_vars = ("HF_TOKEN", "HF_TOKEN_2", "HF_TOKEN_3", "ANCHOR_HF_SPACE_2", "ANCHOR_HF_SPACE_3")
    # a Space that slept or was just updated downloads the models before it runs
    on_its_way = ("SLEEPING", "BUILDING", "APP_STARTING", "RUNNING_BUILDING", "RUNNING_APP_STARTING")
    wake_s = 1500
    timeout_s = 1200
    poll_s = 20

    def _stage(self, space: str | None = None, token: str | None = None) -> str:
        sp = space or env("ANCHOR_HF_SPACE")
        tok = token or env("HF_TOKEN")
        return _get_json(f"https://huggingface.co/api/spaces/{sp}/runtime", tok).get("stage") or "unknown"

    def _call_stage(self, space: str, token: str, single: bool) -> str:
        return self._stage() if single else self._stage(space, token)

    def check(self) -> None:
        eps = hf_endpoints()
        if len(eps) <= 1:
            stage = self._stage()
            if stage != "RUNNING" and stage not in self.on_its_way:
                raise ProviderDown(f"the Space is {stage}")
            return
        errors = []
        for sp, tok in eps:
            try:
                stage = self._stage(sp, tok)
                if stage == "RUNNING" or stage in self.on_its_way:
                    return
                errors.append(f"{sp}: {stage}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{sp}: {str(exc)[:120]}")
        raise ProviderDown("; ".join(errors))

    def _wake(self, space: str | None = None, token: str | None = None, single: bool = True) -> None:
        sp = space or env("ANCHOR_HF_SPACE")
        tok = token or env("HF_TOKEN")
        deadline = time.monotonic() + self.wake_s
        while (stage := self._call_stage(sp, tok, single)) != "RUNNING":
            if stage not in self.on_its_way or time.monotonic() > deadline:
                raise ProviderDown(f"the Space is {stage}")
            if stage == "SLEEPING":         # any visit starts it
                host = sp.lower().replace("/", "-").replace("_", "-").replace(".", "-")
                req = urllib.request.Request(f"https://{host}.hf.space/",
                                             headers={"Authorization": f"Bearer {tok}"})
                try:
                    urllib.request.urlopen(req, timeout=30).close()
                except OSError:
                    pass                    # it answers with an error until it is up
            time.sleep(self.poll_s)

    def _render_one(self, space: str, token: str, payload: dict, out: Path, single: bool) -> dict:
        self._wake(space, token, single=single)
        run_env = os.environ.copy()
        if space:
            run_env["ANCHOR_HF_SPACE"] = space
        if token:
            run_env["HF_TOKEN"] = token
        with tempfile.TemporaryDirectory() as tmp:
            sent = Path(tmp) / "payload.json"
            sent.write_text(json.dumps(payload))
            try:
                done = subprocess.run([sys.executable, "-m", "anchor.hf_call", str(sent), str(out.resolve())],
                                      cwd=ROOT, env=run_env, capture_output=True, text=True, timeout=self.timeout_s)
            except subprocess.TimeoutExpired as exc:
                raise ProviderDown(f"no answer in {self.timeout_s}s") from exc
        if done.returncode != 0:
            raise ProviderDown((done.stderr.strip().splitlines() or ["the call failed"])[-1][-300:])
        return json.loads(done.stdout.strip().splitlines()[-1])

    def render(self, payload: dict, out: Path) -> dict:
        eps = hf_endpoints()
        if len(eps) <= 1:
            sp, tok = eps[0] if eps else (env("ANCHOR_HF_SPACE", ""), env("HF_TOKEN", ""))
            return self._render_one(sp, tok, payload, out, single=True)
        errors = []
        for idx, (sp, tok) in enumerate(eps):
            try:
                stats = self._render_one(sp, tok, payload, out, single=False)
                if idx > 0:
                    stats["failover"] = True
                return stats
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{sp}: {str(exc)[:120]}")
                log(f"cloud gpu huggingface: Space #{idx + 1} failed, trying backup Space: {exc}")
        raise ProviderDown("; ".join(errors))


def kaggle_accounts() -> list[tuple[str, str]]:
    """Configured Kaggle accounts as (username, token) pairs, primary first then backups.

    Reads KAGGLE_USERNAME + (KAGGLE_API_TOKEN or KAGGLE_KEY) and optional indexed backups
    KAGGLE_USERNAME_2.._3 + KAGGLE_KEY_2.._3.
    """
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(raw_user: str, raw_key: str) -> None:
        user = raw_user.strip()
        key = raw_key.strip()
        if user and key and user not in seen:
            seen.add(user)
            pairs.append((user, key))

    add(env("KAGGLE_USERNAME", ""), env("KAGGLE_API_TOKEN", "") or env("KAGGLE_KEY", ""))
    for idx in (2, 3):
        add(env(f"KAGGLE_USERNAME_{idx}", ""), env(f"KAGGLE_KEY_{idx}", ""))
    return pairs


class Kaggle:
    """One private notebook run a take across primary and backup Kaggle accounts.
    Kaggle's terms allow personal, non-commercial use only."""

    name = "kaggle"
    needs = ("KAGGLE_USERNAME", "KAGGLE_KEY")
    token_vars = ("KAGGLE_API_TOKEN", "KAGGLE_KEY", "KAGGLE_KEY_2", "KAGGLE_KEY_3",
                  "KAGGLE_USERNAME_2", "KAGGLE_USERNAME_3")
    poll_s = 30
    timeout_s = 3600

    def _cli(self, *args: str, timeout: int = 600) -> str:
        run_env = os.environ.copy()
        token = getattr(self, "_active_token", None) or env("KAGGLE_API_TOKEN", "") or env("KAGGLE_KEY", "")
        if token:
            run_env["KAGGLE_API_TOKEN"] = token
        done = subprocess.run(["kaggle", *args], env=run_env, capture_output=True, text=True, timeout=timeout)
        text = (done.stdout + done.stderr).strip()
        if done.returncode != 0:
            raise ProviderDown(text[-300:] or f"kaggle {args[0]} failed")
        return text

    def _check_one(self) -> None:
        rows = json.loads(self._cli("quota", "--format", "json"))
        left = next(float(r["remaining"].rstrip("h")) for r in rows if r["resource"] == "GPU")
        if left < 0.5:
            raise ProviderDown("this week's GPU hours are used")

    def check(self) -> None:
        accounts = kaggle_accounts()
        if len(accounts) <= 1:
            self._active_token = accounts[0][1] if accounts else None
            try:
                self._check_one()
            finally:
                self._active_token = None
            return
        errors = []
        for idx, (_user, tok) in enumerate(accounts):
            self._active_token = tok
            try:
                self._check_one()
                return
            except Exception as exc:  # noqa: BLE001
                errors.append(f"account #{idx + 1}: {str(exc)[:120]}")
            finally:
                self._active_token = None
        raise ProviderDown("; ".join(errors))

    def _upload_backing(self, user: str, src_name: str, src_b64: str, seed: int) -> tuple[str, str]:
        """Upload the producer's backing track to a single rolling private Kaggle dataset so the
        notebook can read it from /kaggle/input/ without exceeding script size limits."""
        slug = "anchor-backing"
        ds_id = f"{user}/{slug}"
        fname = Path(src_name or "backing.mp3").name
        with tempfile.TemporaryDirectory() as ds_tmp:
            ds_dir = Path(ds_tmp)
            (ds_dir / fname).write_bytes(base64.b64decode(src_b64))
            (ds_dir / "dataset-metadata.json").write_text(json.dumps({
                "title": slug, "id": ds_id, "licenses": [{"name": "other"}],
            }))
            try:
                self._cli("datasets", "version", "-p", str(ds_dir), "-m", f"take-{seed}", "--dir-mode", "zip")
            except ProviderDown:
                self._cli("datasets", "create", "-p", str(ds_dir), "--dir-mode", "zip")
        return ds_id, f"/kaggle/input/{slug}/{fname}"

    def _model_dataset(self, user: str) -> str | None:
        """Mount the private cached model dataset (<user>/anchor-models) when it exists so Kaggle
        notebooks skip the ~34-min Hugging Face download."""
        cache = getattr(self, "_cached_model_ds_by_user", None)
        if cache is None:
            cache = {}
            self._cached_model_ds_by_user = cache
        if user in cache:
            return cache[user]
        ds_id = env("KAGGLE_MODEL_DATASET", "").strip() or f"{user}/anchor-models"
        try:
            st = self._cli("datasets", "status", ds_id, timeout=30).lower()
            found = ds_id if ("ready" in st or st == "ready") else None
        except (ProviderDown, subprocess.SubprocessError):
            found = None
        cache[user] = found
        return found

    def _render_account(self, user: str, payload: dict, out: Path) -> dict:
        seed = payload["request"]["seed"]
        kernel = f"{user}/anchor-take-{seed}"
        kernel_payload = dict(payload)
        dataset_sources: list[str] = []
        model_ds = self._model_dataset(user)
        if model_ds:
            dataset_sources.append(model_ds)
        if kernel_payload.get("src_b64"):
            ds_id, src_path = self._upload_backing(
                user, kernel_payload.get("src_name") or "backing.mp3", kernel_payload.pop("src_b64"), seed
            )
            kernel_payload["src_path"] = src_path
            dataset_sources.append(ds_id)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "kernel.py").write_text(kernel_source(kernel_payload))
            (folder / "kernel-metadata.json").write_text(json.dumps({
                "id": kernel, "title": kernel.split("/")[1], "code_file": "kernel.py",
                "language": "python", "kernel_type": "script", "is_private": True,
                "enable_gpu": True, "enable_internet": True,
                "dataset_sources": dataset_sources, "competition_sources": [],
                "kernel_sources": [], "model_sources": [],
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

    def render(self, payload: dict, out: Path) -> dict:
        accounts = kaggle_accounts()
        if len(accounts) <= 1:
            user = accounts[0][0] if accounts else env("KAGGLE_USERNAME")
            self._active_token = accounts[0][1] if accounts else None
            try:
                return self._render_account(user, payload, out)
            finally:
                self._active_token = None
        errors = []
        for idx, (user, tok) in enumerate(accounts):
            self._active_token = tok
            try:
                stats = self._render_account(user, payload, out)
                if idx > 0:
                    stats["failover"] = True
                return stats
            except Exception as exc:  # noqa: BLE001
                errors.append(f"account #{idx + 1}: {str(exc)[:120]}")
                log(f"cloud gpu kaggle: account #{idx + 1} failed, trying backup Kaggle account: {exc}")
            finally:
                self._active_token = None
        raise ProviderDown("; ".join(errors))


def kernel_source(payload: dict) -> str:
    """worker.py followed by one take: the whole notebook."""
    return WORKER.read_text() + f'''

if __name__ == "__main__":
    ROOT = Path("/tmp/anchor-gpu")
    _payload = json.loads({json.dumps(json.dumps(payload))})
    ensure(ROOT, need=needed_models(_payload.get("request")))
    wav, stats = render(_payload, ROOT)
    shutil.copyfile(wav, "/kaggle/working/take.wav")
    Path("/kaggle/working/stats.json").write_text(json.dumps(stats))
'''


def worker_endpoints() -> list[tuple[str, str]]:
    """Configured worker GPU endpoints as (base_url, token) pairs, primary first then backups.

    Reads ANCHOR_CLOUD_GPU_URLS (comma- or newline-separated) plus ANCHOR_CLOUD_GPU_URL and
    optional indexed backups ANCHOR_CLOUD_GPU_URL_2.._4 (with optional _TOKEN_2.._4).
    """
    default_tok = env("ANCHOR_CLOUD_GPU_TOKEN", "")
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(raw_url: str, token: str) -> None:
        url = raw_url.strip().rstrip("/")
        if url and url not in seen:
            seen.add(url)
            pairs.append((url, token))

    for part in env("ANCHOR_CLOUD_GPU_URLS", "").replace("\n", ",").split(","):
        add(part, default_tok)
    add(env("ANCHOR_CLOUD_GPU_URL", ""), default_tok)
    for idx in (2, 3, 4):
        add(env(f"ANCHOR_CLOUD_GPU_URL_{idx}", ""), env(f"ANCHOR_CLOUD_GPU_TOKEN_{idx}", "") or default_tok)
    return pairs


class Worker:
    """One or more GPU machines running tools/cloud-gpu/server.py behind https addresses.

    When backup URLs are configured, check() succeeds if any endpoint is healthy and render()
    fails over across endpoints automatically.
    """

    name = "worker"
    needs = ("ANCHOR_CLOUD_GPU_URL", "ANCHOR_CLOUD_GPU_TOKEN")
    token_vars = ("ANCHOR_CLOUD_GPU_TOKEN", "ANCHOR_CLOUD_GPU_TOKEN_2",
                  "ANCHOR_CLOUD_GPU_TOKEN_3", "ANCHOR_CLOUD_GPU_TOKEN_4")
    poll_s = 10
    timeout_s = 2400

    def _open_url(self, base_url: str, token: str, path: str, body: bytes | None = None):
        req = urllib.request.Request(base_url.strip().rstrip("/") + path, data=body, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        return urllib.request.urlopen(req, timeout=120)

    def _endpoints(self) -> list[tuple[str, str]]:
        eps = worker_endpoints()
        if not eps:
            raise ProviderDown("no worker GPU URL configured")
        return eps

    def check(self) -> None:
        eps = self._endpoints()
        if len(eps) == 1:
            base, tok = eps[0]
            with self._open_url(base, tok, "/health") as resp:
                if not json.loads(resp.read()).get("ok"):
                    raise ProviderDown("the machine is not ready")
            return
        errors = []
        for base, tok in eps:
            try:
                with self._open_url(base, tok, "/health") as resp:
                    if json.loads(resp.read()).get("ok"):
                        return
                errors.append(f"{base}: not ready")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{base}: {str(exc)[:120]}")
        raise ProviderDown("; ".join(errors))

    def _render_one(self, base: str, tok: str, payload: dict, out: Path) -> dict:
        # a job and short polls: a tunnel closes a request that says nothing for minutes
        with self._open_url(base, tok, "/render", json.dumps(payload).encode()) as resp:
            job = json.loads(resp.read())["job"]
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            with self._open_url(base, tok, f"/take/{job}") as resp:
                if resp.status == 200:
                    out.write_bytes(resp.read())
                    return json.loads(resp.headers["X-Anchor-Stats"])
            time.sleep(self.poll_s)
        raise ProviderDown(f"no take in {self.timeout_s}s")

    def render(self, payload: dict, out: Path) -> dict:
        eps = self._endpoints()
        if len(eps) == 1:
            return self._render_one(eps[0][0], eps[0][1], payload, out)
        errors = []
        for idx, (base, tok) in enumerate(eps):
            try:
                stats = self._render_one(base, tok, payload, out)
                if idx > 0:
                    stats["failover"] = True
                stats["endpoint"] = base
                return stats
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{base}: {str(exc)[:120]}")
                log(f"cloud gpu worker: {base} failed, trying backup endpoint: {exc}")
        raise ProviderDown("; ".join(errors))


PROVIDERS = {p.name: p for p in (HuggingFace, Kaggle, Worker)}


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
    for name in (*provider.needs, *getattr(provider, "token_vars", ())):
        if env(name, ""):
            text = text.replace(env(name), "***")
    return text


def _missing_keys(provider) -> list[str]:
    if isinstance(provider, HuggingFace):
        return [] if hf_endpoints() else [n for n in provider.needs if not env(n, "")]
    if isinstance(provider, Kaggle):
        return [] if kaggle_accounts() else [n for n in provider.needs if not env(n, "")]
    if isinstance(provider, Worker):
        missing = []
        if not worker_endpoints():
            missing.append("ANCHOR_CLOUD_GPU_URL")
        if not any(env(v, "") for v in provider.token_vars):
            missing.append("ANCHOR_CLOUD_GPU_TOKEN")
        return missing
    return [n for n in provider.needs if not env(n, "")]


def status() -> dict[str, str]:
    """{service: "" when it can render now, else why not}, in order."""
    out = {}
    for name in order():
        provider = PROVIDERS[name]()
        missing = _missing_keys(provider)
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
            log(f"cloud gpu: {name} ({stats.get('gpu')}) rendered the take in {stats['total_s']}s"
                + "".join(f", {k} {stats[k]}" for k in ("ready_s", "lm_ms", "dit_ms", "vae_ms", "gpu_s") if stats.get(k)))
            return raw, stats
        self.check()
        raise AssertionError("unreachable: check() raises when every service is down")

    def reference_url(self, brief: dict) -> str | None:
        """The same choice as AceStepCpp.reference(), as an address the GPU machine downloads.
        Odd attempts render unconditioned for fresh original beats."""
        if int(brief.get("attempt") or 0) % 2 == 1:
            return None
        names = sorted(self.ref_urls)
        if self.ref_groups is not None:
            keys = self.ref_groups.get(brief.get("genre_group") or "", ())
            names = [n for n in names if any(k in n for k in keys)]
        return self.ref_urls[names[int(brief["seed"]) % len(names)]] if names else None
