from datetime import date, timedelta

import pytest
from pathlib import Path

from anchor.brief import undistorted, make_brief
from anchor import themes
from anchor.config import load_profile, validate
from anchor.titles import make_title
from anchor.util import rng


def test_profile_loads_and_validates():
    p = load_profile()
    assert p.artist["name"] == "ANCHOR"
    assert p.artist["youtube_channel_id"] == "UCAKPJrMOwspkOXY1aLKaAkQ"
    assert len(p.lanes) >= 4 and len(p.families) >= 4
    assert p.youtube["ai_generated"] is True, "AI disclosure must stay on"


def test_profile_rejects_bad_values():
    p = load_profile()
    raw = dict(p.raw)
    raw["music"] = dict(raw["music"], short_s=999)
    with pytest.raises(ValueError):
        validate(raw, p.lanes, p.families)


def test_titles_unique_for_a_year_and_never_reuse_existing():
    p = load_profile()
    used = list(p.artist["existing_titles"])
    titles = []
    for day in range(365):
        t = make_title(p.titles, rng("t", day), used, titles[-10:])
        words = [w.lower() for w in t.split()]
        assert len(words) == len(set(words)), t
        assert t.lower() not in {u.lower() for u in used}
        used.append(t)
        titles.append(t)
    assert len(set(titles)) == 365


def _history(p, days):
    hist = []
    start = date(2026, 9, 11)
    for i in range(days):
        day = (start + timedelta(days=i)).isoformat()
        b = make_brief(p, day, hist)
        hist.insert(0, {"date": day, "title": b["title"], "lane": b["lane"], "family": b["family"], "key": b["key"],
                        "genre_group": b["genre_group"]})
    return hist


def test_brief_is_deterministic():
    p = load_profile()
    a = make_brief(p, "2026-09-11", [])
    b = make_brief(p, "2026-09-11", [])
    assert a == b
    assert a["post_at"] == "2026-09-11T17:30:00Z"
    assert "[Instrumental]" not in a["caption"] and "Vocals: " in a["caption"]


def test_style_prompt_carries_all_nine_layers():
    """The producer's brief describes the record, layer by layer, and never a vague idea."""
    p = load_profile()
    b = make_brief(p, "2026-09-16", [])
    lane = p.lane(b["lane"])
    cap = b["caption"]
    # a chant lane sings the club cut (2026-11-15): the same singer, named shorter, used sparsely
    vocals = ("Vocals: " if b["arrangement"] == "club" else
              "Vocals: " + __import__("anchor.songbook", fromlist=["short"]).short(b["vocal_style"], 110))
    from anchor import fusion, genres as genremod
    ids = genremod.for_lane(p, lane.id)
    groove = fusion.groove(ids, b["bpm"]) if len(ids) >= 2 and fusion.knows(ids) else lane.groove
    # the era line is the first to go when the prompt is at its budget (brief.CAPTION_BUDGET)
    era = lane.era if lane.era in cap or len(cap) < 1600 else ""
    for layer in (lane.caption, era, "Mood: " + b["mood"], f"{b['bpm']} BPM", groove,
                  "Instruments:", vocals, "natural", "Production: " + lane.production,
                  "Arrangement:", ("Special moment: " + b["special"]) if ("Special moment" in cap or len(cap) < 1600) else ""):
        assert undistorted(layer) in cap, f"layer missing from style prompt: {layer[:40]}"
    for t in b["textures"]:
        assert t in cap and t not in b["lyrics"], "textures go to the arranger (caption), never into the sung sheet"
    first = b["lyrics"].splitlines()[0]
    assert first.startswith("[") and ":" not in first, "the sheet carries bare tags: a direction in a tag gets sung"
    # 1500: the song's theme (artist/themes.toml, 2026-10-31) adds one short "about ..." clause
    assert len(cap) < 1700, "compressed prose, not the design headings"  # 2026-11-02: the voice is named


