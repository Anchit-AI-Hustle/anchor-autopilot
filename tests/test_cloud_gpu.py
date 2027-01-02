"""Every take is offered to the cloud GPU services in turn until one renders it (anchor/cloud_gpu.py)."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import threading
import wave
from pathlib import Path

import numpy as np
import pytest

from anchor import brief, cloud_gpu, config, music
from anchor.cloud_gpu import NoGpuLeft, ProviderDown

ROOT = Path(__file__).resolve().parent.parent
WF = (ROOT / ".github" / "workflows" / "daily.yml").read_text()
WAV = b"RIFF" + bytes(60)
KEYS = ("ANCHOR_GPU_PROVIDERS", "HF_TOKEN", "HF_TOKEN_2", "HF_TOKEN_3",
        "ANCHOR_HF_SPACE", "ANCHOR_HF_SPACE_2", "ANCHOR_HF_SPACE_3",
        "KAGGLE_USERNAME", "KAGGLE_KEY", "KAGGLE_API_TOKEN",
        "KAGGLE_USERNAME_2", "KAGGLE_KEY_2", "KAGGLE_USERNAME_3", "KAGGLE_KEY_3",
        "ANCHOR_CLOUD_GPU_URL", "ANCHOR_CLOUD_GPU_URLS",
        "ANCHOR_CLOUD_GPU_URL_2", "ANCHOR_CLOUD_GPU_URL_3", "ANCHOR_CLOUD_GPU_URL_4",
        "ANCHOR_CLOUD_GPU_TOKEN", "ANCHOR_CLOUD_GPU_TOKEN_2",
        "ANCHOR_CLOUD_GPU_TOKEN_3", "ANCHOR_CLOUD_GPU_TOKEN_4")


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for name in KEYS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def services(monkeypatch):
    """Three fake services; set .fails[name] to make one break, read .calls for who was asked."""
    class Services:
        calls, fails, payloads = [], {}, []

    def fake(service):
        class Fake:
            name, needs = service, ()

            def check(self):
                if service in Services.fails and Services.fails[service].startswith("check:"):
                    raise ProviderDown(Services.fails[service][6:])

            def render(self, payload, out):
                Services.calls.append(service)
                Services.payloads.append(payload)
                if service in Services.fails:
                    raise ProviderDown(Services.fails[service])
                out.write_bytes(WAV)
                return {"gpu": f"{service} GPU", "lm_ms": None}
        return Fake

    Services.calls, Services.fails, Services.payloads = [], {}, []
    names = ("huggingface", "kaggle", "worker")
    monkeypatch.setattr(cloud_gpu, "ORDER", names)
    monkeypatch.setattr(cloud_gpu, "PROVIDERS", {n: fake(n) for n in names})
    return Services


def engine(monkeypatch):
    monkeypatch.setenv("ANCHOR_RENDERER", "cloud_gpu")
    return music.one_engine(config.load_profile().music, "acestep_cpp")


def a_brief(lane="hardtech"):
    return brief.make_brief(config.load_profile(), "2026-12-22", [], lane_id=lane)


# ------------------------------------------------------------------ failover

def test_the_first_service_renders_and_the_release_checks_know_the_engine(services, monkeypatch, tmp_path):
    eng = engine(monkeypatch)
    wav, stats = eng.generate(a_brief(), tmp_path)
    assert wav.read_bytes() == WAV and services.calls == ["huggingface"]
    # pipeline.release_blockers approves acestep_cpp with an XL model and nothing else
    assert stats["engine"] == "acestep_cpp" and "xl" in stats["model"]
    assert stats["provider"] == "huggingface" and "skipped_providers" not in stats
    sent = services.payloads[0]
    assert sent["request"]["synth_model"] == "acestep-v15-xl-sft-Q8_0.gguf"
    assert sent.get("ref_url") is None, "hardtech renders unconditioned for fresh drop grooves"
    assert eng.reference_url({**a_brief(), "genre_group": "rap", "attempt": 0}).endswith(".mp3"), "rap reference resolves as URL"
    assert eng.reference_url({**a_brief(), "genre_group": "rap", "attempt": 1}) is None, "odd attempts render unconditioned for fresh beats"


def test_a_service_that_breaks_mid_song_hands_the_take_on_and_is_not_asked_again(services, monkeypatch, tmp_path):
    eng = engine(monkeypatch)
    eng.generate(a_brief(), tmp_path / "1")
    services.fails["huggingface"] = "this month's free credit is used"
    _, second = eng.generate(a_brief(), tmp_path / "2")
    _, third = eng.generate(a_brief(), tmp_path / "3")
    assert services.calls == ["huggingface", "huggingface", "kaggle", "kaggle"]
    assert second["provider"] == third["provider"] == "kaggle"
    assert second["skipped_providers"] == {"huggingface": "this month's free credit is used"}


def test_when_every_service_is_out_it_says_why_for_each(services, monkeypatch, tmp_path):
    services.fails.update(huggingface="check:credit used", kaggle="quota exceeded", worker="weekly GPU quota")
    with pytest.raises(NoGpuLeft) as out:
        engine(monkeypatch).generate(a_brief(), tmp_path)
    assert services.calls == ["kaggle", "worker"], "a service that is down before the song is not asked"
    for why in ("huggingface: credit used", "kaggle: quota exceeded", "worker: weekly GPU quota"):
        assert why in str(out.value)


def test_a_reply_that_is_not_audio_counts_as_a_failure(services, monkeypatch, tmp_path):
    monkeypatch.setattr(cloud_gpu.PROVIDERS["huggingface"], "render",
                        lambda self, payload, out: out.write_bytes(b"<html>") and {})
    _, stats = engine(monkeypatch).generate(a_brief(), tmp_path)
    assert stats["provider"] == "kaggle" and "WAV" in stats["skipped_providers"]["huggingface"]


def test_a_run_can_name_its_service(services, monkeypatch, tmp_path):
    monkeypatch.setenv("ANCHOR_GPU_PROVIDERS", "kaggle")
    engine(monkeypatch).generate(a_brief(), tmp_path)
    assert services.calls == ["kaggle"]
    monkeypatch.setenv("ANCHOR_GPU_PROVIDERS", "mac")
    with pytest.raises(ValueError, match="unknown GPU service mac"):
        cloud_gpu.order()


def test_a_service_without_its_keys_names_them():
    status = cloud_gpu.status()
    assert list(status) == ["huggingface", "kaggle", "worker"]
    assert status["huggingface"] == "not set up (HF_TOKEN, ANCHOR_HF_SPACE)"
    assert all(why.startswith("not set up") for why in status.values())


def test_a_song_with_no_gpu_left_is_held_with_the_reason(monkeypatch, tmp_path):
    from anchor import __main__ as cli
    from anchor import pipeline

    def no_gpu(*a, **k):
        raise NoGpuLeft("no cloud GPU is free: huggingface: quota used")
    monkeypatch.setattr(pipeline, "make", no_gpu)
    assert cli.main(["make", "--date", "2026-12-22", "--out", str(tmp_path)]) == 3
    assert json.loads((tmp_path / "held.json").read_text())["why"] == ["no cloud GPU is free: huggingface: quota used"]


# ------------------------------------------------------------------ the services

def test_the_kaggle_notebook_is_the_worker_and_one_take(monkeypatch, tmp_path):
    payload = {"request": {"seed": 7, "lyrics": "it's \"quoted\"\\n{}\n'''"}}
    source = cloud_gpu.kernel_source(payload)
    compile(source, "kernel.py", "exec")
    sent = re.search(r"_payload = json\.loads\((.*)\)", source).group(1)
    assert json.loads(eval(sent)) == payload  # noqa: S307 - our own literal

    monkeypatch.setenv("KAGGLE_USERNAME", "someone")
    said = []

    def cli(self, *args, timeout=600):
        said.append(args)
        if args[0] == "datasets" and args[1] == "status":
            return "ready"
        if args[0] == "kernels" and args[1] == "push":
            meta = json.loads((Path(args[3]) / "kernel-metadata.json").read_text())
            assert meta["is_private"] and meta["enable_gpu"] and meta["id"] == "someone/anchor-take-7"
            assert meta["dataset_sources"] == ["someone/anchor-models"]
        if args[0] == "kernels" and args[1] == "status":
            if sum(a[0] == "kernels" and a[1] == "status" for a in said) == 1:
                raise ProviderDown("502")           # one bad poll does not abandon the notebook
            return 'has status "KernelWorkerStatus.COMPLETE"'
        if args[0] == "kernels" and args[1] == "output":
            folder = Path(args[4])
            folder.mkdir()
            (folder / "take.wav").write_bytes(WAV)
            (folder / "stats.json").write_text('{"gpu": "Tesla T4"}')
        return ""
    monkeypatch.setattr(cloud_gpu.Kaggle, "_cli", cli)
    monkeypatch.setattr(cloud_gpu.Kaggle, "poll_s", 0)
    assert cloud_gpu.Kaggle().render(payload, tmp_path / "raw.wav") == {"gpu": "Tesla T4"}
    assert (tmp_path / "raw.wav").read_bytes() == WAV
    assert [a[1] for a in said if a[0] == "kernels"] == ["push", "status", "status", "output", "delete"]


def test_a_gpu_machine_of_your_own_renders_over_http(worker, monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "tools" / "cloud-gpu"))
    import server
    monkeypatch.setattr(server, "TOKEN", "tok")
    got = []

    def take(payload, root):
        if payload["request"]["seed"] == 2:
            raise RuntimeError("out of memory")
        got.append(payload)
        folder = tmp_path / "take"
        folder.mkdir()
        (folder / "gen00.wav").write_bytes(WAV)
        return folder / "gen00.wav", {"gpu": "Tesla T4"}
    monkeypatch.setattr(worker, "render", take)
    http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("ANCHOR_CLOUD_GPU_URL", f"http://127.0.0.1:{http.server_address[1]}/")
        monkeypatch.setenv("ANCHOR_CLOUD_GPU_TOKEN", "tok")
        machine = cloud_gpu.Worker()
        machine.poll_s = 0.05
        machine.check()
        payload = {"request": {"seed": 1}, "src_name": "b.mp3", "src_b64": "eA=="}
        assert machine.render(payload, tmp_path / "raw.wav") == {"gpu": "Tesla T4"}
        assert got == [payload] and (tmp_path / "raw.wav").read_bytes() == WAV
        with pytest.raises(OSError, match="500"):
            machine.render({"request": {"seed": 2}}, tmp_path / "raw.wav")
        monkeypatch.setenv("ANCHOR_CLOUD_GPU_TOKEN", "wrong")
        with pytest.raises(OSError, match="401"):
            machine.check()
    finally:
        http.shutdown()


@pytest.fixture
def worker(monkeypatch):
    # another tool has a worker.py too: this one is "worker" only while the test runs
    spec = importlib.util.spec_from_file_location("worker", ROOT / "tools" / "gpu" / "worker.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "worker", module)
    spec.loader.exec_module(module)
    monkeypatch.syspath_prepend(str(ROOT / "tools" / "gpu"))
    return module


def test_the_worker_runs_the_engine_on_cuda_only(worker, tmp_path):
    engine_dir = worker.engine_dir(tmp_path)
    engine_dir.mkdir()
    (engine_dir / "ace-lm").write_text('#!/bin/sh\n[ "$GGML_BACKEND" = CUDA0 ] || exit 9\ncp gen.json gen0.json\n'
                                       'echo "[Ace-LM] Total 3100ms"\n')
    (engine_dir / "ace-synth").write_text('#!/bin/sh\n[ "$GGML_BACKEND" = CUDA0 ] || exit 9\nprintf RIFFdata > gen00.wav\n'
                                          'echo "[DiT-Generate] Total: 19500.4 ms"\n')
    for name in ("ace-lm", "ace-synth"):
        (engine_dir / name).chmod(0o755)
    wav, stats = worker.render({"request": {"lm_model": "x"}}, tmp_path)
    assert wav.read_bytes() == b"RIFFdata" and stats["lm_ms"] == 3100 and stats["dit_ms"] == 19500
    shutil.rmtree(wav.parent)
    (engine_dir / "ace-synth").write_text("#!/bin/sh\necho GGML_BACKEND=CUDA0 not found\nexit 1\n")
    with pytest.raises(RuntimeError, match="CUDA0 not found"):
        worker.render({"request": {}}, tmp_path)


def test_several_takes_of_one_gpu_pass_come_back_as_one_file(worker, tmp_path):
    engine_dir = worker.engine_dir(tmp_path)
    engine_dir.mkdir()
    for n in range(2):
        music.write_wav(tmp_path / f"{n}.wav", np.full((4800, 2), 0.25 * (n + 1), np.float32))
    (engine_dir / "ace-synth").write_text(f'#!/bin/sh\ncp {tmp_path}/0.wav gen0.wav\ncp {tmp_path}/1.wav gen1.wav\n')
    (engine_dir / "ace-synth").chmod(0o755)
    wav, stats = worker.render({"request": {"synth_batch_size": 2}}, tmp_path)
    with wave.open(str(wav)) as f:
        x = np.frombuffer(f.readframes(9600), "<i2").reshape(-1, 2)
    assert stats["batch"] == 2 and len(x) == 9600 and x[0, 0] == 8191 and x[4800, 0] == 16383
    shutil.rmtree(wav.parent)
    wav, stats = worker.render({"request": {}}, tmp_path)
    assert wav.name == "gen0.wav" and stats["batch"] is None, "an ordinary take is the first file, as before"
    shutil.rmtree(wav.parent)


def test_a_render_is_made_ready_before_the_gpu_starts(worker, monkeypatch, tmp_path):
    """Downloads and the first read of the models happen in ready(): GPU seconds are the ones that run out."""
    (tmp_path / "models").mkdir()
    read = []
    for name in worker.MODELS:
        (tmp_path / "models" / name).write_bytes(b"x")
    real = open
    monkeypatch.setattr("builtins.open", lambda f, *a, **k: (read.append(Path(f).name), real(f, *a, **k))[1])
    monkeypatch.setattr(worker, "fetch", lambda url, dest: dest.write_bytes(b"the voice"))
    sent = {"request": {"synth_model": "acestep-v15-xl-base-Q8_0", "lm_model": "acestep-5Hz-lm-4B-Q8_0.gguf"},
            "ref_url": "https://example.com/voice.wav?x=1"}
    payload = worker.ready(sent, tmp_path, tmp_path)
    assert {n for n in read if n.endswith(".gguf")} == set(worker.MODELS) - {"acestep-v15-xl-sft-Q8_0.gguf"}
    assert payload["ref_path"] == str(tmp_path / "ref.wav") and not payload["ref_url"]
    monkeypatch.undo()
    engine_dir = worker.engine_dir(tmp_path)
    engine_dir.mkdir()
    (engine_dir / "ace-lm").write_text("#!/bin/sh\ncp gen.json gen0.json\n")
    (engine_dir / "ace-synth").write_text('#!/bin/sh\nfor a; do last=$a; done\n[ "$(cat "$last")" = "the voice" ] '
                                          '|| exit 9\nprintf RIFFsung > gen00.wav\n')
    for name in ("ace-lm", "ace-synth"):
        (engine_dir / name).chmod(0o755)
    monkeypatch.setattr(worker, "fetch", lambda *a: pytest.fail("downloaded while the GPU was running"))
    wav, _ = worker.render(payload, tmp_path)
    assert wav.read_bytes() == b"RIFFsung"
    shutil.rmtree(wav.parent)
    with pytest.raises(ValueError, match="https"):
        worker.ready({"request": {}, "ref_url": "file:///etc/passwd"}, tmp_path, tmp_path)


def test_a_backing_track_reaches_the_engine_as_the_source_audio(services, worker, monkeypatch, tmp_path):
    backing = tmp_path / "backing.mp3"
    backing.write_bytes(b"ID3 the beat")
    job = {**a_brief(), "src_audio": str(backing),
           "engine_request": {"task_type": "lego", "track": "vocals", "synth_model": "acestep-v15-xl-base-Q8_0"}}   # no .gguf, as in anchor.toml
    eng = engine(monkeypatch)
    assert eng.sings_over
    _, stats = eng.generate(job, tmp_path / "out")
    payload = services.payloads[0]
    assert payload["request"]["track"] == "vocals" and stats["model"] == "acestep-v15-xl-base-Q8_0.gguf"
    engine_dir = worker.engine_dir(tmp_path)
    engine_dir.mkdir()
    (engine_dir / "ace-lm").write_text("#!/bin/sh\ncp gen.json gen0.json\n")
    (engine_dir / "ace-synth").write_text('#!/bin/sh\nfor a; do last=$a; done\n[ "$(cat "$last")" = "ID3 the beat" ] '
                                          '|| exit 9\nprintf RIFFsung > gen00.wav\n')
    for name in ("ace-lm", "ace-synth"):
        (engine_dir / name).chmod(0o755)
    wav, _ = worker.render(payload, tmp_path)
    assert wav.read_bytes() == b"RIFFsung"
    shutil.rmtree(wav.parent)

    # worker also accepts src_path directly (used by Kaggle private dataset input)
    wav2, _ = worker.render({"request": payload["request"], "src_path": str(backing)}, tmp_path)
    assert wav2.read_bytes() == b"RIFFsung"
    shutil.rmtree(wav2.parent)

    # Kaggle uploads the backing track to a private dataset and passes src_path instead of src_b64
    monkeypatch.setenv("KAGGLE_USERNAME", "someone")
    said = []

    def cli(self, *args, timeout=600):
        said.append(args)
        if args[0] == "datasets" and args[1] == "version":
            raise ProviderDown("404 not found")
        if args[0] == "kernels" and args[1] == "push":
            meta = json.loads((Path(args[3]) / "kernel-metadata.json").read_text())
            assert meta["dataset_sources"] == ["someone/anchor-backing"]
            src = (Path(args[3]) / "kernel.py").read_text()
            sent = json.loads(eval(re.search(r"_payload = json\.loads\((.*)\)", src).group(1)))  # noqa: S307
            assert "src_b64" not in sent and sent["src_path"] == "/kaggle/input/anchor-backing/backing.mp3"
        if args[0] == "kernels" and args[1] == "status":
            return 'has status "KernelWorkerStatus.COMPLETE"'
        if args[0] == "kernels" and args[1] == "output":
            folder = Path(args[4])
            folder.mkdir()
            (folder / "take.wav").write_bytes(WAV)
            (folder / "stats.json").write_text('{"gpu": "Tesla T4"}')
        return ""

    monkeypatch.setattr(cloud_gpu.Kaggle, "_cli", cli)
    monkeypatch.setattr(cloud_gpu.Kaggle, "poll_s", 0)
    assert cloud_gpu.Kaggle().render(payload, tmp_path / "raw.wav") == {"gpu": "Tesla T4"}
    assert ("datasets", "create") in [(a[0], a[1]) for a in said]


def test_worker_skips_unused_models_and_reuses_kaggle_cache(worker, monkeypatch, tmp_path):
    req = {"synth_model": "acestep-v15-xl-sft-Q8_0.gguf", "lm_model": "acestep-5Hz-lm-4B-Q8_0.gguf"}
    need = worker.needed_models(req)
    assert "acestep-v15-xl-base-Q8_0.gguf" not in need
    assert set(need) == {
        "acestep-v15-xl-sft-Q8_0.gguf",
        "acestep-5Hz-lm-4B-Q8_0.gguf",
        "Qwen3-Embedding-0.6B-Q8_0.gguf",
        "vae-BF16.gguf",
    }

    # Pre-cached models in a mounted dataset dir are symlinked with zero downloads
    root = tmp_path / "root"
    worker.engine_dir(root).mkdir(parents=True)
    (root / "libs" / "nvidia").mkdir(parents=True)
    cache = tmp_path / "kaggle-models"
    cache.mkdir()
    monkeypatch.setattr(worker, "MODELS", {"a.gguf": 4, "b.gguf": 4, "unused.gguf": 4})
    (cache / "a.gguf").write_bytes(b"1234")
    fetched = []

    def fake_fetch(url, dest):
        fetched.append(dest.name)
        dest.write_bytes(b"5678")

    monkeypatch.setattr(worker, "fetch", fake_fetch)
    worker.ensure(root, need=["a.gguf", "b.gguf"], model_dirs=[cache])
    assert (root / "models" / "a.gguf").is_symlink()
    assert fetched == ["b.gguf"]
    assert not (root / "models" / "unused.gguf").exists()


def test_worker_pool_fails_over_across_backup_endpoints(worker, monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "tools" / "cloud-gpu"))
    import server
    monkeypatch.setattr(server, "TOKEN", "tok")

    def make_handler(fail: bool):
        class H(server.Handler):
            def do_GET(self):
                if fail and self.path == "/health":
                    self.send_response(503)
                    self.end_headers()
                    return
                super().do_GET()

            def do_POST(self):
                if fail and self.path == "/render":
                    self.send_response(500)
                    self.end_headers()
                    return
                super().do_POST()
        return H

    def take(payload, root):
        folder = tmp_path / "pool-take"
        folder.mkdir(exist_ok=True)
        (folder / "gen00.wav").write_bytes(WAV)
        return folder / "gen00.wav", {"gpu": "Backup T4"}

    monkeypatch.setattr(server.worker, "render", take)
    bad = server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(fail=True))
    good = server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(fail=False))
    threading.Thread(target=bad.serve_forever, daemon=True).start()
    threading.Thread(target=good.serve_forever, daemon=True).start()
    try:
        u1 = f"http://127.0.0.1:{bad.server_address[1]}"
        u2 = f"http://127.0.0.1:{good.server_address[1]}"
        monkeypatch.setenv("ANCHOR_CLOUD_GPU_URLS", f"{u1}, {u2}")
        monkeypatch.setenv("ANCHOR_CLOUD_GPU_TOKEN", "tok")
        machine = cloud_gpu.Worker()
        machine.poll_s = 0.05
        machine.check()
        stats = machine.render({"request": {"seed": 9}}, tmp_path / "raw.wav")
        assert stats["gpu"] == "Backup T4" and stats["failover"] is True and stats["endpoint"] == u2
        assert (tmp_path / "raw.wav").read_bytes() == WAV
    finally:
        bad.shutdown()
        good.shutdown()


def test_the_worker_downloads_the_models_the_profile_asks_for(worker):
    settings = music.renderer_settings(config.load_profile().music, "cloud_gpu")
    assert {settings["dit_model"] + ".gguf", "acestep-v15-xl-base-Q8_0.gguf", settings["lm_model"] + ".gguf"} <= set(worker.MODELS)
    assert re.fullmatch(r"[0-9a-f]{64}", worker.ENGINE_SHA256)


# ------------------------------------------------------------------ the workflow

def where_script() -> str:
    block = WF.split("        id: where\n", 1)[1].split("        run: |\n", 1)[1]
    lines = []
    for line in block.splitlines():
        if line.strip() and not line.startswith("          "):
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines))


@pytest.mark.parametrize("want,ready,seen_age,renderer,expected_runs_on", [
    ("auto", "huggingface,kaggle", 60, "cloud_gpu", '"ubuntu-24.04"'),
    ("auto", "", 60, "mac", '["self-hosted","macOS","ARM64","anchor-gpu"]'),
    ("auto", "", 3600, "cpu", '"ubuntu-24.04"'),
    ("auto", "", None, "cpu", '"ubuntu-24.04"'),
    ("kaggle", "kaggle", None, "cloud_gpu", '"ubuntu-24.04"'),
    ("kaggle", "", None, "wait", '"ubuntu-24.04"'),
    ("mac", "", 60, "mac", '["self-hosted","macOS","ARM64","anchor-gpu"]'),
    ("mac", "", 3600, "wait", '"ubuntu-24.04"'),
    ("cpu", "huggingface", 60, "cpu", '"ubuntu-24.04"'),
])
def test_a_cloud_gpu_comes_first_then_mac_then_githubs_cpu(tmp_path, want, ready, seen_age, renderer, expected_runs_on):
    import time
    fake = tmp_path / "python"
    fake.write_text(f'#!/bin/sh\necho "huggingface: said why" >&2\necho "only=$ANCHOR_GPU_PROVIDERS" >&2\necho "{ready}"\n')
    fake.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "WANT": want, "GITHUB_OUTPUT": str(out)}
    if seen_age is not None:
        env["SEEN"] = str(int(time.time()) - seen_age)
    said = subprocess.run(["bash", "-e", "-c", where_script()], env=env, cwd=tmp_path, check=True,
                          capture_output=True, text=True).stderr
    assert out.read_text().splitlines() == [f"runs_on={expected_runs_on}", f"renderer={renderer}"]
    if want not in ("cpu", "mac"):
        assert "huggingface: said why" in said and f"only={'' if want == 'auto' else want}\n" in said


def test_renderer_options_include_cloud_mac_and_cpu():
    assert "options: [auto, huggingface, kaggle, worker, mac, cpu]" in WF
    assert "steps.where.outputs.renderer == 'wait'" in WF


def run_hold(tmp_path, made="", held=None, want="auto", seen_age=None, renderer="cloud_gpu"):
    """The hold-alert step with a fake gh, git and python -m anchor."""
    import time
    block = WF.split("      - name: Tell Anchit when a drop was held", 1)[1].split("        run: |\n", 1)[1]
    block = block.split("\n  report-failure:", 1)[0]
    work = tmp_path / f"hold{len(list(tmp_path.iterdir()))}"
    (work / "held" / "held-1").mkdir(parents=True)
    if held:
        (work / "held" / "held-1" / "held.json").write_text(json.dumps(held, indent=2))
    calls = work / "calls"
    calls.write_text("")
    (work / "gh").write_text(f"""#!/bin/sh
