import json

from anchor import pipeline
from anchor.util import read_json

import pytest

pytestmark = pytest.mark.slow


def test_full_drop_cycle_site_only(fast_profile, site_dir, tmp_path, monkeypatch):
    monkeypatch.delenv("CF_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("BUFFER_API_KEY", raising=False)
    cat_path, status_path = site_dir / "data" / "catalog.json", site_dir / "data" / "status.json"

    day1 = tmp_path / "d1"
    meta = pipeline.make(fast_profile, "2026-09-11", day1, engine_name="fixture", art_mode="procedural",
                         catalog_path=cat_path)
    files = meta["files"]
    for key in ("mp3", "flac", "short", "cover"):
        assert (day1 / files[key]).exists(), key
    assert files["short"].startswith("ANCHOR-2026-09-11-") and files["short"].endswith("-short.mp4")
    assert meta["video"]["width"] == 1080 and meta["video"]["height"] == 1920
    assert abs(meta["loudness"]["after"]["input_i"] - fast_profile.music["loudness_lufs"]) <= 1.0

    pub = pipeline.publish(fast_profile, day1, "https://example.com/v.mp4", site_only=True)
    assert pub["status"] == "released"
    assert pub["payload"]["youtube"]["metadata"]["youtube"]["isAiGenerated"] is True
    assert pub["payload"]["instagram"]["metadata"]["instagram"]["type"] == "reel"

    drop = pipeline.record(fast_profile, day1, repo="Anchit-AI-Hustle/anchor-autopilot",
                           short_url="https://example.com/v.mp4", catalog_path=cat_path,
                           status_path=status_path, site_dir=site_dir)
    assert drop["status"] == "released"
    assert drop["qc"]["attempt_count"] == len(meta["qc"]["attempts"])
    assert drop["energy_type"] == meta["brief"]["energy_type"]
    assert drop["audio_url"].endswith(f"/releases/download/drop-2026-09-11/{files['mp3']}")
    assert (site_dir / drop["cover"]).exists() and (site_dir / "og.jpg").exists()
    status = read_json(status_path)
    assert status["last_run"]["result"] == "ok" and status["next_post_at"] == "2026-09-11T19:30:00Z"
    assert status["streak"] == 1

    day2 = tmp_path / "d2"
    meta2 = pipeline.make(fast_profile, "2026-09-12", day2, engine_name="fixture", art_mode="procedural",
                          catalog_path=cat_path)
    assert meta2["brief"]["lane"] != meta["brief"]["lane"]
    assert meta2["brief"]["title"] != meta["brief"]["title"]
    pipeline.publish(fast_profile, day2, "https://example.com/v2.mp4", site_only=True)
    pipeline.record(fast_profile, day2, repo="Anchit-AI-Hustle/anchor-autopilot", catalog_path=cat_path,
                    status_path=status_path, site_dir=site_dir)
    cat = json.loads(cat_path.read_text())
    assert [d["id"] for d in cat["drops"]] == ["2026-09-12", "2026-09-11"], "newest first"
    assert cat["legacy"], "legacy releases survive catalog updates"
    assert read_json(status_path)["streak"] == 2
    assert pipeline.sync(fast_profile, catalog_path=cat_path) == 0  # no Buffer key -> skipped
    # the ledger lands beside the catalog, one entry per drop, every field with its reason
    book = read_json(cat_path.parent / "ledger.json")
    assert [e["id"] for e in book["entries"]] == ["2026-09-12", "2026-09-11"]
    assert all(f["rule"] for e in book["entries"] for f in e["fields"])
    assert {u["target"] for u in book["entries"][0]["uploads"]} >= {"youtube_full", "instagram_reel", "github_release", "site"}
    assert [v["ok"] for v in book["entries"][0]["variants"] if v["kind"] == "cover"], "cover draws are logged"


def test_measured_tempo_overrides_requested_bpm(fast_profile, site_dir, tmp_path, monkeypatch):
    import anchor.pipeline as pl
    from anchor.music import FixtureEngine, synth_techno, write_wav

    class OffTempo(FixtureEngine):
        def generate(self, brief, out_dir):
            out_dir.mkdir(parents=True, exist_ok=True)
            wav = out_dir / "off.wav"
            write_wav(wav, synth_techno(float(brief["duration_s"]), 150, 9))  # model "chose" 150
            return wav, {"engine": "fixture", "total_s": 0.0}
    monkeypatch.setattr(pl, "get_engine", lambda *a, **k: OffTempo())
    # Synthetic tempo fixture: isolate from the production reference catalogue.
    # Reference duplicate rejection is independently tested in test_reference_learning.py.
    monkeypatch.setattr(pl, "check_audio", lambda *a, **k: (0.0, None, {"envelope": 0.0, "sequence": 0.0}))
    brief = pl.make_brief(fast_profile, "2026-09-23", [])
    assert abs(brief["bpm"] - 150) > 1, "pick a date whose brief asks for a tempo other than 150"
    meta = pl.make(fast_profile, "2026-09-23", tmp_path / "d", art_mode="procedural",
                   catalog_path=site_dir / "data" / "catalog.json")
    assert meta["brief"]["bpm"] == 150 and meta["brief"]["bpm_requested"] == brief["bpm"]
    assert "BPM" not in meta["brief"]["description"]
    # the tempo tag names the brief's own genre, which the date picks
    tempo_tags = [t for t in meta["brief"]["tags"] if " bpm" in t]
    assert tempo_tags and all(t.startswith("150 bpm") for t in tempo_tags), tempo_tags


def test_dry_run_publish_never_calls_buffer(fast_profile, tmp_path, monkeypatch, site_dir):
    import anchor.publish as pub_mod

    def forbidden(*a, **k):
        raise AssertionError("network call during dry run")
    monkeypatch.setattr(pub_mod.urllib.request, "urlopen", forbidden)
    d = tmp_path / "d"
    pipeline.make(fast_profile, "2026-09-20", d, engine_name="fixture", art_mode="procedural",
                  catalog_path=site_dir / "data" / "catalog.json")
    res = pipeline.publish(fast_profile, d, "https://example.com/v.mp4", dry_run=True)
    assert res["status"] == "dry-run"


def test_failure_status(tmp_path):
    path = tmp_path / "status.json"
    pipeline.fail("make", "ace-synth crashed", "https://github.com/x/y/actions/runs/1", status_path=path)
    st = read_json(path)
    assert st["last_run"]["result"] == "failed" and st["last_run"]["stage"] == "make"


def test_buffer_failure_still_releases_on_site(fast_profile, site_dir, tmp_path, monkeypatch):
    import pytest
    import anchor.pipeline as pl
    from anchor.publish import BufferError

    monkeypatch.setenv("BUFFER_API_KEY", "k")

    def not_servable(*a, **k):
        raise BufferError("media URL never became servable")
    monkeypatch.setattr(pl, "verify_media_url", not_servable)
    # the test engine is never an approved one, so its songs are recorded as held; this test is about
    # an approved song whose upload fails
    monkeypatch.setattr(pl, "release_blockers", lambda meta: [])
    cat_path, status_path = site_dir / "data" / "catalog.json", site_dir / "data" / "status.json"
    monkeypatch.setattr(pl, "CATALOG_PATH", cat_path)       # not the real catalogue, whose songs share the songbook's words
    fast_profile.music["duration_s"] = 180  # release QC correctly rejects a 36-second fixture as a full track
    d = tmp_path / "d"
    pipeline.make(fast_profile, "2026-09-21", d, engine_name="fixture", art_mode="procedural", catalog_path=cat_path)
    with pytest.raises(BufferError):
        pipeline.publish(fast_profile, d, "https://example.com/v.mp4", short_url="https://example.com/s.mp4")
    assert read_json(d / "publish.json")["status"] == "error"
    drop = pipeline.record(fast_profile, d, repo="o/r", catalog_path=cat_path, status_path=status_path,
                           site_dir=site_dir)
    assert drop["status"] == "error" and "servable" in drop["error"]


def test_engine_paths_are_absolute(monkeypatch, tmp_path):
    """The engine runs with cwd set to the drop folder, so its paths must be absolute."""
    from anchor import music

    monkeypatch.chdir(tmp_path)
    (tmp_path / "vendor/acestep.cpp/build").mkdir(parents=True)
    monkeypatch.setenv("ACESTEP_BIN", "vendor/acestep.cpp/build")
    monkeypatch.setenv("ACESTEP_MODELS", "vendor/models")
    engine = music.get_engine({"engine": "acestep_cpp", "dit_model": "dit", "lm_model": "lm"})
    assert engine.bin_dir.is_absolute() and engine.models_dir.is_absolute()
    assert engine.bin_dir == (tmp_path / "vendor/acestep.cpp/build").resolve()


def test_queue_track_is_released_without_generating(fast_profile, tmp_path, site_dir):
    """A file in queue/ is mastered, cut and released as-is - the generator never runs."""
    import numpy as np
    from anchor import pipeline
    from anchor.music import SR, synth_techno, write_wav

    queue = tmp_path / "queue"
    queue.mkdir()
    track = queue / "02_project-mayhem.wav"
    write_wav(track, synth_techno(180, 150, 7), SR)
    lane = next(l for l in fast_profile.lanes if l.bpm[0] <= 150 <= l.bpm[1])
    (queue / "queue.json").write_text(json.dumps({track.name: {"instrumental": True, "lane": lane.id}}))
    out = tmp_path / "drop"

    def boom(*a, **k):                       # the generator must not be touched
        raise AssertionError("generated a track while the queue had one")

    import anchor.music as music
    real = music.get_engine
    music.get_engine = boom
    try:
        meta = pipeline.make(fast_profile, "2026-09-20", out, art_mode="procedural",
                             catalog_path=site_dir / "data" / "catalog.json", queue_dir=queue)
    finally:
        music.get_engine = real

    assert meta["brief"]["title"] == "Project Mayhem"
    assert meta["brief"]["source"] == "queue" and meta["engine"]["engine"] == "queue"
    assert abs(meta["brief"]["duration_s"] - 180) < 1.5
    assert (out / meta["files"]["short"]).exists() and (out / meta["files"]["mp3"]).exists()
    assert not track.exists() and (queue / "done" / track.name).exists()   # never posted twice


def test_a_queued_take_keeps_its_own_genre_theme_and_lyrics(fast_profile, tmp_path, site_dir, monkeypatch):
    """Anchit, 2026-11-01: a Mac take he liked goes out with the genre and words it was made with."""
    import json
    from anchor import pipeline
    from anchor.music import SR, synth_techno, write_wav

    queue = tmp_path / "queue"
    queue.mkdir()
    lane = next(l for l in fast_profile.lanes if l.id == "hardtechrap")
    bpm = sum(lane.bpm) // 2
    write_wav(queue / "01-rain-on-the-main-stage.wav", synth_techno(180, bpm, 3), SR)
    monkeypatch.setattr("anchor.lyriccheck.enabled", lambda: True)
    monkeypatch.setattr("anchor.lyriccheck.check", lambda *a, **k: {"checked": True, "coverage": 1.0, "heard": "let the rain come down", "notes": [], "misheard": [], "variant": []})
    (queue / "queue.json").write_text(json.dumps({"01-rain-on-the-main-stage.wav": {
        "title": "Rain On The Main Stage", "lane": lane.id, "theme": "festival-mud",
        "lyrics": "[Intro]\nlet the rain come down"}}))
    meta = pipeline.make(fast_profile, "2026-09-20", tmp_path / "drop", art_mode="procedural",
                         catalog_path=site_dir / "data" / "catalog.json", queue_dir=queue)
    b = meta["brief"]
    assert b["title"] == "Rain On The Main Stage" and b["lane"] == "hardtechrap" and b["lane_name"] == lane.name
    assert b["theme"] == "festival-mud" and b["lyrics"].startswith("[Intro]\nlet the rain")


def test_a_queued_song_whose_title_already_exists_goes_out_under_an_original_title(fast_profile, tmp_path, site_dir, monkeypatch):
    """Anchit, 2026-10-24: no title may be a song that already exists. A Suno song called
    "Project Mayhem" (taken, says the catalogue check) is released under the day's verified
    original title, and the file still leaves the queue so it is never posted twice."""
    from anchor import originality, pipeline
    from anchor.music import SR, synth_techno, write_wav

    monkeypatch.setenv("ANCHOR_TITLE_CHECK", "1")
    asked = []
    monkeypatch.setattr(originality, "taken", lambda t: asked.append(t) or t == "Project Mayhem")
    queue = tmp_path / "queue"
    queue.mkdir()
    track = queue / "02_project-mayhem.wav"
    write_wav(track, synth_techno(180, 150, 7), SR)
    lane = next(l for l in fast_profile.lanes if l.bpm[0] <= 150 <= l.bpm[1])
    (queue / "queue.json").write_text(json.dumps({track.name: {"instrumental": True, "lane": lane.id}}))
    out = tmp_path / "drop"
    meta = pipeline.make(fast_profile, "2026-09-20", out, art_mode="procedural",
                         catalog_path=site_dir / "data" / "catalog.json", queue_dir=queue)
    b = meta["brief"]
    assert b["suno_title"] == "Project Mayhem" and b["title"] != "Project Mayhem"
    assert b["title"] in asked and "Project Mayhem" in asked and b["title_check"]["verified"] is True
    assert b["title"] in b["youtube_title"] and "Project Mayhem" not in b["youtube_title"]
    assert not track.exists() and (queue / "done" / track.name).exists()


def test_a_queued_song_keeps_anchits_name_and_its_own_words(fast_profile, tmp_path, site_dir, monkeypatch):
    """2026-11-07: his own songs go out under the names he gave them (keep_title), with their own
    words on screen, and never spend the day's songbook song."""
    import json
    from anchor import originality, pipeline
    from anchor.music import SR, synth_techno, write_wav

    monkeypatch.setenv("ANCHOR_TITLE_CHECK", "1")
    monkeypatch.setattr(originality, "taken", lambda t: t == "Dancing With Demons")
    queue = tmp_path / "queue"
    queue.mkdir()
    lane = next(l for l in fast_profile.lanes if l.bpm[0] <= 150 <= l.bpm[1])
    write_wav(queue / "dancing-with-demons.wav", synth_techno(180, 150, 5), SR)
    monkeypatch.setattr("anchor.lyriccheck.enabled", lambda: True)
    monkeypatch.setattr("anchor.lyriccheck.check", lambda *a, **k: {"checked": True, "coverage": 1.0, "heard": "I'm dancing with demons, I'm done with the chase", "notes": [], "misheard": [], "variant": []})
    (queue / "queue.json").write_text(json.dumps({"dancing-with-demons.wav": {
        "title": "Dancing With Demons", "keep_title": True, "lane": lane.id,
        "lyrics": "[Hook]\nI'm dancing with demons, I'm done with the chase"}}))
    meta = pipeline.make(fast_profile, "2026-09-20", tmp_path / "drop", art_mode="procedural",
                         catalog_path=site_dir / "data" / "catalog.json", queue_dir=queue)
    b = meta["brief"]
    assert b["title"] == "Dancing With Demons" and "suno_title" not in b
    assert b["lyrics_sung"].startswith("[Hook]\nI'm dancing with demons") and b["theme"] == "queue"
