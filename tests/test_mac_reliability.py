"""The Mac stops dropping out of the drop window (Anchit, 2026-12-18: "make the Mac reliable so it
stops dropping"). Ten closed issues since 2026-11-30 are one failure: the heartbeat was 6 to 11
hours old when a scheduled run fired. Three honest fixes, none of them a CPU fallback:
the Mac is held awake across the windows, the alert says why it went away, and a Mac that comes
back late still renders the songs a waiting run left behind."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
KEEPAWAKE = ROOT / "tools" / "mac-keepawake.sh"
AUTOSTART = ROOT / "tools" / "mac-autostart.sh"
SETUP = ROOT / "scripts" / "mac-runner-setup.sh"
WF = ROOT / ".github" / "workflows" / "daily.yml"


# ------------------------------------------------------------------ held awake across the windows

@pytest.mark.parametrize("hm,window", [("0820", "8"), ("0900", "8"), ("1000", "10"), ("1300", "13"),
                                       ("2230", "22"), ("0300", ""), ("2100", ""), ("2055", "")])
def test_the_mac_is_held_awake_around_each_scheduled_drop(tmp_path, hm, window):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ANCHOR_GPU_DIR": str(tmp_path),
           "ANCHOR_NOW_HM": hm, "ANCHOR_KEEP_AWAKE_DRY": "1", "ANCHOR_DAILY_WORKFLOW": str(WF)}
    out = subprocess.run(["bash", str(KEEPAWAKE)], env=env, capture_output=True, text=True).stdout
    if window:
        assert f"awake for the {window}:00 UTC drop" in out
    else:
        assert out.strip() == ""


def test_the_keep_awake_can_be_switched_off_and_never_claims_to_wake_a_sleeping_mac(tmp_path):
    (tmp_path / "keepawake.off").write_text("")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ANCHOR_GPU_DIR": str(tmp_path),
           "ANCHOR_NOW_HM": "0900", "ANCHOR_KEEP_AWAKE_DRY": "1", "ANCHOR_DAILY_WORKFLOW": str(WF)}
    assert subprocess.run(["bash", str(KEEPAWAKE)], env=env, capture_output=True, text=True).stdout.strip() == ""
    text = KEEPAWAKE.read_text()
    assert "caffeinate -s -i -t" in text
    assert "cannot wake a Mac that is already" in text, "it says what it cannot do"


def test_the_heartbeat_holds_the_mac_awake_and_says_why_it_was_away():
    setup = SETUP.read_text()
    hb = setup.split("<<HBEOF\n", 1)[1].split("\nHBEOF", 1)[0]
    assert "keepawake.sh" in hb, "the heartbeat starts the keep-awake"
    assert "pmset -g batt" in hb and "AppleClamshellState" in hb, "power and lid, the two reasons it sleeps"
    assert "ANCHOR_MAC_STATE" in hb and "power=\\$POWER lid=\\$LID" in hb
    assert "alive.txt" in hb


def test_the_alert_says_what_the_mac_reported():
    text = WF.read_text()
    step = text.split("      - name: Tell Anchit when the Mac is away", 1)[1].split("  # A Mac run", 1)[0]
    assert "STATE: ${{ vars.ANCHOR_MAC_STATE }}" in step
    assert "Last state the Mac reported" in step
    assert "The songs stay queued" in step


# ------------------------------------------------------------------ a Mac back late still saves the day

def run_autostart(tmp_path, *, hm, waiting="none", listener=True):
    base = tmp_path / "gpu"
    (base / "runner-venv" / "bin").mkdir(parents=True, exist_ok=True)
    (base / "autostart-repo" / ".git").mkdir(parents=True, exist_ok=True)
    bins = tmp_path / "bin"
    bins.mkdir(exist_ok=True)
    py = base / "runner-venv" / "bin" / "python"
    py.write_text(f"#!/bin/sh\nif [ \"$1\" = \"-m\" ]; then echo '[\"2026-12-17\"]'; "
                  f"else exec {sys.executable} \"$@\"; fi\n")
    (bins / "gh").write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = variable ]; then\n"
        "  case \"$2\" in\n"
        "    get) echo \"$WAITING\" ;;\n"
        "    set) echo \"set $3=$7\" >> \"$CALLS\" ;;\n"
        "  esac\n"
        "elif [ \"$1\" = run ]; then echo '[{\"status\":\"completed\",\"createdAt\":\"2026-12-17T08:00:00Z\"}]'\n"
        "elif [ \"$1\" = workflow ]; then echo \"$@\" >> \"$CALLS\"\n"
        "fi\n")
    (bins / "git").write_text("#!/bin/sh\nexit 0\n")
    (bins / "pgrep").write_text(f"#!/bin/sh\nexit {0 if listener else 1}\n")
    for name in ("gh", "git", "pgrep"):
        (bins / name).chmod(0o755)
    py.chmod(0o755)
    calls = tmp_path / "calls"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ANCHOR_GPU_DIR": str(base),
           "ANCHOR_PATH_PREFIX": str(bins), "ANCHOR_NOW_HM": hm, "ANCHOR_TODAY": "2026-12-17",
           "WAITING": waiting, "CALLS": str(calls)}
    subprocess.run(["bash", str(AUTOSTART)], env=env, check=True, capture_output=True, text=True)
    return calls.read_text() if calls.exists() else ""


def test_a_mac_back_in_the_evening_still_renders_the_songs_a_run_left_behind(tmp_path):
    """2026-12-17: the Mac came back after 21:00 UTC and the day stayed empty."""
    calls = run_autostart(tmp_path, hm="2230", waiting="2026-12-17")
    assert "workflow run daily.yml" in calls and "renderer=mac" in calls
    assert "set ANCHOR_WAITING_DROPS=none" in calls, "the list is cleared so it cannot loop"


def test_without_waiting_songs_the_evening_stays_quiet(tmp_path):
    assert run_autostart(tmp_path, hm="2230") == ""


def test_the_overnight_render_batch_keeps_the_mac(tmp_path):
    assert run_autostart(tmp_path, hm="0700", waiting="2026-12-17") == ""


def test_a_waiting_run_writes_the_songs_down_and_a_taking_run_clears_them():
    text = WF.read_text()
    step = text.split("      - name: Write down the songs a waiting run leaves behind", 1)[1].split("      # 2026-11-28 audit", 1)[0]
    assert 'if [ "$RENDERER" = "wait" ]' in step
    assert 'gh variable set ANCHOR_WAITING_DROPS --body "$(echo "$DROPS"' in step
    assert "gh variable set ANCHOR_WAITING_DROPS --body none" in step
    assert "if: always()" in step and "continue-on-error: true" in step


def run_waiting_step(tmp_path, *, renderer, drops, count):
    """Run the workflow's own "Write down the songs a waiting run leaves behind" shell with a fake
    gh, and return what it asked gh to set."""
    import os
    import textwrap

    wf = WF.read_text()
    block = wf.split("      - name: Write down the songs a waiting run leaves behind", 1)[1].split("\n      # 2026-11-28 audit", 1)[0]
    script = textwrap.dedent(block.split("run: |\n", 1)[1])
    bins = tmp_path / "bin"
    bins.mkdir(exist_ok=True)
    calls = tmp_path / "calls"
    (bins / "gh").write_text("#!/bin/sh\necho \"$@\" >> \"$CALLS\"\n")
    (bins / "gh").chmod(0o755)
    env = {**os.environ, "PATH": f"{bins}:/usr/bin:/bin", "CALLS": str(calls),
           "RENDERER": renderer, "DROPS": drops, "WANTED": count, "GH_TOKEN": "x"}
    r = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
    assert r.returncode == 0, (r.stdout, r.stderr)
    return calls.read_text() if calls.exists() else ""


def test_a_waiting_run_writes_its_songs_and_a_taking_run_clears_them(tmp_path):
    waiting = run_waiting_step(tmp_path, renderer="wait", drops='["2026-12-18", "2026-12-18-2"]', count="2")
    assert "variable set ANCHOR_WAITING_DROPS --body 2026-12-18,2026-12-18-2" in waiting
    taking = run_waiting_step(tmp_path, renderer="mac", drops='["2026-12-18"]', count="1")
    assert "variable set ANCHOR_WAITING_DROPS --body none" in taking


def test_a_run_with_nothing_to_make_touches_nothing(tmp_path):
    assert run_waiting_step(tmp_path, renderer="wait", drops="[]", count="0") == ""
