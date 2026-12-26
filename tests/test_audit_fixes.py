"""Regression tests for music generation, structuring, themes/lyrics/titles, scheduling, YouTube, and site fixes."""
from __future__ import annotations

import json
import random
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from anchor import (
    brief,
    config,
    copy as copy_mod,
    ledger,
    pipeline,
    publish,
    songbook,
    songbook_club,
    songgate,
    studio,
    suno,
    themes,
)

ROOT = Path(__file__).resolve().parent.parent


def test_rap_cut_keeps_title_and_never_emits_empty_drop():
    for s in songbook.load():
        cut = songbook_club.rap_cut(s)
        assert s.title.lower().rstrip("!") in cut.lower() or any(
            w in cut.lower() for w in songbook_club._title_words(s.title)
        ), f"rap_cut dropped title for {s.id}"
        # [Drop] must always carry a shout line
        assert "[Drop]\n\n[" not in cut, f"empty [Drop] in rap_cut({s.id})"
        if s.id in ("truth-cuts-clean", "revenge-tastes-like-rust"):
            assert s.title.lower() in cut.lower(), s.id


def test_even_bars_avoids_short_trailing_stubs():
    bars = songbook_club.short_lines("Everything you hold turns poison with age")
    assert all(songbook.syllables(b) >= 3 for b in bars), bars


def test_club_cut_keeps_outro_and_respects_word_budget_and_vocals_room():
    for s in songbook.load():
        if not (set(s.groups) & {"hardtech", "psy"}):
            continue
        cut = songbook_club.club_cut(s, s.groups[0])
        most = songbook_club.WHOLE_MAX_WORDS if s.whole else songbook_club.CLUB_MAX_WORDS
        assert 20 <= songbook_club.sung_words(cut) <= most, s.id
        if "[outro]" in s.lyrics.lower():
            outro_part = cut.split("[Outro]")[-1].strip()
            assert outro_part, f"empty [Outro] in club_cut({s.id})"
    sample = songbook.find("ribs-like-wings")
    assert len(songbook_club.club_vocals_line(sample, room=20)) < len(songbook_club.club_vocals_line(sample, room=44))


def test_theme_line_never_ends_on_dangling_words():
    dangling = {"a", "an", "and", "the", "with", "of", "for", "my", "that", "to", "what", "will"}
    for s in songbook.load():
        tl = brief.theme_line(s.about)
        assert 20 <= len(tl) <= 72, (s.id, tl)
        assert s.about.startswith(tl), (s.id, tl)
        last = tl.split()[-1].strip(".,;:!?").lower()
        assert last not in dangling, (s.id, tl)


def test_compose_style_handles_instrumental_rap_and_reflects_shape():
    p = config.load_profile()
    rap_lane = p.lane("raptechno")
    out = brief.compose_style(
        p, rap_lane, random.Random(1),
        bpm=165, duration_s=190, shape="early",
        vocals="Vocals: none, instrumental",
    )
    eng = out["engine_caption"]
    assert "instrumental" in eng.lower()
    assert "natural rhythmic rap flow" not in eng.lower()
    assert "early first drop" in eng.lower()
    assert "breakdown" in eng.lower() and "second drop" in eng.lower()


def test_songgate_score_matches_judge_for_non_hardtech():
    metrics = {k: (lo + hi) / 2 for k, (lo, hi) in songgate.REFERENCE.items()}
    metrics["low_end_share"] = 0.35
    metrics["low_end_crest"] = 2.0
    assert songgate.judge(metrics, hard=False) == []
    assert songgate.score(metrics, hard=False) > songgate.score(metrics, hard=True)


def test_copy_facts_uses_real_theme_and_openers_cover_all_active_lanes():
    p = config.load_profile()
    for lane in p.active_lanes:
        assert lane.id in copy_mod.OPENERS, f"missing opener for active lane {lane.id}"
    b = brief.make_brief(p, "2026-12-01", [], lane_id="hardtech")
    f = copy_mod.facts(p, b)
    assert f["theme"] == (b.get("theme_idea") or b.get("theme_line"))
    assert f["theme"] != b.get("special")
    assert f["special_moment"] == b.get("special")


