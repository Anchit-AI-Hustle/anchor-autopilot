"""Production rendering is remote-cloud-only; no Mac/CPU override is permitted."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows" / "daily.yml"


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
