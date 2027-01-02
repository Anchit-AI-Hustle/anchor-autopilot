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


def test_backfill_shorts_and_full_use_profile_quota_budget(monkeypatch, tmp_path):
    profile = bd.load_profile()
    uploaded = []
    playlists = []

    class FakeApi:
        def upload(self, path, *, title, **kw):
            uploaded.append((path.name, title))
            vid = f"vid{len(uploaded)}"
            return {"id": vid, "url": f"https://youtu.be/{vid}", "status": "public"}

        def set_thumbnail(self, vid, cover):
            pass

        def add_to_playlist(self, vid, pl):
            playlists.append((vid, pl))

    def fake_download(url, dst):
        dst.write_bytes(b"mp4")
        return dst

    monkeypatch.setattr(bd, "CATALOG_PATH", tmp_path / "catalog.json")
    monkeypatch.setattr(bd, "persist", lambda cat, drop: None)
    monkeypatch.setattr(bd, "media_download", fake_download)
    monkeypatch.setattr(bd, "quota_spend", lambda cat, now: 0)

    short_drop = {
        "id": "2026-12-01", "date": "2026-12-01", "title": "Short Test",
        "lane": "industrial", "bpm": 152, "status": "public",
        "video_url": "https://example.com/short.mp4",
        "youtube_url": "https://youtu.be/full1",
        "short_status": "error", "short_error": "Buffer daily limit",
    }
    full_drop = {
        "id": "2026-12-02", "date": "2026-12-02", "title": "Full Test",
        "lane": "industrial", "bpm": 152, "status": "error",
        "full_video_url": "https://example.com/full.mp4",
        "video_url": "https://example.com/short.mp4",
    }
    cat = {"drops": [short_drop, full_drop]}
    now = bd.utcnow()

    sres = bd.backfill_shorts(profile, cat, maximum=1, buffer=None, channel=None, api=FakeApi(), videos=[], now=now)
    assert sres["created"] == 1 and short_drop["youtube_short_url"] == "https://youtu.be/vid1"

    fres = bd.backfill_full(profile, cat, maximum=1, api=FakeApi(), videos=[], now=now)
    assert fres["uploaded"] == 1 and full_drop["youtube_url"] == "https://youtu.be/vid2"
    assert playlists == [("vid2", "PLSA3gW62zSYE")]


def test_all_workflows_valid_yaml_and_weekly_mix_guards():
    wf_dir = pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows"
    try:
        import yaml
    except ImportError:
        yaml = None
    if yaml is not None:
        for p in sorted(wf_dir.glob("*.yml")):
            doc = yaml.safe_load(p.read_text())
            assert isinstance(doc, dict) and "jobs" in doc, p.name
    wmix = (wf_dir / "weekly-mix.yml").read_text()
    assert "fail-fast: false" in wmix and "set -o pipefail" in wmix and "pick_tracks" in wmix
    daily = (wf_dir / "daily.yml").read_text()
    assert "No valid drop id in date input" in daily


