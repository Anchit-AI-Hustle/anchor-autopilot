import json
from pathlib import Path

import pytest

from anchor import pipeline, quota, whatsapp
from anchor.__main__ import main
from anchor.brief import make_brief
from anchor.config import load_profile
from anchor.publish import BufferError


@pytest.fixture
def release(tmp_path, monkeypatch):
    profile = load_profile()
    brief = make_brief(profile, "2026-12-01", [])
    files = {"full_169": "full.mp4", "short": "short.mp4"}
    meta = {
        "brief": {**brief, "arrangement": "instrumental"},
        "engine": {"engine": "queue"},
        "files": files,
        "video": {"size_bytes": 10},
        "qc": {"passing_takes": 1, "required_passing_takes": 1, "attempts": [{
            "attempt": 1, "ok": True, "chosen": True,
            "song_gate": {"verdict": "PASS"},
            "nearest_audio": {"envelope": 0.0, "sequence": 0.0},
        }]},
    }
    (tmp_path / "meta.json").write_text(json.dumps(meta))
    monkeypatch.setattr(pipeline.catalog, "load", lambda *args: {"drops": []})
    monkeypatch.delenv("BUFFER_API_KEY", raising=False)
    return profile, meta


def test_existing_full_video_releases_missing_short(release, tmp_path, monkeypatch):
    profile, meta = release
    brief = meta["brief"]
    uploads = []

    class Channel:
        def channel_videos(self, channel_id):
            return [{"id": "existing-full", "title": brief["youtube_title"],
                     "privacy": "public", "duration": "PT4M"}]

        def upload(self, video, **kwargs):
            uploads.append((video.name, kwargs))
            return {"id": "new-short", "url": "https://youtu.be/new-short", "status": "public", "publish_at": None}

    monkeypatch.setattr(pipeline, "YouTube", Channel)
    monkeypatch.setattr(pipeline, "youtube_configured", lambda: True)
    result = pipeline.publish(profile, tmp_path, "https://host/full.mp4", require_youtube=True)
    assert result["youtube"]["post_id"] == "existing-full"
    assert result["youtube_short"]["post_id"] == "new-short"
    assert [name for name, _ in uploads] == ["short.mp4"]
    assert "https://youtu.be/existing-full" in uploads[0][1]["description"]
    assert not uploads[0][1]["notify"]


def test_incomplete_release_is_retried_without_reposting_recorded_short(release, tmp_path, monkeypatch):
    profile, meta = release
    brief = meta["brief"]
    posted_short = {"post_id": "queued-short", "status": "buffer", "via": "buffer"}
    row = {"id": brief["id"], "seed": brief["seed"], "status": "error", "short_status": "buffer",
           "youtube_delivery": {"youtube": None, "youtube_short": posted_short}}
    monkeypatch.setattr(pipeline.catalog, "load", lambda *args: {"drops": [row]})
    monkeypatch.setattr(pipeline, "youtube_configured", lambda: False)

    with pytest.raises(BufferError, match="YouTube full video"):
        pipeline.publish(profile, tmp_path, "https://host/full.mp4", require_youtube=True)
    pending = json.loads((tmp_path / "publish.json").read_text())
    assert pending["youtube_short"] == posted_short
    assert not quota.drop_complete(row)

    class Channel:
        def channel_videos(self, channel_id):
            return []

        def upload(self, video, **kwargs):
            assert video.name == "full.mp4"
            return {"id": "new-full", "url": "https://youtu.be/new-full", "status": "public", "publish_at": None}

        def add_to_playlist(self, *_):
            pass

    monkeypatch.setattr(pipeline, "YouTube", Channel)
    monkeypatch.setattr(pipeline, "youtube_configured", lambda: True)
    result = pipeline.publish(profile, tmp_path, "https://host/full.mp4", require_youtube=True)
    assert result["youtube"]["post_id"] == "new-full"
    assert result["youtube_short"] == posted_short
    row.update(status="public", youtube_delivery={role: result[role] for role in ("youtube", "youtube_short")})
    assert not quota.drop_complete(row), "a Buffer-queued Short is not a completed public upload"
    row["youtube_delivery"]["youtube_short"]["status"] = "public"
    row["short_status"] = "public"
    assert quota.drop_complete(row)
    row["short_status"] = "error"
    assert not quota.drop_complete(row)


