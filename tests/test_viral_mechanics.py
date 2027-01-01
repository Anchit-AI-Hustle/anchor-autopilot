"""Tests for automated viral/discovery release mechanics: 24s zero-fade Shorts, AEO block, chapters, and auto-comment."""
from anchor import seo
from anchor.brief import make_brief
from anchor.config import load_profile
from anchor.youtube import YouTube


def test_short_length_is_in_high_completion_window():
    p = load_profile()
    assert 15 <= int(p.music["short_s"]) <= 25


def test_description_includes_structured_aeo_block_and_mix_link():
    p = load_profile()
    b = make_brief(p, "2027-01-05", [])
    d = seo.description(p, b, "youtube")
    assert "Sound:" in d and "Best for:" in d and "Project: ANCHOR" in d
    assert "Full mix: https://youtu.be/r2g_KV7cP0c" in d
    assert len(d) < 700


def test_chapters_block_emitted_only_for_four_minute_tracks():
    short_brief = {"duration_s": 190, "arc": {"drops": [48.0, 130.0], "breakdowns": [95.0]}}
    assert seo.chapters_block(short_brief) == ""
    long_brief = {"duration_s": 260, "arc": {"drops": [55.0, 175.0], "breakdowns": [120.0]}}
    ch = seo.chapters_block(long_brief)
    assert ch.startswith("0:00 Intro") and "0:55 Main Drop" in ch and "2:00 Breakdown" in ch and "2:55 Final Release" in ch


def test_engagement_comment_and_youtube_post_comment(monkeypatch):
    comment = seo.engagement_comment({"title": "Party Hats On Everyone | ANCHOR"})
    assert "Party Hats On Everyone" in comment and "?" in comment

    posted = {}
    yt = YouTube("cid", "csec", "rtok")
    monkeypatch.setattr(yt, "_json", lambda method, path, params, body=None: posted.update(method=method, path=path, body=body) or {"id": "c123"})
    assert yt.post_comment("vid99", comment) == "c123"
    assert posted["method"] == "POST" and posted["path"] == "commentThreads"
    assert posted["body"]["snippet"]["videoId"] == "vid99"
