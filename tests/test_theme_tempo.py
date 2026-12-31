"""Every song has a theme, and the theme sets its tempo inside its genre's range (Anchit, 2026-11-29:
"ensure appropriate and apt bpm for each song as per its respective theme and genre", "ensure each
song has a proper theme")."""
from anchor import brief as B, pipeline, songbook
from anchor.brief import make_brief
from anchor.config import load_profile


def _one(family, form=None):
    return next(s for s in songbook.load() if s.family == family and (form is None or s.form == form))


def test_a_defiant_song_runs_faster_than_a_tender_one_in_the_same_genre():
    p = load_profile()
    hard, soft = _one("defiance"), _one("devotion")
    assert B.energy(hard) > B.energy(soft)
    for lane in p.active_lanes:
        lo, hi = lane.bpm
        fast = make_brief(p, "2026-11-30", [], 0, lane_id=lane.id, song=hard)["bpm"]
        slow = make_brief(p, "2026-11-30", [], 0, lane_id=lane.id, song=soft)["bpm"]
        assert lo <= slow <= hi and lo <= fast <= hi, (lane.id, slow, fast)
        if lane.id in {"rap", "hiphop"}:
            assert 140 <= slow <= 165 and 140 <= fast <= 165, (lane.id, slow, fast)
        else:
            assert 160 <= slow and fast <= 300
        if hi - lo >= 6:
            assert fast > slow, (lane.id, slow, fast)
            assert fast >= hi - 3 and slow <= lo + 4, (lane.id, slow, fast)


def test_every_song_in_the_book_has_a_theme_that_reaches_the_prompt_whole():
    p = load_profile()
    dangling = {"a", "an", "and", "the", "with", "of", "for", "my", "that"}
    for s in songbook.load():
        line = B.theme_line(s.about)
        assert 20 <= len(line) <= 72, (s.id, line)
        assert s.about.startswith(line), (s.id, line)                      # the song's own words, not rewritten
        assert line.split()[-1].lower() not in dangling, (s.id, line)       # never cut mid-thought
    b = make_brief(p, "2026-11-30", [], 0, lane_id="hardtech", song=_one("drive"))
    assert f"the story: {b['theme_line']}" in b["caption"] and b["theme"] == _one("drive").id
    assert pipeline.preflight(p, b) == []
    assert "no theme" in pipeline.preflight(p, {**b, "theme_line": ""})