def test_studio_instrumental_uses_prompt_as_theme_and_passes_preflight_with_bpm_pad():
    p = config.load_profile()
    req = {
        "id": "st-test-1",
        "title": "Iron Horizon",
        "prompt": "driving warehouse acid stomp for sunrise crowds",
        "lane": "hardtech",
        "instrumental": True,
        "bpm": 156,
        "duration_s": 190,
    }
    b = studio.brief_maker(p, req)(0, (), "")
    assert b["theme"] == "studio-st-test-1"
    assert "warehouse acid stomp" in b["theme_idea"]
    assert pipeline.preflight(p, b) == []


def test_fallback_themes_title_filters_questions_domestic_and_long_titles():
    bad_theme = themes.Theme(
        id="t1", name="Test", idea="test idea",
        titles=("Who Asked?", "Fridge Door Disco", "One Two Three Four Five", "Iron Pulse"),
        whispers=("iron",), chants=("Iron Pulse",), rap=("iron pulse",),
    )
    picked = themes.title(bad_theme, random.Random(1), [])
    assert picked == "Iron Pulse"


def test_verify_media_url_fails_fast_on_non_https():
    with pytest.raises(publish.BufferError, match="https"):
        publish.verify_media_url("/media/2026-12-01-short.mp4", attempts=3, wait_s=1)
    with pytest.raises(publish.BufferError, match="https"):
        publish.verify_media_url("", attempts=3, wait_s=1)


def test_suno_accepts_psychedelic_as_on_format():
    assert "psychedelic" in suno.ON_FORMAT


def test_pipeline_make_sets_lyrics_sung_and_protects_songbook_title(fast_profile, site_dir, tmp_path):
    song = songbook.find("ribs-like-wings")
    def _maker(attempt, avoid, variant):
        return brief.make_brief(fast_profile, "2026-12-01", [], attempt, avoid, lane_id="hardtech", song=song)
    meta = pipeline.make(
        fast_profile, "2026-12-01", tmp_path / "drop",
        engine_name="fixture", art_mode="procedural",
        catalog_path=site_dir / "data" / "catalog.json",
        use_queue=False, brief_fn=_maker, audio_only=True,
    )
    assert meta["title"] == song.title
    assert meta["lyrics_sung"] == meta["lyrics"]


def test_publish_mix_honors_when_ready_and_skips_channel_duplicates(tmp_path):
    p = config.load_profile()
    mix_dir = tmp_path / "mix"
    mix_dir.mkdir()
    (mix_dir / "full-169.mp4").write_bytes(b"0" * 1024)
    (mix_dir / "thumb.jpg").write_bytes(b"0" * 1024)
    meta = {
        "id": "mix-week-2026-12-01",
        "date": "2026-12-01",
        "title": "ANCHOR Weekly Mix — 2026-12-01",
        "description": "mix desc",
        "tags": ["techno"],
        "files": {"full_169": "full-169.mp4", "thumbnail": "thumb.jpg"},
    }
    (mix_dir / "meta.json").write_text(json.dumps(meta))

    fake_api = MagicMock()
    fake_api.channel_videos.return_value = [
        {"id": "VID123", "privacy": "public", "title": meta["title"]}
    ]
    with patch.object(pipeline, "youtube_configured", return_value=True), \
         patch.object(pipeline, "YouTube", return_value=fake_api):
        res = pipeline.publish_mix(p, mix_dir, None)
    assert res["youtube"]["status"] == "already on the channel"
    assert res["youtube"]["post_id"] == "VID123"
    fake_api.upload.assert_not_called()


def test_ledger_marks_queue_source_and_shipped_best_held_take():
    p = config.load_profile()
    b = brief.make_brief(p, "2026-12-01", [], lane_id="hardtech", song=songbook.find("ribs-like-wings"))
    b["source"] = "queue"
    meta = {
        "id": b["id"],
        "date": b["date"],
        "brief": b,
        "engine": {"engine": "queue", "model": "suno", "total_s": 1.0},
        "art": {"mode": "procedural", "attempts": [], "similarity": 0.1},
        "loudness": {
            "before": {"input_i": -12.0, "input_tp": -1.5},
            "after": {"input_i": -9.0, "input_tp": -1.0},
            "gain_db": 3.0,
        },
        "files": {
            "mp3": "x.mp3", "flac": "x.flac", "short": "x-short.mp4",
            "full_169": "x-full-169.mp4", "full_916": "x-full-916.mp4",
            "cover": "x-cover.jpg", "thumbnail": "frame-169.jpg",
        },
        "qc": {
            "audio": {"bpm_est": 168.0},
            "warnings": [],
            "attempts": [
                {"attempt": 1, "ok": False, "chosen": True, "score": 0.4, "reason": "best held"},
                {"attempt": 2, "ok": False, "score": 0.1},
            ],
        },
    }
    entry = ledger.build_entry(p, meta, {}, {"id": b["id"], "title": b["title"]})
    assert entry["source"] == "queue"
    assert entry["variants"][0]["chosen"] is True
    assert entry["variants"][1]["chosen"] is False


