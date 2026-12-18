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

@pytest.mark.parametrize("hm,awake", [("0759", False), ("0800", True), ("1200", True),
                                      ("2030", True), ("2100", False), ("0300", False)])
def test_the_mac_is_held_awake_through_the_daytime_render_window(tmp_path, hm, awake):
    """main's schedule is hourly, so there is no per-cron window to open: the Mac is held awake
    through the daytime window the renders live in, and left to sleep at night."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ANCHOR_GPU_DIR": str(tmp_path),
           "ANCHOR_NOW_HM": hm, "ANCHOR_KEEP_AWAKE_DRY": "1"}
    out = subprocess.run(["bash", str(KEEPAWAKE)], env=env, capture_output=True, text=True).stdout
    assert ("holding the Mac awake in the 0800-2100 UTC render window" in out) is awake, out


def test_the_keep_awake_can_be_switched_off_and_never_claims_to_wake_a_sleeping_mac(tmp_path):
    (tmp_path / "keepawake.off").write_text("")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ANCHOR_GPU_DIR": str(tmp_path),
           "ANCHOR_NOW_HM": "0900", "ANCHOR_KEEP_AWAKE_DRY": "1"}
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
