"""Production rendering is remote-cloud-only; no Mac/CPU override is permitted."""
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


def pick(tmp_path, *, age, event, hour, want="auto"):
    out = tmp_path / "out.txt"
    out.write_text("")
    import time
    seen = str(int(time.time()) - age)
    # a fake date that answers the hour asked and the real epoch for %s
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "date").write_text(f'#!/bin/bash\nif [ "$2" = "+%H" ]; then echo {hour:02d}; else /bin/date "$@"; fi\n')
    (bindir / "date").chmod(0o755)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "SEEN": seen, "WANT": want,
           "EVENT": event, "GITHUB_OUTPUT": str(out)}
    subprocess.run(["bash", "-e", "-c", where_script()], env=env, check=True, capture_output=True)
    return dict(line.split("=", 1) for line in out.read_text().splitlines())["renderer"]


def test_auto_never_requires_an_awake_mac(tmp_path):
    # Even a fresh Mac heartbeat cannot make an automatic run depend on the laptop.
    assert pick(tmp_path, age=60, event="schedule", hour=8) == "wait"


def test_scheduled_run_waits_when_remote_gpu_is_not_configured(tmp_path):
    assert pick(tmp_path, age=30 * 60, event="schedule", hour=16) == "wait"


def test_mac_offline_never_triggers_cpu_fallback(tmp_path):
    """Automatic releases wait for remote flagship GPU; they never downgrade to CPU."""
    for hour in (8, 13, 16):
        assert pick(tmp_path, age=3 * 3600, event="schedule", hour=hour) == "wait"
    assert pick(tmp_path, age=61 * 60, event="schedule", hour=10) == "wait"


def test_last_run_of_the_day_also_waits_for_remote_gpu(tmp_path):
    assert pick(tmp_path, age=3 * 3600, event="schedule", hour=19) == "wait"


def test_legacy_manual_mac_and_cpu_dispatches_fail_closed(tmp_path):
    # Old in-flight links or cached inputs must not send a render to the Mac or CPU.
    for want in ("mac", "cpu"):
        assert pick(tmp_path, age=60, event="workflow_dispatch", hour=9, want=want) == "wait"
        assert pick(tmp_path, age=60, event="schedule", hour=9, want=want) == "wait"
    assert "options: [auto, cloud_gpu, kaggle]" in WF.read_text()
    assert pick(tmp_path, age=60, event="workflow_dispatch", hour=9, want="kaggle") == "kaggle"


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
