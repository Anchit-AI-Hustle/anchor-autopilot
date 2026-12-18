"""Kaggle as the third rendering path (Anchit, 2026-12-18: "Do it then"): an explicit opt-in
beside the Mac and the CPU that renders on Kaggle's free T4 GPU, and that fails loudly instead
of quietly producing nothing or dropping to the CPU."""
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows" / "daily.yml"
TOOL = ROOT / "tools" / "kaggle-render.py"
KERNEL = ROOT / "tools" / "kaggle" / "kernel.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("kaggle_render", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_step() -> str:
    text = WF.read_text()
    return text.split("      - name: Make the drop", 1)[1].split("\n      - name: Keep song gate", 1)[0]


# ------------------------------------------------------------------ the workflow's shape

def test_the_workflow_offers_kaggle_and_auto_never_picks_it():
    text = WF.read_text()
    block = text.split("      renderer:\n", 1)[1].split("      from_run:\n", 1)[0]
    m_opts = re.search(r"options:\s*\[([^\]]+)\]", block)
    m_def = re.search(r"default:\s*(\S+)", block)
    assert m_opts and "kaggle" in [o.strip() for o in m_opts.group(1).split(",")]
    assert m_def and m_def.group(1) == "auto"
    plan = text.split("      - name: Pick where the songs render", 1)[1].split("      # 2026-11-28 audit", 1)[0]
    kaggle = plan.split('if [ "$WANT" = "kaggle" ]', 1)[1].split("fi\n", 1)[0]
    assert 'echo "renderer=kaggle"' in kaggle and 'runs_on="ubuntu-24.04"' in kaggle
    # auto is untouched by kaggle: on main it is cloud-only (2026-12-18) and waits when no
    # cloud worker is healthy
    assert '[ "$WANT" = "auto" ] || [ "$WANT" = "cloud_gpu" ]' in plan
    auto = plan.split('if [ "$WANT" = "kaggle" ]', 1)[1].split("          fi\n", 1)[1]
    assert 'renderer=wait' in auto and "kaggle" not in auto.split("elif")[0]


def test_a_kaggle_run_never_builds_the_cpu_engine_or_its_models():
    text = WF.read_text()
    # the engine build, the CPU models and the CPU fingerprint are CPU-only; setup-python is not,
    # because the make job needs python and pip to push the kernel
    assert text.count("env.ANCHOR_RENDERER == 'cpu'") == 7, "a kaggle run would build the CPU engine and fetch its models"
    assert "if: env.ANCHOR_RENDERER != 'mac'\n        with:\n          python-version" in text
    step = make_step()
    assert 'if [ "$ANCHOR_RENDERER" = "cpu" ]; then' in step, "ACESTEP_* point at the CPU build only there"


def test_the_make_job_renders_on_kaggle_and_fails_the_step_when_it_breaks():
    step = make_step()
    kaggle = step.split('if [ "$ANCHOR_RENDERER" = "kaggle" ]; then', 1)[1].split('elif [ "$ANCHOR_RENDERER" = "mac" ]', 1)[0]
    assert "tools/kaggle-render.py --mode render" in kaggle and "|| RC=$?" in kaggle
    assert "--date \"$DATE\"" in kaggle and "build/$DATE" in kaggle
    # the exit code goes on to the existing held/skip handling, so a broken kernel is not a held song
    assert '[ "$RC" = 3 ]' in step and '[ "$RC" = 0 ] || exit "$RC"' in step
    env = step.split("        env:\n", 1)[1].split("        run:", 1)[0]
    for name in ("KAGGLE_USERNAME", "KAGGLE_KEY", "KAGGLE_DATASET", "NOQ"):
        assert name in env, name


def test_the_mac_alert_stays_out_of_a_kaggle_run_and_fires_as_soon_as_a_drop_waits():
    text = WF.read_text()
    step = text.split("      - name: Tell Anchit when the Mac is away", 1)[1].split("  # A Mac run whose Mac never picks up", 1)[0]
    assert "steps.where.outputs.renderer != 'kaggle'" in step
    assert '[ "${WAITING:-no}" = yes ]' in step and "steps.where.outputs.renderer == 'wait'" in step


