"""Run reporting uses temporary state; it never renders or publishes a track."""

import json

import pytest

from anchor import pipeline


@pytest.mark.parametrize(("stages", "expected", "stage"), [
    ([("plan", "failure"), ("make", "skipped")], "failed", "plan"),
    ([("plan", "success"), ("make", "cancelled"), ("pages", "skipped")], "cancelled", "make"),
    ([("plan", "success"), ("make", "success"), ("pages", "failure"), ("publish", "cancelled")], "failed", "pages"),
    ([("plan", "success"), ("make", "success"), ("pages", "success"), ("publish", "failure")], "failed", "publish"),
])
def test_reports_actual_outcome(tmp_path, stages, expected, stage):
    path = tmp_path / "status.json"
    path.write_text(json.dumps({"totals": {"drops": 137}, "last_run": {"result": "ok"}}))
    run_url = "https://example.com/runs/1"
    pipeline.report_run_outcome(stages, run_url, path)
    status = json.loads(path.read_text())
    assert status["totals"] == {"drops": 137}
    assert status["last_run"]["result"] == expected
    assert status["last_run"]["stage"] == stage
    assert status["last_run"]["run_url"] == run_url
    assert status["last_run"]["finished_at"]
    assert expected in status["last_run"]["error"]


def test_does_not_overwrite_status_for_successful_or_skipped_stages(tmp_path):
    path = tmp_path / "status.json"
    original = '{"last_run":{"result":"ok"}}'
    path.write_text(original)
    pipeline.report_run_outcome([("plan", "success"), ("make", "skipped")], "https://example.com/runs/1", path)
    assert path.read_text() == original
