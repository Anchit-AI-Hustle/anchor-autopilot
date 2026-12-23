"""Every take is offered to the cloud GPU services in turn until one renders it (anchor/cloud_gpu.py)."""
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from anchor import brief, cloud_gpu, config, music
from anchor.cloud_gpu import NoGpuLeft, ProviderDown

ROOT = Path(__file__).resolve().parent.parent
WF = (ROOT / ".github" / "workflows" / "daily.yml").read_text()
WAV = b"RIFF" + bytes(60)
KEYS = ("ANCHOR_GPU_PROVIDERS", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "HF_TOKEN", "ANCHOR_HF_SPACE",
        "KAGGLE_USERNAME", "KAGGLE_KEY", "ANCHOR_CLOUD_GPU_URL", "ANCHOR_CLOUD_GPU_TOKEN")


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
    names = ("modal", "huggingface", "kaggle")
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
    assert wav.read_bytes() == WAV and services.calls == ["modal"]
    # pipeline.release_blockers approves acestep_cpp with an XL model and nothing else
    assert stats["engine"] == "acestep_cpp" and "xl" in stats["model"]
    assert stats["provider"] == "modal" and "skipped_providers" not in stats
    sent = services.payloads[0]
    assert sent["request"]["synth_model"] == "acestep-v15-xl-sft-Q8_0.gguf"
    assert sent["ref_url"].endswith("project-mayhem.mp3"), "the hard tech reference, as an address"


def test_a_service_that_breaks_mid_song_hands_the_take_on_and_is_not_asked_again(services, monkeypatch, tmp_path):
    eng = engine(monkeypatch)
    eng.generate(a_brief(), tmp_path / "1")
    services.fails["modal"] = "this month's free credit is used"
    _, second = eng.generate(a_brief(), tmp_path / "2")
    _, third = eng.generate(a_brief(), tmp_path / "3")
    assert services.calls == ["modal", "modal", "huggingface", "huggingface"]
    assert second["provider"] == third["provider"] == "huggingface"
    assert second["skipped_providers"] == {"modal": "this month's free credit is used"}


def test_when_every_service_is_out_it_says_why_for_each(services, monkeypatch, tmp_path):
    services.fails.update(modal="check:credit used", huggingface="quota exceeded", kaggle="weekly GPU quota")
    with pytest.raises(NoGpuLeft) as out:
        engine(monkeypatch).generate(a_brief(), tmp_path)
    assert services.calls == ["huggingface", "kaggle"], "a service that is down before the song is not asked"
    for why in ("modal: credit used", "huggingface: quota exceeded", "kaggle: weekly GPU quota"):
        assert why in str(out.value)


def test_a_reply_that_is_not_audio_counts_as_a_failure(services, monkeypatch, tmp_path):
    monkeypatch.setattr(cloud_gpu.PROVIDERS["modal"], "render",
                        lambda self, payload, out: out.write_bytes(b"<html>") and {})
    _, stats = engine(monkeypatch).generate(a_brief(), tmp_path)
    assert stats["provider"] == "huggingface" and "WAV" in stats["skipped_providers"]["modal"]


def test_a_run_can_name_its_service(services, monkeypatch, tmp_path):
    monkeypatch.setenv("ANCHOR_GPU_PROVIDERS", "kaggle")
    engine(monkeypatch).generate(a_brief(), tmp_path)
    assert services.calls == ["kaggle"]
    monkeypatch.setenv("ANCHOR_GPU_PROVIDERS", "mac")
    with pytest.raises(ValueError, match="unknown GPU service mac"):
        cloud_gpu.order()


def test_a_service_without_its_keys_names_them():
    status = cloud_gpu.status()
    assert list(status) == ["modal", "huggingface", "kaggle", "worker"]
    assert status["modal"] == "not set up (MODAL_TOKEN_ID, MODAL_TOKEN_SECRET)"
    assert all(why.startswith("not set up") for why in status.values())


def test_a_song_with_no_gpu_left_is_held_with_the_reason(monkeypatch, tmp_path):
    from anchor import __main__ as cli
    from anchor import pipeline

    def no_gpu(*a, **k):
        raise NoGpuLeft("no cloud GPU is free: modal: credit used")
    monkeypatch.setattr(pipeline, "make", no_gpu)
    assert cli.main(["make", "--date", "2026-12-22", "--out", str(tmp_path)]) == 3
    assert json.loads((tmp_path / "held.json").read_text())["why"] == ["no cloud GPU is free: modal: credit used"]


# ------------------------------------------------------------------ the services