def test_the_profile_has_a_kaggle_renderer_with_the_macs_model_family():
    profile = load_tool()  # noqa: F841 - the module path is the repo's own
    import tomllib

    music = tomllib.loads((ROOT / "artist" / "anchor.toml").read_text())["music"]
    kaggle, mac = music["renderers"]["kaggle"], music["renderers"]["mac"]
    assert kaggle["dit_model"] == mac["dit_model"] and kaggle["lm_model"] == mac["lm_model"]
    assert 32 <= kaggle["steps"] <= 64 and kaggle["takes"] >= kaggle["best_of"] >= 1
    assert kaggle["takes"] <= mac["takes"], "a kaggle render stays inside the weekly GPU budget"


# ------------------------------------------------------------------ the tool itself

@pytest.fixture
def no_kaggle_env(monkeypatch):
    for name in ("KAGGLE_USERNAME", "KAGGLE_KEY", "KAGGLE_DATASET", "KAGGLE_MODELS_DATASET"):
        monkeypatch.delenv(name, raising=False)


def test_without_credentials_it_stops_and_says_what_is_missing(no_kaggle_env, capsys):
    tool = load_tool()
    with pytest.raises(SystemExit) as stop:
        tool.main(["--mode", "render", "--date", "2026-12-18"])
    assert stop.value.code == 1
    err = capsys.readouterr()
    assert "KAGGLE_USERNAME" in (err.err + err.out) and "KAGGLE_KEY" in (err.err + err.out)


def test_without_the_models_dataset_it_stops_before_pushing(no_kaggle_env, monkeypatch, capsys):
    monkeypatch.setenv("KAGGLE_USERNAME", "anchit")
    monkeypatch.setenv("KAGGLE_KEY", "x")
    tool = load_tool()
    called = []
    monkeypatch.setattr(tool, "kaggle", lambda *a, **k: called.append(a))
    with pytest.raises(SystemExit) as stop:
        tool.main(["--mode", "render", "--date", "2026-12-18"])
    assert stop.value.code == 1
    assert "KAGGLE_DATASET" in capsys.readouterr().out + capsys.readouterr().err
    assert not called, "nothing may be pushed without the models dataset"


def test_the_kernel_asks_for_one_t4_and_the_private_models_dataset(no_kaggle_env, monkeypatch):
    monkeypatch.setenv("KAGGLE_USERNAME", "anchit")
    monkeypatch.setenv("KAGGLE_KEY", "x")
    monkeypatch.setenv("KAGGLE_DATASET", "anchit/anchor-models")
    meta = load_tool().metadata("anchit", "2026-12-18")
    assert meta["enable_gpu"] is True and meta["machine_shape"] == "NvidiaTeslaT4"
    assert meta["dataset_sources"] == ["anchit/anchor-models"] and meta["enable_internet"] is True
    assert meta["is_private"] is True and meta["id"] == "anchit/anchor-render-2026-12-18"
    assert meta["code_file"] == "kernel.py"


def test_the_pushed_kernel_has_no_placeholder_left(no_kaggle_env, monkeypatch):
    monkeypatch.setenv("KAGGLE_USERNAME", "anchit")
    monkeypatch.setenv("KAGGLE_KEY", "x")
    monkeypatch.setenv("KAGGLE_DATASET", "anchit/anchor-models")
    text = load_tool().kernel_text("2026-12-18", "a" * 40, "Anchit-AI-Hustle/anchor-autopilot", "--no-queue")
    assert "@@" not in text
    assert '"2026-12-18"' in text and "a" * 40 in text and "/kaggle/input/anchor-models" in text
    assert '"--no-queue"' in text
    assert "acestep-v15-xl-sft-Q8_0.gguf:5305828704" in text


def test_two_renders_a_day_and_ten_a_week_keep_the_gpu_budget():
    tool = load_tool()
    today = "2026-12-18"
    assert tool.budget_refusal([], today) == ""
    assert tool.budget_refusal([today], today) == ""
    assert "2 renders already today" in tool.budget_refusal([today, today], today)
    week = ["2026-12-12", "2026-12-13", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17",
            "2026-12-17", "2026-12-16", "2026-12-15", "2026-12-14"]
    assert "10 renders in the last 7 days" in tool.budget_refusal(week, today)
    assert tool.budget_refusal(["2026-12-01"] * 12, today) == "", "old renders fall out of the week"