def test_every_brief_stays_compressed():
    """Every day's prompt, in every lane, stays inside the budget, not just one sample day."""
    p = load_profile()
    start = date(2026, 10, 1)
    for i in range(120):
        b = make_brief(p, (start + timedelta(days=i)).isoformat(), [])
        # 1600: each genre group names its own drums and bass (2026-11-01); acestep.cpp does not truncate
        assert len(b["caption"]) < 1700, f"{b['date']} ({b['lane']}): {len(b['caption'])} chars"


DARK = ("dark", "menac", "oppressive", "dread", "cold", "hostile", "claustrophob", "gloom",
        "dystopi", "paranoid", "brutal", "fury", "hollow", "exhausted", "grim")


def test_songs_are_briefed_bouncy_and_fun():
    """Anchit, 2026-10-04: songs must be more bouncy and more fun. Every lane's sound layers
    carry bounce, the channel-wide feel rides in every prompt, and nothing the model is told
    to make sounds dark or menacing (the genre and SEO lines are left alone)."""
    p = load_profile()
    feel = p.music["feel"]
    assert "bouncy" in feel and "fun" in feel
    assert "gloomy" in p.music["negative"] and "trance uplift" not in p.music["negative"]
    assert "never dark" in feel
    for lane in p.active_lanes:
        sound = " ".join([lane.caption, lane.era, lane.groove, lane.production,
                          *lane.mood_arcs, *lane.special_moments, *lane.textures]).lower()
        assert "bounc" in lane.caption.lower() and "bounc" in lane.groove.lower(), lane.id
        # each decided genre has its own feel (artist/lanes.toml, 2026-11-21), never dark
        # industrial techno is cold and mechanical by definition (2026-11-29 audit)
        assert "never dark" in (lane.feel or feel) or lane.id in ("industrialtechno", "industrialacid"), lane.id
        hits = [w for w in DARK if w in sound]
        assert not hits, f"lane {lane.id} still briefs {hits}"
    start = date(2026, 10, 1)
    for i in range(30):
        b = make_brief(p, (start + timedelta(days=i)).isoformat(), [])
        lane_feel = p.lane(b["lane"]).feel or feel
        assert f"Feel: {undistorted(lane_feel)}" in b["caption"], b["date"]
        # a songbook song's words are a person's and may be dark (a revolt, a confession, 2026-11-07);
        # the sound the model is told to make never is
        said = b["caption"].replace(undistorted(lane_feel), "").lower()
        assert not [w for w in DARK if w in said], b["date"]
        assert "bouncing" in b["caption"] and " bass" in b["caption"]


def test_style_prompt_rotates_within_a_lane():
    """Two days in the same lane must not be the same record with a different date."""
    p = load_profile()
    briefs = [make_brief(p, f"2026-10-{d:02d}", []) for d in range(1, 29)]
    by_lane: dict[str, list[dict]] = {}
    for b in briefs:
        by_lane.setdefault(b["lane"], []).append(b)
    for lane_id, bs in by_lane.items():
        if len(bs) < 3:
            continue
        assert len({b["caption"] for b in bs}) == len(bs), f"{lane_id}: identical captions"
        assert len({(b["mood"], b["special"], tuple(b["textures"])) for b in bs}) > 1


def test_brief_rotation_rules_over_60_days():
    p = load_profile()
    hist = list(reversed(_history(p, 60)))  # oldest first
    for prev, cur in zip(hist, hist[1:]):
        assert prev["lane"] != cur["lane"], "same lane two days running"
    for i in range(3, len(hist)):
        window = hist[i - 3:i]
        assert hist[i]["family"] not in {w["family"] for w in window}
        assert hist[i]["key"] not in {w["key"] for w in window}
    # each day's first song cycles the genre groups (schedule.slot_groups); every lane of every
    # group is covered over full five-song days in test_genres_every_day.py
    # 2026-11-10 (Anchit): the first song of every day is hard tech, in turn through its lanes;
    # every other group is covered over full five-song days in test_genres_every_day.py
    assert {h["genre_group"] for h in hist} == {"hardtech"}, "every day leads with hard tech"
    assert {h["lane"] for h in hist} == {l.id for l in p.active_lanes if l.group == "hardtech"}