def test_songbook_inventory_above_low_water():
    songs = songbook.load()
    cat = json.loads((ROOT / "site/data/catalog.json").read_text())
    drops = cat.get("drops", [])
    used_ids = {d.get("theme") for d in drops}
    used_titles = {(d.get("title") or "").lower() for d in drops}
    for g in ("hardtech", "psy", "rap"):
        wanted = {g, "hiphop"} if g == "rap" else {g}
        unused = [s for s in songs if wanted & set(s.groups)
                  and s.id not in used_ids and s.title.lower() not in used_titles]
        assert len(unused) >= songbook.LOW_WATER, (g, len(unused))


def test_workflows_and_site_fixes_in_place():
    daily = (ROOT / ".github/workflows/daily.yml").read_text()
    assert "runs?status=completed" in daily
    assert "${SHORT_URL:+--short-url" in daily

    weekly = (ROOT / ".github/workflows/weekly-mix.yml").read_text()
    assert "10#$(date -u -d \"$DATE\" +%d)" in weekly
    assert "sed -n '1,200p'" not in weekly

    pub_q = (ROOT / ".github/workflows/publish-queue.yml").read_text()
    assert "YT_CLIENT_ID" in pub_q
    assert "--short-url" in pub_q
    assert "--reel-url" in pub_q

    app_js = (ROOT / "site/assets/app.js").read_text()
    assert 'd.status === "public"' in app_js
    assert 'already on the channel' in app_js
    assert "Mac GPU" in app_js

    ops_js = (ROOT / "site/assets/ops.js").read_text()
    assert "already on the channel" in ops_js

    media_js = (ROOT / "site/api/media.js").read_text()
    assert "mix-(?:week|month)" in media_js


def test_quality_guardrails_full_song_whatsapp_and_sft_cpu(tmp_path, monkeypatch):
    from anchor import whatsapp

    # 1. CPU renderer uses real SFT with CFG (not turbo guidance=1.0)
    p = config.load_profile()
    cpu = p.music["renderers"]["cpu"]
    assert cpu["dit_model"] == "acestep-v15-sft-Q8_0"
    assert cpu["steps"] == 32 and cpu["guidance"] == 5.0

    # 2. Failed song-gate takes are NOT auto-published by default, and >2 mended dropouts never ship
    monkeypatch.delenv("ANCHOR_SHIP_BEST_HELD", raising=False)
    assert pipeline.ship_best_held() is False
    assert pipeline.MAX_MENDED_GAPS == 2
    assert any("too many dropouts mended" in x for x in pipeline.NEVER_SHIP)

    # 3. WhatsApp Cloud API & webhook deliver full song audio/video (not just the Short)
    drop = tmp_path / "drop"
    drop.mkdir()
    (drop / "meta.json").write_text(json.dumps({
        "brief": {"id": "2026-12-02", "title": "Strike The Anvil", "lane_name": "Hard Techno", "bpm": 170},
    }))
    sent = []
    res = whatsapp.send_preview(
        drop,
        video_url="https://example.com/short.mp4",
        full_url="https://example.com/full-169.mp4",
        audio_url="https://example.com/full.mp3",
        env={"WHATSAPP_TOKEN": "tok", "WHATSAPP_PHONE_NUMBER_ID": "123", "WHATSAPP_TO": "+919800000000"},
        post=lambda url, payload, headers: sent.append(payload) or {"messages": [{"id": "test-message"}]},
    )
    assert res["status"] == "sent" and res["via"] == "cloud_api"
    assert sent[0]["type"] == "audio" and sent[0]["audio"]["link"] == "https://example.com/full.mp3"
    assert "full-169.mp4" in sent[1]["text"]["body"]

    # 4. daily.yml passes full 16:9 video and full MP3 audio to WhatsApp preview
    daily = (ROOT / ".github/workflows/daily.yml").read_text()
    assert "--audio-path" in daily and "--audio-url" in daily and "full_169" in daily