def test_the_kaggle_notebook_is_the_worker_and_one_take(monkeypatch, tmp_path):
    payload = {"request": {"seed": 7, "lyrics": "it's \"quoted\"\\n{}\n'''"}}
    source = cloud_gpu.kernel_source(payload)
    compile(source, "kernel.py", "exec")
    sent = re.search(r"render\(json\.loads\((.*)\), ROOT\)", source).group(1)
    assert json.loads(eval(sent)) == payload  # noqa: S307 - our own literal

    monkeypatch.setenv("KAGGLE_USERNAME", "someone")
    said = []

    def cli(self, *args, timeout=600):
        said.append(args)
        if args[1] == "push":
            meta = json.loads((Path(args[3]) / "kernel-metadata.json").read_text())
            assert meta["is_private"] and meta["enable_gpu"] and meta["id"] == "someone/anchor-take-7"
        if args[1] == "status":
            if sum(a[1] == "status" for a in said) == 1:
                raise ProviderDown("502")           # one bad poll does not abandon the notebook
            return 'has status "KernelWorkerStatus.COMPLETE"'
        if args[1] == "output":
            folder = Path(args[4])
            folder.mkdir()
            (folder / "take.wav").write_bytes(WAV)
            (folder / "stats.json").write_text('{"gpu": "Tesla T4"}')
        return ""
    monkeypatch.setattr(cloud_gpu.Kaggle, "_cli", cli)
    monkeypatch.setattr(cloud_gpu.Kaggle, "poll_s", 0)
    assert cloud_gpu.Kaggle().render(payload, tmp_path / "raw.wav") == {"gpu": "Tesla T4"}
    assert (tmp_path / "raw.wav").read_bytes() == WAV
    assert [a[1] for a in said] == ["push", "status", "status", "output", "delete"]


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
    monkeypatch.syspath_prepend(str(ROOT / "tools" / "gpu"))
    import worker
    return worker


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
    with pytest.raises(ProviderDown, match="backing track"):
        cloud_gpu.Kaggle().render(payload, tmp_path / "raw.wav")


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


@pytest.mark.parametrize("want,ready,renderer", [
    ("auto", "modal,kaggle", "cloud_gpu"), ("auto", "", "cpu"),
    ("kaggle", "kaggle", "cloud_gpu"), ("cpu", "modal", "cpu")])
def test_with_no_gpu_ready_github_cpu_makes_the_song(tmp_path, want, ready, renderer):
    fake = tmp_path / "python"
    fake.write_text(f'#!/bin/sh\necho "modal: said why" >&2\necho "only=$ANCHOR_GPU_PROVIDERS" >&2\necho "{ready}"\n')
    fake.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "WANT": want, "GITHUB_OUTPUT": str(out)}
    said = subprocess.run(["bash", "-e", "-c", where_script()], env=env, cwd=tmp_path, check=True,
                          capture_output=True, text=True).stdout
    wrote = out.read_text().splitlines()
    assert 'runs_on="ubuntu-24.04"' in wrote
    assert [line for line in wrote if line.startswith("renderer=")] == [f"renderer={renderer}"]
    if want != "cpu":
        assert "modal: said why" in said and f"only={'' if want == 'auto' else want}\n" in said


def test_scheduled_songs_never_render_on_the_mac_and_the_cpu_is_the_last_resort():
    """Anchit, 2026-12-22: "ensure continuous song generation one after the other - laptop being on
    must not be a blocker": no free GPU means GitHub's CPU, never the Mac and never an empty day."""
    assert "options: [auto, modal, huggingface, kaggle, worker, cpu]" in WF
    assert "renderer=mac" not in where_script() and "renderer=wait" not in where_script()
    assert 'echo "renderer=cpu" >> "$GITHUB_OUTPUT"' in where_script()
    assert "-f renderer=cpu -f date=\"$DATE\"" in WF and '"no_gpu": true' in WF


def run_hold(tmp_path, made="", held=None, want="auto"):
    """The hold-alert step with a fake gh, git and python -m anchor."""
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
           "WANT": want, "MAKE_RESULT": "success", "PAGES_RESULT": "success", "RUN_URL": "u", "ROBOT_NAME": "r", "ROBOT_EMAIL": "e"}
    subprocess.run(["bash", "-e", "-c", textwrap.dedent(block)], env=env, cwd=work, check=True, capture_output=True)
    return calls.read_text()


def hand_over(tmp_path, held, dry="false") -> str:
    """The make step's hand-over to the CPU after `anchor make` ended with 3, with a fake gh."""
    block = WF[WF.index('          if [ "$RC" = 3 ] && grep'):]
    block = textwrap.dedent(block[:block.index("\n          fi\n") + len("\n          fi\n")])
    block = block.replace("${{ inputs.dry_run || false }}", dry).replace("${{ github.ref_name }}", "main")
    assert "${{" not in block
    work = tmp_path / f"make{len(list(tmp_path.iterdir()))}"
    (work / "build" / "2026-12-22").mkdir(parents=True)
    (work / "build" / "2026-12-22" / "held.json").write_text(json.dumps(held, indent=2))
    (work / "gh").write_text(f'#!/bin/sh\necho "$@" >> {work}/calls\n')
    (work / "gh").chmod(0o755)
    env = {"PATH": f"{work}:{os.environ['PATH']}", "RC": "3", "DATE": "2026-12-22"}
    subprocess.run(["bash", "-e", "-c", block], env=env, cwd=work, check=True, capture_output=True)
    calls = work / "calls"
    return calls.read_text() if calls.exists() else ""