def test_brief_description_and_bounds():
    p = load_profile()
    b = make_brief(p, "2026-10-01", [])
    lane = p.lane(b["lane"])
    assert lane.bpm[0] <= b["bpm"] <= lane.bpm[1]
    # the key is measured and kept in the data for QC, but never shown to a listener
    assert "BPM" not in b["description"] and b["key"] not in b["description"]  # no tempo or key shown to a listener
    assert "BPM" not in b["youtube_title"]
    # at least 3 minutes, and longer when the lyrics need the time (songbook.length_s, cap 300 s)
    assert 185 <= b["duration_s"] <= 300, "every new song is at least 3 minutes"
    lane = p.lane(b["lane"])
    expected_tags = (p.youtube.get("hashtags_by_group") or {}).get(lane.group or "hardtech", [])
    assert expected_tags and any(tag in b["description"] for tag in expected_tags), (lane.id, b["description"])
    assert "ai " not in b["description"].lower() and "#aimusic" not in b["description"].lower()
    assert len(b["youtube_title"]) <= 100


def test_every_song_is_briefed_in_its_own_genre_and_tempo():
    p = load_profile()
    for lane in p.active_lanes:
        assert 140 <= lane.bpm[0] <= lane.bpm[1] <= 300, (lane.id, lane.bpm)
        if lane.id in {"rap", "hiphop"}:
            assert 140 <= lane.bpm[0] <= lane.bpm[1] <= 165, (lane.id, lane.bpm)
            assert any(w in (lane.caption + " " + lane.genre_line).lower() for w in ("rap", "hip hop", "boom-bap"))
        else:
            assert 160 <= lane.bpm[0] <= lane.bpm[1] <= 300, (lane.id, lane.bpm)
            style = (lane.caption + " " + lane.genre_line).lower()
            assert any(w in style for w in ("hard techno", "acid", "psychedelic", "industrial techno", "warehouse techno")), lane.id
    lanes = " ".join(l.genre_line.lower() for l in p.active_lanes)
    assert "acid techno" in lanes and "psychedelic techno" in lanes and "hard techno" in lanes
    start, seen = date(2026, 10, 1), set()
    for i in range(120):
        for slot in range(1, 6):
            day = (start + timedelta(days=i)).isoformat()
            b = make_brief(p, day if slot == 1 else f"{day}-{slot}", [])
            assert 140 <= b["bpm"] <= 300, (b["lane"], b["bpm"])
            if b["lane"] in {"rap", "hiphop"}:
                assert 140 <= b["bpm"] <= 165, (b["lane"], b["bpm"])
            else:
                assert 160 <= b["bpm"] <= 300, (b["lane"], b["bpm"])
            seen.add(b["lane"])
    assert seen == {l.id for l in p.active_lanes}

