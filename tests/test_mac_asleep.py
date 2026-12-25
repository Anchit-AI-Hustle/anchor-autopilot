"""A sleeping Mac never triggers a lower-quality CPU replacement: the heartbeat stops a
stalled render and the hourly schedule retries the unfinished drops when the Mac is back."""
import os
import subprocess
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows" / "daily.yml"


def watchdog_script() -> str:
    text = WF.read_text()
    job = text.split("  mac-alive:\n", 1)[1]
    block = job.split("        run: |\n", 1)[1]
    lines = []
    for line in block.splitlines():
        if line.strip() and not line.startswith("          "):
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines))


def run_watchdog(tmp_path, *, alive_age_s, left="1", lost="", expect_rc=0, want="mac"):
    """The watchdog against a fake gh: songs still rendering, the Mac's stamp alive_age_s old."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    stamp = (datetime.now(timezone.utc) - timedelta(seconds=alive_age_s)).strftime("%Y-%m-%dT%H:%M:%SZ")
    log = tmp_path / "gh.log"
    (bindir / "gh").write_text(f"""#!/bin/bash
echo "$@" >> {log}
case "$*" in
  *capture*) echo "{lost}" ;;
  *"/jobs"*) echo {left} ;;
  *"releases/tags/mac-alive"*) echo {stamp} ;;
  "run cancel"*) exit 0 ;;
esac
""")
    (bindir / "gh").chmod(0o755)
    (bindir / "sleep").write_text("#!/bin/bash\nexit 0\n")
    (bindir / "sleep").chmod(0o755)
    script = watchdog_script().replace("seq 1 240", "seq 1 5")
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "GH_REPO": "o/r", "RUN_ID": "42", "GH_TOKEN": "x",
           "GITHUB_REF_NAME": "main", "WANT": want, "DATE": "", "FORCE": "false", "DRY": "true", "IGNQ": "true"}
    r = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
    assert r.returncode == expect_rc, (r.returncode, r.stderr, r.stdout)
    return log.read_text() if log.exists() else "", r.stdout


def test_a_mac_asleep_mid_song_stops_the_run(tmp_path):
    calls, out = run_watchdog(tmp_path, alive_age_s=40 * 60, expect_rc=1)
    assert "run cancel 42" in calls and "fell asleep" in out
    # Explicit Mac run: automatic CPU fallback is disabled
    assert "CPU fallback is disabled" in out
    assert "workflow run daily.yml" not in calls and "renderer=cpu" not in calls


def test_auto_mac_asleep_hands_off_to_cpu(tmp_path):
    calls, out = run_watchdog(tmp_path, alive_age_s=40 * 60, expect_rc=1, want="auto")
    assert "run cancel 42" in calls and "handing off to GitHub's optimised CPU" in out
    assert "workflow run daily.yml --ref main -f renderer=cpu" in calls


def test_an_awake_mac_is_left_to_finish(tmp_path):
    calls, _ = run_watchdog(tmp_path, alive_age_s=60)
    assert "run cancel" not in calls


def test_a_finished_run_ends_the_watch(tmp_path):
    calls, out = run_watchdog(tmp_path, alive_age_s=40 * 60, left="0")
    assert "run cancel" not in calls and "Every song is rendered" in out


def test_a_song_lost_when_the_mac_went_away_never_triggers_cpu_fallback(tmp_path):
    """2026-12-17: if the Mac drops mid-song, log the lost dates as an error without
    dispatching a lower-quality GitHub CPU replacement."""
    calls, out = run_watchdog(tmp_path, alive_age_s=40 * 60, left="0", lost="2026-11-30")
    assert "went away mid-song" in out and "2026-11-30" in out and "No CPU replacement" in out
    assert "Every song is rendered" not in out and "run cancel" not in calls
    assert "workflow run daily.yml" not in calls and "renderer=cpu" not in calls


def test_a_song_that_failed_its_checks_on_an_awake_mac_is_not_rendered_twice(tmp_path):
    calls, out = run_watchdog(tmp_path, alive_age_s=60, left="0", lost="2026-11-30")
    assert "workflow run" not in calls and "Every song is rendered" in out


def test_a_site_deploy_that_fails_never_holds_back_the_upload():
    """2026-11-29: GitHub's Pages deploy failed, so a made song (Hinges Give Way) was not posted for 11 hours."""
    text = WF.read_text()
    step = text.split("      - id: deploy\n", 1)[1].split("\n\n", 1)[0]
    assert "continue-on-error: true" in step and "deploy-pages" in step


def test_the_watchdog_runs_only_beside_mac_renders():
    text = WF.read_text()
    job = text.split("  mac-alive:\n", 1)[1].split("\n  make:\n", 1)[0]
    assert "needs.plan.outputs.renderer == 'mac'" in job and "runs-on: ubuntu-24.04" in job
    assert "timeout-minutes: 485" in job


def test_the_heartbeat_stamps_where_a_run_can_read_it():
    setup = (ROOT / "scripts" / "mac-runner-setup.sh").read_text()
    hb = setup.split("<<HBEOF\n", 1)[1].split("\nHBEOF", 1)[0]
    assert "gh release upload mac-alive" in hb and "alive.txt" in hb and "--clobber" in hb
    assert "gh release create mac-alive" in hb and "--prerelease" in hb