def test_audio_dsp_refs_cot_biquad_and_best_window():
    import numpy as np
    from anchor import audio, craft, music

    p = config.load_profile()
    # 1. Clean genre-true ref_groups: no 90 BPM sung rap ballad in hardtech, no mismatched refs in psy
    rg = p.music["ref_groups"]
    assert "kindness-needs-truth" not in rg["hardtech"]
    assert rg["hardtech"] == ["project-mayhem"]
    assert rg["psy"] == []

    # 2. Gentle mixbalance limits synced in anchor.toml (no 6 dB drum destruction)
    assert float(p.music["melody_target"]) == 0.80
    assert float(p.music["max_drum_cut_db"]) <= 2.5
    assert float(p.music["low_fix_drum_cut_db"]) <= 1.0

    # 3. AceStepCpp locks curated engine_caption & BPM/keyscale (no CoT overwrite)
    eng = music.AceStepCpp(bin_dir="x", models_dir="x", dit_model="m", lm_model="lm")
    b = brief.make_brief(p, "2026-12-02", [], lane_id="hardtech")
    req = eng.request(b)
    assert req["use_cot_caption"] is False
    assert req["use_cot_metas"] is False

    # 4. Minimum-phase biquad balance_low has zero causal pre-ringing before an impulse
    sr = 48_000
    imp = np.zeros((sr * 2, 2), dtype=np.float32)
    imp[sr, :] = 1.0
    filtered = craft._lowshelf_biquad(imp, sr, freq=175.0, gain_db=-4.0)
    assert float(np.max(np.abs(filtered[:sr]))) < 1e-12, "causal biquad must have zero pre-ringing"

    # 5. best_window prefers clean mid/sub body over harsh >7 kHz noise fizz at equal RMS
    t = np.arange(sr * 30) / sr
    clean = 0.25 * np.sin(2 * np.pi * 220 * t[:sr * 15])
    rng_np = np.random.default_rng(7)
    # High-frequency fizz (>8 kHz) at equal RMS
    noise = rng_np.standard_normal(sr * 15)
    spec = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(len(noise), 1 / sr)
    spec[freqs < 8000] = 0
    fizz = np.fft.irfft(spec, len(noise))
    fizz = fizz / (np.sqrt(np.mean(fizz ** 2)) + 1e-9) * np.sqrt(np.mean(clean ** 2))
    # Place fizz first (after intro) and clean musical body second
    track = np.concatenate([clean * 0.5, fizz, clean])
    stereo = np.stack([track, track], axis=1).astype(np.float32)
    start, _ = audio.best_window(stereo, bpm=160, seconds=6.0, sr=sr)
    assert start >= 24.0, f"expected clean musical section (>=24s), got {start}s"


def test_songbook_short_never_leaves_dangling_prepositions_or_articles():
    assert songbook.short("warm male rapper with a raspy edge", 24) == "warm male rapper"
    p = config.load_profile()
    s = songbook.find("hold-the-line")
    b = brief.make_brief(p, "2026-12-18-2", [], lane_id="acidrap", song=s)
    assert "with a," not in b["engine_caption"]
    assert "warm male rapper with a raspy edge" in b["engine_caption"]


def test_dutch_rave_palettes_and_engine_captions_fit_with_emotion():
    p = config.load_profile()
    ht_leads = " ".join(p.music["palette"]["hardtech"]["leads"]).lower()
    assert "zaag" in ht_leads and "donk" in ht_leads and "euro-rave" in ht_leads
    for lid in ("hardtech", "acidrap", "psytech", "industrialtechno", "warehouse"):
        b = brief.make_brief(p, "2026-12-18", [], lane_id=lid)
        ec = b["engine_caption"]
        assert len(ec) <= brief.ENGINE_CAPTION_MAX, (lid, len(ec))
        assert "Energy arc:" in ec, (lid, ec)