def test_songs_whisper_in_quiet_parts_and_keep_the_title_hook(no_songbook):
    from anchor.music import AceStepCpp
    p = load_profile()
    assert "vocals" not in p.music["negative"].split(", ") and "lyrics" not in p.music["negative"]
    for i in range(1, 29):
        b = make_brief(p, f"2026-10-{i:02d}", [])
        sections = b["lyrics"].split("\n\n")
        chant = b["title"].upper()
        lane = p.lane(b["lane"])
        for sec in sections:
            tag, *words = sec.split("\n")
            assert tag.startswith("[") and tag.endswith("]") and words and all(w.strip() for w in words), sec
            assert " - " not in tag and "," not in tag, f"a direction in a tag gets sung: {tag}"
            if tag == "[Drop]":
                if b["arrangement"] == "club":
                    assert 1 <= len(words[0].split()) <= 6, sec
                else:
                    assert chant in "\n".join(words), sec
            if b["arrangement"] != "club" and (tag in ("[Intro]", "[Outro]") or (tag == "[Breakdown]" and lane.voice != "rap")):
                theme = next(t for t in themes.load() if t.id == b["theme"])
                mantras = (p.music["lyric_styles"].get(lane.group or "") or {}).get("mantras", [])
                assert words[0] in (*theme.whispers, *mantras), "quiet lines belong to the song's theme"
            if tag == "[Verse]" and lane.voice == "rap":
                theme = next(t for t in themes.load() if t.id == b["theme"])
                style = p.music["lyric_styles"].get(lane.group or "") or {}
                bank = (*theme.rap, *style.get("bars", []))
                assert len(words) == 4 and all(w in bank for w in words), (lane.id, words)
        assert sum(1 for s in sections if s.startswith("[Drop]")) >= 1
        assert chant in b["lyrics"].upper(), "the title belongs in the hook or build"
        assert b["vocal_style"] and "chant" in b["vocal_style"]
        req = AceStepCpp("bin", "models", "dit", None).request(b)
        assert req["vocal_language"] == "en" and req["lyrics"] == b["lyrics"]
        assert len(b["lyrics"]) < 2500

def test_records_already_out_keep_their_own_genre():
    """The old lanes are retired, not rewritten: a drop on record as "industrial" still reads
    Industrial Hard Techno in titles, mixes and the weekly retitle, and is never drawn again."""
    from anchor.seo import genre_phrase
    p = load_profile()
    old = {"industrial": "Industrial Hard Techno", "rawstyle": "Rawstyle Hybrid", "hypnotic": "Hypnotic Techno",
           "acid": "Acid Techno", "bunker": "Dark Techno", "cyber": "Cyberpunk Techno"}
    for lane_id, phrase in old.items():
        lane = p.lane(lane_id)
        assert lane.retired and genre_phrase(lane) == phrase and lane not in p.active_lanes
    assert not ({l.id for l in p.active_lanes} & set(old))
    start = date(2026, 10, 1)
    for i in range(60):
        assert make_brief(p, (start + timedelta(days=i)).isoformat(), [])["lane"] not in old


def test_instagram_personal_profile_rejection_is_a_skip_not_a_failure():
    src = (Path(__file__).resolve().parents[1] / "anchor" / "pipeline.py").read_text()
    assert "require notification scheduling" in src


def test_engine_has_room_for_a_three_minute_render():
    from anchor import music
    src = (Path(__file__).resolve().parents[1] / "anchor" / "music.py").read_text()
    assert 'ANCHOR_ENGINE_TIMEOUT", "10000"' in src and "timeout_s: int = 10000" in src


@pytest.fixture
def no_songbook(monkeypatch):
    """The line-pool sheet (anchor.brief.vocal_sheet) is now the fallback for an empty songbook."""
    from anchor import songbook
    monkeypatch.setattr(songbook, "load", lambda *a, **k: ())


def test_energy_curves_are_genre_specific_and_rotate(fast_profile):
    from anchor import music
    from anchor.brief import make_brief
    from anchor.util import rng

    assert music.pick_energy("hardtech", rng("energy", 1), ["peak"]) == "rave"
    assert music.pick_energy("hiphop", rng("energy", 2), ["minimal"]) == "peak"

    hard = make_brief(fast_profile, "2026-12-18", [], lane_id="hardtech")
    hiphop = make_brief(fast_profile, "2026-12-18", [], lane_id="hiphop")
    assert hard["energy_type"] in music.DNA_MATRIX["hardtech"]["energy"]
    assert hiphop["energy_type"] in music.DNA_MATRIX["hiphop"]["energy"]
    assert "Energy arc:" in hard["engine_caption"] and "Energy arc:" in hiphop["engine_caption"]
    assert len(hard["engine_caption"]) <= 512 and len(hiphop["engine_caption"]) <= 512
    assert "energy curve" in music.arc(150, shape="classic", energy_type="minimal")