def test_gpus_that_run_out_part_way_hand_the_slot_to_the_cpu(tmp_path):
    out = {"why": ["no cloud GPU is free: modal: credit used"], "no_gpu": True}
    assert hand_over(tmp_path, out) == "workflow run daily.yml --ref main -f renderer=cpu -f date=2026-12-22\n"
    assert hand_over(tmp_path, out, dry="true") == ""
    assert hand_over(tmp_path, {"why": ["silence"]}) == "", "a song its checks refused is not made again on the CPU"
    assert "Songs are waiting" in run_hold(tmp_path, held=out)
    assert "held by its own checks" in run_hold(tmp_path, held={"why": ["silence"]})


def test_every_model_a_renderer_asks_for_is_downloaded_there(monkeypatch, worker):
    """2026-12-23: the producer asked the CPU for the XL base model, which only the GPUs have, and
    every song of the day crashed."""
    from anchor.producer import room
    listed = re.search(r"^  MODEL_FILES: >-\n((?:    .+\n)+)", WF, re.M).group(1)
    files = {"cpu": {e.split(":")[0] for e in listed.split()}, "cloud_gpu": set(worker.MODELS)}

    class Singer:
        sings_over = True
    for renderer, have in files.items():
        monkeypatch.setenv("ANCHOR_RENDERER", renderer)
        profile = config.load_profile().music
        asked = music.renderer_settings(profile, renderer)
        seated = room.seat(Singer(), profile, [])
        assert {f"{m}.gguf" for m in (asked["dit_model"], asked["lm_model"], seated.model)} <= have, renderer


def test_a_hung_modal_call_is_cancelled(monkeypatch, tmp_path):
    cancelled = []

    class Call:
        def get(self, timeout):
            raise TimeoutError

        def cancel(self):
            cancelled.append(1)
    fake = type("modal", (), {"Function": type("F", (), {
        "from_name": staticmethod(lambda *a: type("G", (), {"spawn": lambda self, *a: Call()})())})})
    monkeypatch.setitem(sys.modules, "modal", fake)
    with pytest.raises(ProviderDown, match="no answer"):
        cloud_gpu.Modal().render({}, tmp_path / "raw.wav")
    assert cancelled == [1]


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


@pytest.fixture
def modal_app(monkeypatch, tmp_path, worker):
    pytest.importorskip("modal")
    import modal_app
    monkeypatch.setattr(modal_app, "LEDGER", tmp_path / "spend.json")
    monkeypatch.setattr(modal_app, "volume", type("V", (), {"reload": lambda s: None, "commit": lambda s: None})())
    return modal_app


def test_the_modal_cap_counts_every_take_and_stops_before_the_credit(modal_app, worker, monkeypatch, tmp_path):
    wav = tmp_path / "t" / "gen00.wav"

    def take(*a, **k):
        assert json.loads(modal_app.LEDGER.read_text())[-1][1] == modal_app.MAX_TAKE_USD, "reserved while it runs"
        wav.parent.mkdir(exist_ok=True)
        wav.write_bytes(WAV)
        return wav, {}
    monkeypatch.setattr(worker, "render", take)
    render, budget = modal_app.render.local, modal_app.budget_left.local
    assert render({})[0] == WAV
    rows = json.loads(modal_app.LEDGER.read_text())
    assert len(rows) == 1 and 0 < rows[0][1] < modal_app.MAX_TAKE_USD
    import time
    modal_app.LEDGER.write_text(json.dumps([[time.time(), modal_app.CAP_USD - modal_app.MAX_TAKE_USD]]))
    assert budget() <= 0, "not ready as soon as one more take might not fit"
    with pytest.raises(RuntimeError, match="credit is used"):
        render({})


def test_the_modal_app_and_the_space_are_valid_python():
    for name in ("modal_app.py", "space/app.py", "deploy_space.py", "worker.py"):
        path = ROOT / "tools" / "gpu" / name
        assert subprocess.run([sys.executable, "-m", "py_compile", str(path)]).returncode == 0, name
    assert subprocess.run(["bash", "-n", str(ROOT / "tools" / "cloud-gpu" / "setup_cloud_gpu.sh")]).returncode == 0
