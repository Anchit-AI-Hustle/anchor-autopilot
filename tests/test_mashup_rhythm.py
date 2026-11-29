"""Mashups over 180 BPM are built for the body (artist/mashup_rhythm.md; Anchit, 2026-11-21:
"the mashup must be created after understanding the beats and syncing of the two genres before
mashing them up - understand the complete bpm synergising with the human body's different body
parts response to bpms")."""
import re

from anchor import fusion, genres, songbook
from anchor.brief import make_brief
from anchor.config import load_profile

SAY = ("kick on every beat", "two and four")


def mashups():
    return [l for l in load_profile().active_lanes if l.id in genres.MASHUPS]


def sound_words(lane):
    pal = " ".join(x for v in lane.palette.values() for x in v)
    return " ".join([lane.caption, lane.groove, pal, *lane.textures, *lane.special_moments]).lower()


def test_every_mashup_is_one_grid_with_a_half_time_backbone():
    p = load_profile()
    for lane in mashups():
        assert lane.bpm[0] > 180, lane.id
        g = fusion.groove(genres.for_lane(p, lane.id), lane.bpm[0]).lower()
        assert all(w in g for w in SAY), (lane.id, g)
        assert "per bar" in g, (lane.id, g)
        if lane.voice == "rap":
            assert "rap's backbeat" in g, lane.id


def test_a_line_is_never_faster_than_a_body_can_follow():
    """Over 152 BPM a sixteenth is more than ten notes a second, a buzz and not a line: the 303
    drops to eighths there; at the genres' own tempo it runs its sixteenths."""
    fast = fusion.groove(["hard_techno", "acid_techno"], 184)
    home = fusion.groove(["hard_techno", "acid_techno"], 148)
    assert "eighth notes" in fast and "sixteenths" not in fast
    assert "the 303 in sixteenths with slides" in home


def test_the_rhythm_reaches_every_mashup_prompt():
    p = load_profile()
    for lane in mashups():
        for s in ("sky-belongs-to-nobody", "ribs-like-wings"):
            b = make_brief(p, "2026-11-22", [], 0, lane_id=lane.id, song=songbook.find(s))
            assert "claps on two and four" in b["caption"] or "metal hit on two and four" in b["caption"], lane.id
            assert len(b["caption"]) < 1700, (lane.id, len(b["caption"]))


def test_the_rhythm_is_written_down_with_its_sources():
    doc = open("artist/mashup_rhythm.md").read()
    for src in ("PMC4526248", "fnhum.2014.00903", "srep22774", "PMC1860846"):
        assert src in doc
