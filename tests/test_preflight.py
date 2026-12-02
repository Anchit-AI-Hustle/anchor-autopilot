"""Everything that can be known before a render is checked before it (Anchit, 2026-11-29: "ensure
first song creation follows all checks before rendering itself to ensure that all checks will never
fail during or after song rendering")."""
from pathlib import Path

from anchor import pipeline, songbook
from anchor.brief import make_brief
from anchor.config import load_profile


def test_every_brief_the_channel_can_draw_passes_the_checks_before_rendering():
    p = load_profile()
    for lane in p.active_lanes:
        wanted = {"rap", "hiphop", "any"} if lane.group == "rap" else {lane.group, "any"}
        for s in songbook.load():
            if not (wanted & set(s.groups)) and lane.group:
                continue
            b = make_brief(p, "2026-11-30", [], 0, lane_id=lane.id, song=s)
            assert pipeline.preflight(p, b) == [], (lane.id, s.id, pipeline.preflight(p, b))


def test_a_brief_that_would_fail_later_is_stopped_before_the_render():
    p = load_profile()
    good = make_brief(p, "2026-11-30", [], 0, lane_id="hardtech", song=songbook.find("ribs-like-wings"))
    assert pipeline.preflight(p, good) == []
    assert any("prompt" in w for w in pipeline.preflight(p, {**good, "caption": "x" * 1800}))
    assert any("BPM outside" in w for w in pipeline.preflight(p, {**good, "bpm": 120}))
    story = "[Verse 1]\n" + "\n".join(["a long sung story line that goes on and on"] * 12)
    assert any("a few lines and a hook" in w for w in pipeline.preflight(p, {**good, "lyrics": story}))
    assert any("title is not in the words" in w for w in pipeline.preflight(p, {**good, "lyrics": "[Drop]\nSomething else!"}))
    rap = make_brief(p, "2026-11-30", [], 0, lane_id="raptechno", song=songbook.find("sky-belongs-to-nobody"))
    assert pipeline.preflight(p, rap) == []
    long_bar = rap["lyrics"] + "\nthey put up a fence round the field where we played and a sign on the fence and a lock"
    assert any("rap bar" in w for w in pipeline.preflight(p, {**rap, "lyrics": long_bar}))


def test_the_checks_run_before_the_engine_and_art_never_stops_a_finished_song():
    src = Path(pipeline.__file__).read_text()
    assert src.index("wrong = preflight(profile, brief)") < src.index('raw, stats = engine.generate(brief, out_dir / f"gen-{attempt}")')
    assert "no original art in" not in src
