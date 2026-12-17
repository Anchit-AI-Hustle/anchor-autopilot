"""Mac-first scheduling: hourly checks retry unfinished drops on the Mac, while CPU rendering
is available only as an explicit manual override."""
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


def test_the_mac_awake_renders_on_the_mac(tmp_path):
    assert pick(tmp_path, age=60, event="schedule", hour=8) == "mac"


def test_a_scheduled_run_waits_for_a_mac_that_just_dozed_off(tmp_path):
    assert pick(tmp_path, age=30 * 60, event="schedule", hour=16) == "wait"


def test_a_mac_asleep_for_over_an_hour_waits_instead_of_cpu_fallback(tmp_path):
    """2026-12-17: automatic CPU fallback is disabled so sleeping Mac runs wait for the GPU."""
    for hour in (8, 13, 16):
        assert pick(tmp_path, age=3 * 3600, event="schedule", hour=hour) == "wait"
    assert pick(tmp_path, age=61 * 60, event="schedule", hour=10) == "wait"


def test_the_last_run_of_the_day_also_waits_for_the_mac(tmp_path):
    assert pick(tmp_path, age=3 * 3600, event="schedule", hour=19) == "wait"


def test_only_an_explicit_cpu_override_runs_on_cpu(tmp_path):
    assert pick(tmp_path, age=3 * 3600, event="workflow_dispatch", hour=9) == "wait"
    assert pick(tmp_path, age=3 * 3600, event="workflow_dispatch", hour=9, want="cpu") == "cpu"
    assert pick(tmp_path, age=3 * 3600, event="schedule", hour=9, want="cpu") == "wait"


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
