"""Releases render on a cloud GPU when one is connected, else on GitHub's CPU; never on the Mac."""
import os
import subprocess
from pathlib import Path

import re
import textwrap

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows" / "daily.yml"


def where_script() -> str:
    text = WF.read_text()
    block = text.split("        id: where\n", 1)[1].split("        run: |\n", 1)[1]
    lines = []
    for line in block.splitlines():
        if line.strip() and not line.startswith("          "):
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines))


def pick(tmp_path, *, age, event, hour, want="auto", handoff="false"):
    out = tmp_path / "out.txt"
    out.write_text("")
    import time
    seen = str(int(time.time()) - age)
    # a fake date that answers the hour asked and the real epoch for %s
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "date").write_text(f'#!/bin/bash\nif [ "$2" = "+%H" ]; then echo {hour:02d}; else /bin/date "$@"; fi\n')
    (bindir / "date").chmod(0o755)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "SEEN": seen, "WANT": want, "HANDOFF": handoff,
           "EVENT": event, "GITHUB_OUTPUT": str(out)}
    subprocess.run(["bash", "-e", "-c", where_script()], env=env, check=True, capture_output=True)
    return dict(line.split("=", 1) for line in out.read_text().splitlines())["renderer"]


def test_auto_uses_fresh_mac_when_no_cloud_gpu_is_ready(tmp_path):
    # With no cloud GPU configured and a fresh Mac heartbeat, auto uses the Mac GPU.
    assert pick(tmp_path, age=60, event="schedule", hour=8) == "mac"


def test_with_no_cloud_gpu_and_offline_mac_the_day_still_gets_a_song(tmp_path):
    """An offline or stale Mac never blocks continuous generation: auto falls through to CPU."""
    for hour in (8, 13, 16, 19):
        assert pick(tmp_path, age=3 * 3600, event="schedule", hour=hour) == "cpu"
    assert pick(tmp_path, age=61 * 60, event="workflow_dispatch", hour=10) == "cpu"


def test_explicit_renderers_are_honoured(tmp_path):
    assert pick(tmp_path, age=60, event="workflow_dispatch", hour=9, want="mac") == "mac"
    assert pick(tmp_path, age=3 * 3600, event="workflow_dispatch", hour=9, want="mac") == "wait"
    assert pick(tmp_path, age=60, event="workflow_dispatch", hour=9, want="cpu") == "cpu"
    assert "options: [auto, huggingface, kaggle, worker, mac, cpu]" in WF.read_text()
    assert pick(tmp_path, age=60, event="workflow_dispatch", hour=9, want="kaggle") == "wait", "no Kaggle keys here"


def test_a_handed_over_song_goes_to_the_cpu_when_the_mac_has_gone(tmp_path):
    gone = dict(age=1201, event="workflow_dispatch", hour=9, want="mac")
    assert pick(tmp_path, **gone, handoff="true") == "cpu"
    assert pick(tmp_path, **gone) == "wait", "started by hand for the Mac alone: it waits"
    assert pick(tmp_path, **{**gone, "age": 60}, handoff="true") == "mac"


def test_a_waiting_run_plans_no_songs():
    text = WF.read_text()
    assert re.search(r"count: \$\{\{ \(steps\.where\.outputs\.renderer == 'wait' && steps\.plan\.outputs\.from_run == ''\) && '0'", text)
    assert '- cron: "17 * * * *"' in text
    assert '- cron: "37 19 * * *"' not in text


def test_mac_preflight_fails_closed_when_the_laptop_is_busy():
    preflight = (ROOT / "tools" / "mac-preflight.sh").read_text()
    workflow = WF.read_text()
    assert 'MAX_WAIT="${ANCHOR_PREFLIGHT_MAX_WAIT:-300}"' in preflight
    assert "exit 75" in preflight
    assert "Mac is on battery power" in preflight
    assert "Mac thermal pressure" in preflight
    assert "ANCHOR_PREFLIGHT_MAX_WAIT=300 ANCHOR_PREFLIGHT_STEP=30 bash tools/mac-preflight.sh" in workflow
    assert "bash tools/mac-preflight.sh || true" not in workflow