def test_a_half_pulled_drop_is_never_reported_as_rendered(tmp_path):
    tool = load_tool()
    out = tmp_path / "build" / "2026-12-18"
    out.mkdir(parents=True)
    # "base" is the drop's file stem, not a file: a drop that has it and its real files is whole
    (out / "meta.json").write_text(json.dumps({"files": {"base": "ANCHOR-2026-12-18-x",
                                                         "mp3": "a.mp3", "flac": "a.flac"}}))
    (out / "a.mp3").write_text("x")
    with pytest.raises(SystemExit) as stop:
        tool.verify_drop(out)
    assert stop.value.code == 1
    (out / "a.flac").write_text("x")
    tool.verify_drop(out)


def test_the_cli_status_line_is_read_the_way_the_cli_prints_it():
    tool = load_tool()
    assert tool.parse_status('anchit/anchor-render-2026-12-18 has status "KernelWorkerStatus.COMPLETE"') == "COMPLETE"
    assert tool.parse_status('has status "KernelWorkerStatus.ERROR"') == "ERROR"
    assert tool.parse_status("KernelWorkerStatus.CANCEL_ACKNOWLEDGED") == "CANCEL_ACKNOWLEDGED"
    assert tool.parse_status("anchit/x has status \"KernelWorkerStatus.RUNNING\"") == "RUNNING"
    assert tool.parse_status("Traceback: something else") == "UNKNOWN"


def test_the_kernel_tells_the_make_job_what_happened():
    text = KERNEL.read_text()
    assert "kernel-result.json" in text and '"rc": rc' in text
    # a held song (3) ends the kernel cleanly; a broken render does not
    assert "if rc in (0, 3):" in text
    assert "result(1," in text, "an exception must leave a result the make job can read"
    assert "ANCHOR_MAKE_DEADLINE" in text and "GGML_CUDA=ON" in text
    assert "/kaggle/input" in text or "DATASET" in text


# ------------------------------------------------------------------ the plan step, executed

def run_where(tmp_path, *, renderer, seen_age_s, event="workflow_dispatch"):
    """Run the workflow's own "Pick where the songs render" shell, with the heartbeat stamped
    seen_age_s ago, and return the outputs it writes."""
    import textwrap
    import time

    wf = WF.read_text()
    block = wf.split("      - name: Pick where the songs render", 1)[1].split("\n      # 2026-11-28 audit", 1)[0]
    script = textwrap.dedent(block.split("run: |\n", 1)[1])
    out = tmp_path / "output"
    env = {**os.environ, "GITHUB_OUTPUT": str(out), "PATH": "/usr/bin:/bin:/usr/local/bin",
           "SEEN": str(int(time.time()) - seen_age_s), "WANT": renderer, "EVENT": event}
    r = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout, r.stderr)
    written = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    return written


def test_a_run_that_asks_for_kaggle_gets_kaggle(tmp_path):
    written = run_where(tmp_path, renderer="kaggle", seen_age_s=40 * 60)   # even with the Mac away
    assert written["renderer"] == "kaggle" and written["runs_on"] == '"ubuntu-24.04"'


def test_auto_never_lands_on_kaggle(tmp_path):
    # main made automatic renders cloud-only (43fdcc9): with no healthy cloud worker an auto run
    # waits, whether the Mac heartbeat is fresh or old, and never picks Kaggle or the CPU
    fresh = run_where(tmp_path, renderer="auto", seen_age_s=60)
    stale = run_where(tmp_path, renderer="auto", seen_age_s=40 * 60)
    assert fresh["renderer"] == "wait" and stale["renderer"] == "wait"
    assert "kaggle" not in fresh["renderer"] and "kaggle" not in stale["renderer"]


def test_asking_for_the_cpu_or_the_mac_fails_closed(tmp_path):
    # 2026-12-18 (26277b8): Mac and CPU release render overrides are disabled and fail closed.
    assert run_where(tmp_path, renderer="cpu", seen_age_s=60)["renderer"] == "wait"
    assert run_where(tmp_path, renderer="mac", seen_age_s=40 * 60)["renderer"] == "wait"