case "$*" in *"issue list"*) ;; *) echo "$@" >> {calls};; esac
""")
    (work / "git").write_text("#!/bin/sh\n")
    (work / "python").write_text(f'#!/bin/sh\n[ "$2" = anchor ] || exec {sys.executable} "$@"\n')
    for name in ("gh", "git", "python"):
        (work / name).chmod(0o755)
    env = {"PATH": f"{work}:{os.environ['PATH']}", "MADE": made, "DROPS": '["2026-12-22"]', "PLAN_RESULT": "success",
           "WANT": want, "RENDERER": renderer, "MAKE_RESULT": "success", "PAGES_RESULT": "success",
           "RUN_URL": "u", "ROBOT_NAME": "r", "ROBOT_EMAIL": "e"}
    if seen_age is not None:
        env["SEEN"] = str(int(time.time()) - seen_age)
    subprocess.run(["bash", "-e", "-c", textwrap.dedent(block)], env=env, cwd=work, check=True, capture_output=True)
    return calls.read_text()


def test_gpus_that_run_out_part_way_hand_the_slot_to_the_cpu(tmp_path):
    out = {"why": ["no cloud GPU is free: huggingface: quota used"], "no_gpu": True}
    assert run_hold(tmp_path, held=out) == "workflow run daily.yml --ref main -f renderer=cpu\n"
    assert run_hold(tmp_path, held=out, seen_age=60, renderer="cloud_gpu") == "workflow run daily.yml --ref main -f renderer=mac -f handoff=true\n"
    assert run_hold(tmp_path, held=out, seen_age=60, renderer="mac") == "workflow run daily.yml --ref main -f renderer=cpu\n"
    assert run_hold(tmp_path, held=out, seen_age=3600, renderer="cloud_gpu") == "workflow run daily.yml --ref main -f renderer=cpu\n"
    assert "held by its own checks" in run_hold(tmp_path, held=out, want="huggingface"), "a service asked for by name: no CPU"
    assert "held by its own checks" in run_hold(tmp_path, held={"why": ["silence"]})


def test_a_mac_that_took_over_from_the_gpus_still_falls_back_to_the_cpu():
    """A run handed to the Mac must not end there when the Mac never takes the song; one started by
    hand for the Mac alone still waits for it. The next song starts again from the cloud GPUs."""
    import yaml
    jobs = yaml.safe_load(WF)["jobs"]
    for job in ("mac-watch", "mac-alive", "make", "hold-alert"):
        wants = [step["env"]["WANT"] for step in jobs[job]["steps"] if "WANT" in step.get("env", {})]
        assert wants == ["${{ inputs.handoff && 'auto' || inputs.renderer || 'auto' }}"], job
    assert "inputs.renderer != 'cpu' && !inputs.handoff && inputs.renderer || 'auto'" in WF


def test_every_model_a_renderer_asks_for_is_downloaded_there(monkeypatch, worker):
    """2026-12-23: the producer asked the CPU for the XL base model, which only the GPUs have, and
    every song of the day crashed. Check cpu, mac and cloud_gpu alike."""
    from anchor.producer import room
    listed_cpu = re.search(r"^  MODEL_FILES: >-\n((?:    .+\n)+)", WF, re.M).group(1)
    listed_mac = re.search(r"^  MAC_MODEL_FILES: >-\n((?:    .+\n)+)", WF, re.M).group(1)
    files = {
        "cpu": {e.split(":")[0] for e in listed_cpu.split()},
        "mac": {e.split(":")[0] for e in listed_mac.split()},
        "cloud_gpu": set(worker.MODELS),
    }

    class Singer:
        sings_over = True
    for renderer, have in files.items():
        monkeypatch.setenv("ANCHOR_RENDERER", renderer)
        profile = config.load_profile().music
        asked = music.renderer_settings(profile, renderer)
        with_producer = profile | {"producer": {**(profile.get("producer") or {}), "enabled": True}}
        seated = room.seat(Singer(), with_producer, [])
        assert {f"{m}.gguf" for m in (asked["dit_model"], asked["lm_model"], seated.model)} <= have, renderer


def test_a_hung_or_failed_space_hands_the_take_on(monkeypatch, tmp_path):
    monkeypatch.setenv("HF_TOKEN", "hf_x")
    monkeypatch.setenv("ANCHOR_HF_SPACE", "me/space")
    stages = iter(["APP_STARTING", "RUNNING"])
    space = cloud_gpu.HuggingFace()
    space.poll_s = 0
    monkeypatch.setattr(space, "_stage", lambda: next(stages, "RUNNING"))

    def hang(cmd, timeout, **k):
        raise subprocess.TimeoutExpired(cmd, timeout)
    monkeypatch.setattr(cloud_gpu.subprocess, "run", hang)
    with pytest.raises(ProviderDown, match="no answer"):
        space.render({}, tmp_path / "raw.wav")
    monkeypatch.setattr(space, "_stage", lambda: "RUNTIME_ERROR")
    with pytest.raises(ProviderDown, match="RUNTIME_ERROR"):
        space.check()


def test_reasons_never_carry_a_key_or_a_name(monkeypatch):
    monkeypatch.setenv("KAGGLE_USERNAME", "someone")
    assert cloud_gpu.why(cloud_gpu.Kaggle(), RuntimeError("403 for someone/anchor-take-7")) == "403 for ***/anchor-take-7"


def test_kaggle_without_hours_left_is_not_ready(monkeypatch):
    monkeypatch.setattr(cloud_gpu.Kaggle, "_cli", lambda *a, **k: '[{"resource": "GPU", "remaining": "0.10h"}]')
    with pytest.raises(ProviderDown, match="hours are used"):
        cloud_gpu.Kaggle().check()


def test_kaggle_cli_forwards_key_to_api_token(monkeypatch):
    seen = {}

    def fake_run(cmd, *, env=None, **kwargs):
        seen["cmd"] = cmd
        seen["token"] = (env or {}).get("KAGGLE_API_TOKEN")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.delenv("KAGGLE_API_TOKEN", raising=False)
    monkeypatch.setenv("KAGGLE_KEY", "KGAT_secret_token")
    monkeypatch.setattr(cloud_gpu.subprocess, "run", fake_run)
    assert cloud_gpu.Kaggle()._cli("quota", "--format", "json") == "ok"
    assert seen == {"cmd": ["kaggle", "quota", "--format", "json"], "token": "KGAT_secret_token"}


def test_the_space_and_the_worker_are_valid_python():
    for name in ("space/app.py", "deploy_space.py", "worker.py"):
        path = ROOT / "tools" / "gpu" / name
        assert subprocess.run([sys.executable, "-m", "py_compile", str(path)]).returncode == 0, name
    assert subprocess.run(["bash", "-n", str(ROOT / "tools" / "cloud-gpu" / "setup_cloud_gpu.sh")]).returncode == 0


def test_huggingface_fails_over_across_backup_spaces(monkeypatch, tmp_path):
    monkeypatch.setenv("ANCHOR_HF_SPACE", "u1/space-a")
    monkeypatch.setenv("HF_TOKEN", "hf_tok1")
    monkeypatch.setenv("ANCHOR_HF_SPACE_2", "u2/space-b")
    monkeypatch.setenv("HF_TOKEN_2", "hf_tok2")
    space = cloud_gpu.HuggingFace()
    space.poll_s = 0
    stages = {"u1/space-a": "RUNTIME_ERROR", "u2/space-b": "RUNNING"}
    monkeypatch.setattr(space, "_stage", lambda sp=None, tok=None: stages[sp])
    space.check()  # backup space is healthy even though primary is RUNTIME_ERROR

    stages["u1/space-a"] = "RUNNING"
    tried = []

    def fake_run(cmd, *, env=None, **kwargs):
        sp = (env or {}).get("ANCHOR_HF_SPACE")
        tok = (env or {}).get("HF_TOKEN")
        tried.append((sp, tok))
        if sp == "u1/space-a":
            return subprocess.CompletedProcess(cmd, 1, "", "ZeroGPU daily quota exceeded")
        Path(cmd[-1]).write_bytes(WAV)
        return subprocess.CompletedProcess(cmd, 0, '{"gpu": "ZeroGPU Backup"}\n', "")

    monkeypatch.setattr(cloud_gpu.subprocess, "run", fake_run)
    stats = space.render({"request": {"seed": 1}}, tmp_path / "raw.wav")
    assert tried == [("u1/space-a", "hf_tok1"), ("u2/space-b", "hf_tok2")]
    assert stats["gpu"] == "ZeroGPU Backup" and stats["failover"] is True
    assert (tmp_path / "raw.wav").read_bytes() == WAV


def test_kaggle_fails_over_across_backup_accounts(monkeypatch, tmp_path):
    monkeypatch.setenv("KAGGLE_USERNAME", "acct1")
    monkeypatch.setenv("KAGGLE_KEY", "KGAT_1")
    monkeypatch.setenv("KAGGLE_USERNAME_2", "acct2")
    monkeypatch.setenv("KAGGLE_KEY_2", "KGAT_2")
    k = cloud_gpu.Kaggle()
    k.poll_s = 0
    seen_tokens = []

    def fake_cli(self, *args, timeout=600):
        tok = getattr(self, "_active_token", None)
        seen_tokens.append((tok, args[:2]))
        if args[:2] == ("quota", "--format"):
            if tok == "KGAT_1":
                return '[{"resource": "GPU", "remaining": "0.00h"}]'
            return '[{"resource": "GPU", "remaining": "28.5h"}]'
        if args[:2] == ("datasets", "status"):
            return "ready"
        if args[:2] == ("kernels", "push"):
            if tok == "KGAT_1":
                raise ProviderDown("weekly GPU quota exceeded")
            return "pushed"
        if args[:2] == ("kernels", "status"):
            return 'has status "KernelWorkerStatus.COMPLETE"'
        if args[:2] == ("kernels", "output"):
            folder = Path(args[4])
            folder.mkdir()
            (folder / "take.wav").write_bytes(WAV)
            (folder / "stats.json").write_text('{"gpu": "Tesla T4 Backup"}')
        return ""

    monkeypatch.setattr(cloud_gpu.Kaggle, "_cli", fake_cli)
    k.check()  # acct2 has 28.5h even though acct1 has 0.00h
    stats = k.render({"request": {"seed": 42}}, tmp_path / "raw.wav")
    assert stats["gpu"] == "Tesla T4 Backup" and stats["failover"] is True
    assert (tmp_path / "raw.wav").read_bytes() == WAV
    assert any(tok == "KGAT_1" and cmd == ("kernels", "push") for tok, cmd in seen_tokens)
    assert any(tok == "KGAT_2" and cmd == ("kernels", "push") for tok, cmd in seen_tokens)

