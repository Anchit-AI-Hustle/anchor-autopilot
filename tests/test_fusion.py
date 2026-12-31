"""Genres are integrated part by part (Anchit, 2026-11-29: "learn properly how to integrate all the
individual aspects and elements like vocals, tempo, beats, audio elements everything ... psychedelic,
acid, techno, hard techno, warehouse techno, rap and all mashed up together also and all individual
genres combined together to create multi-genre songs too")."""
import itertools

import numpy as np

from anchor import craft, fusion, genres, songbook
from anchor.brief import undistorted, make_brief
from anchor.config import load_profile

SIX = ("hard_techno", "industrial_techno", "warehouse_techno", "acid_techno", "psychedelic_techno", "techno_rap")


def test_every_genre_is_written_down_part_by_part():
    assert fusion.problems() == []
    assert set(fusion.load()) == set(SIX)
    for gid, e in fusion.load().items():
        # Anchit, 2026-11-29: "it has to be genre wise - also tempo must be above 160 bpm till 280 bpm"
        assert 160 <= e["tempo"][0] < e["tempo"][1] <= 280, (gid, e["tempo"])


def test_each_part_of_a_song_is_played_by_one_genre_and_every_genre_keeps_a_part():
    for n in range(1, 7):
        for ids in itertools.combinations(SIX, n):
            b = fusion.blend(ids)
            assert set(b["owner"]) == set(fusion.PARTS)
            assert set(b["owner"].values()) == set(ids), (ids, b["owner"])       # nobody left out, nobody extra
            lo, hi = b["tempo"]
            assert 160 <= lo <= hi <= 280 and (n == 1 or lo > 180), (ids, lo, hi)


def test_a_genre_plays_the_part_it_is_known_for():
    o = fusion.blend(["hard_techno", "acid_techno", "psychedelic_techno", "warehouse_techno", "industrial_techno"])["owner"]
    assert o["kick"] == "hard_techno" and o["lead"] == "acid_techno" and o["bass"] == "psychedelic_techno"
    assert o["space"] == "warehouse_techno" and o["perc"] == "industrial_techno"
    for ids in itertools.combinations(SIX, 2):
        o = fusion.blend(ids)["owner"]
        if "techno_rap" in ids:
            assert o["vocal"] == "techno_rap", ids                               # a rap always owns the voice
        if "acid_techno" in ids:
            assert o["lead"] == "acid_techno", ids                               # the 303 is the lead wherever acid is
    # two strong leads never play at once: the second answers in the breakdown
    b = fusion.blend(["acid_techno", "hard_techno"])
    assert b["second_lead"] == "hard_techno"
    assert "answer in the breakdown and join the last drop" in fusion.groove(["acid_techno", "hard_techno"], 184)


def test_every_lane_uses_its_own_tempo_and_fusion_only_where_defined():
    p = load_profile()
    for lane in p.active_lanes:
        ids = genres.for_lane(p, lane.id)
        if lane.id in {"rap", "hiphop"}:
            assert not fusion.knows(ids), lane.id
            assert 140 <= lane.bpm[0] <= lane.bpm[1] <= 165, (lane.id, lane.bpm)
            continue
        assert fusion.knows(ids), lane.id
        assert 160 <= lane.bpm[0] <= lane.bpm[1] <= 300, (lane.id, lane.bpm)
        if len(ids) == 1:
            assert tuple(lane.bpm) == fusion.tempo(ids), (lane.id, lane.bpm)
        if lane.id in genres.MASHUPS:
            lo, hi = fusion.tempo(ids)
            assert lo <= lane.bpm[0] <= lane.bpm[1] <= hi, (lane.id, lane.bpm)

def test_the_multi_genre_lanes_reach_the_prompt_with_every_genre_in_it():
    p = load_profile()
    for lid, n in (("allgenres", 5), ("allgenresrap", 6)):
        ids = genres.for_lane(p, lid)
        assert len(ids) == n
        for s in songbook.load()[::11]:
            b = make_brief(p, "2026-11-30", [], 0, lane_id=lid, song=s)
            cap = b["caption"]
            assert len(cap) < 1700, (lid, s.id, len(cap))
            assert undistorted(fusion.groove(ids, b["bpm"])) in cap
            for word in ("303", "rolling", "kick on every beat", "two and four", "room"):
                assert word in cap, (lid, word)
            assert ("rap's backbeat" in cap) == (lid == "allgenresrap")


def test_a_song_that_is_all_low_end_is_brought_to_the_references_balance():
    """Push Past The Red was 90 percent energy under 150 Hz; the favourites sit near 0.59."""
    sr, t = 48000, np.arange(48000 * 6) / 48000
    rng = np.random.default_rng(1)
    mids = rng.standard_normal(len(t)) * 0.05
    boomy = (np.sin(2 * np.pi * 55 * t) * 0.45 + mids * 2).astype(np.float32)
    before = craft.low_share(boomy, sr)
    assert before > 0.85
    out, info = craft.balance_low(np.stack([boomy, boomy], axis=1), sr)
    assert info["cut_db"] > 3 and info["after"] < before - 0.1 and info["after"] <= 0.78
    assert 0 < info["cut_db"] <= craft.LOW_MAX_CUT_DB
    fine = (np.sin(2 * np.pi * 55 * t) * 0.12 + mids * 2).astype(np.float32)
    same, info2 = craft.balance_low(fine, sr)
    assert info2["cut_db"] == 0.0 and same is fine
