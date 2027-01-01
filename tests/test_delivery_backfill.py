"""Regression test for scripts/backfill_deliveries.py channel-id lookup and workflow expressions."""
import pathlib
import sys

from scripts import backfill_deliveries as bd


def test_backfill_main_uses_artist_youtube_channel_id(monkeypatch, tmp_path):
    seen = {}

    class FakeBuffer:
        def __init__(self, key):
            seen["buffer_key"] = key

        def youtube_channel(self, yt_channel_id, buf_channel_id=""):
            seen["buffer_yt_id"] = yt_channel_id
            return {"id": "buf_ch_1"}

    class FakeYouTube:
        def channel_videos(self, yt_channel_id):
            seen["yt_api_id"] = yt_channel_id
            return []

    monkeypatch.setenv("BUFFER_API_KEY", "buf_test_key")
    monkeypatch.setattr(bd, "Buffer", FakeBuffer)
    monkeypatch.setattr(bd, "YouTube", FakeYouTube)
    monkeypatch.setattr(bd, "youtube_configured", lambda: True)
    monkeypatch.setattr(bd, "CATALOG_PATH", tmp_path / "catalog.json")
    monkeypatch.setattr(bd.catalog, "load", lambda path, profile: {"drops": []})
    monkeypatch.setattr(bd.catalog, "save", lambda cat, path: None)
    monkeypatch.setattr(bd.catalog, "update_status", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", ["backfill_deliveries.py", "--max-shorts", "0", "--max-full", "0"])

    assert bd.main() == 0
    profile = bd.load_profile()
    expected = profile.artist["youtube_channel_id"]
    assert seen["buffer_yt_id"] == expected
    assert seen["yt_api_id"] == expected


def test_no_workflow_has_escaped_github_expressions():
    wf_dir = pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows"
    bad = [p.name for p in sorted(wf_dir.glob("*.yml")) if "\\${{" in p.read_text()]
    assert bad == []