def test_whatsapp_review_includes_both_formats(tmp_path):
    calls = []
    env = {"WHATSAPP_TOKEN": "test", "WHATSAPP_PHONE_NUMBER_ID": "1", "WHATSAPP_TO": "919999999999"}

    def post(url, payload, headers):
        calls.append(payload)
        return {"messages": [{"id": "submitted"}]}

    result = whatsapp.send_preview(tmp_path, "https://host/short.mp4", full_url="https://host/full.mp4",
                                   audio_url="https://host/song.mp3", env=env, post=post)
    assert result["status"] == "sent"
    assert [call["type"] for call in calls] == ["audio", "text"]
    text = calls[1]["text"]["body"]
    assert "Full video (16:9): https://host/full.mp4" in text
    assert "Short (9:16): https://host/short.mp4" in text
    assert "Full audio: https://host/song.mp3" in text


def test_required_whatsapp_review_exposes_provider_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(whatsapp, "send_preview", lambda *args, **kwargs: {"status": "skipped"})
    assert main(["whatsapp-preview", "--drop", str(tmp_path), "--require-delivery"]) == 1


def test_whatsapp_audio_failure_still_submits_video_review(tmp_path):
    import urllib.error

    calls = []
    env = {"WHATSAPP_TOKEN": "test", "WHATSAPP_PHONE_NUMBER_ID": "1", "WHATSAPP_TO": "919999999999"}

    def post(url, payload, headers):
        calls.append(payload["type"])
        if payload["type"] == "audio":
            raise urllib.error.HTTPError(url, 400, "unsupported media", None, None)
        return {"messages": [{"id": "review"}]}

    result = whatsapp.send_preview(tmp_path, "https://host/short.mp4", full_url="https://host/full.mp4",
                                   audio_url="https://host/song.mp3", env=env, post=post)
    assert calls == ["audio", "text"]
    assert result["status"] == "sent"


def test_whatsapp_bridge_covers_definitive_cloud_rejection(tmp_path):
    import urllib.error

    calls = []
    env = {"WHATSAPP_TOKEN": "test", "WHATSAPP_PHONE_NUMBER_ID": "1", "WHATSAPP_TO": "919999999999",
           "WHATSAPP_WEBHOOK_URL": "https://bridge.example/review"}

    def post(url, payload, headers):
        calls.append(url)
        if "facebook" in url:
            raise urllib.error.HTTPError(url, 403, "forbidden", None, None)
        return {"success": True}

    result = whatsapp.send_preview(tmp_path, "https://host/short.mp4", full_url="https://host/full.mp4",
                                   env=env, post=post)
    assert len(calls) == 2
    assert result["via"] == "webhook"
    assert result["status"] == "sent"



def test_publish_failure_is_recorded_but_not_marked_published_or_queue_stamped():
    wf = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "daily.yml").read_text()
    publish = wf.split("\n  publish:\n", 1)[1].split("\n  report-failure:\n", 1)[0]
    loop = publish.split(": > published.txt", 1)[1].split("python -m anchor check", 1)[0]
    assert ": > recorded.txt" in loop
    failed = loop.split("if python -m anchor publish", 1)[1].split("python -m anchor record", 1)[0]
    assert 'echo "$DATE" >> published.txt' in failed
    assert failed.index("then") < failed.index('echo "$DATE" >> published.txt') < failed.index("else")
    assert 'echo "$DATE" >> recorded.txt' in loop
    assert "PUBLISH_FAILED=1" in failed and failed.index("else") < failed.index("PUBLISH_FAILED=1")
    commit = publish.split("- name: Commit the catalog", 1)[1]
    assert '[ -s recorded.txt ]' in commit
    assert 'Path("recorded.txt")' in commit
    assert 'queue-stamp --drops $(cat published.txt)' in loop or 'queue-stamp --drops $(cat published.txt)' in commit
