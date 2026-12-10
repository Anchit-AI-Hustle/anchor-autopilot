import random

from anchor.brief import ENGINE_CAPTION_MAX, compose_style
from anchor.config import load_profile


def test_rap_pocket_and_instrument_parts_survive_caption_budget():
    profile = load_profile()
    palette = {"drums": "syncopated hats", "bass": "rolling sub", "lead": "muted brass",
               "melody": "descending hook", "chords": "minor seventh voicings"}
    for lane, pocket in (("acidrap", "303 answers between lines"), ("psyrap", "delay tails between lines"),
                         ("hardtechrap", "metal stabs after rhymes")):
        result = compose_style(profile, profile.lane(lane), random.Random(17), bpm=174,
                               duration_s=190, sound=palette)
        caption = result["engine_caption"]
        assert len(caption) <= ENGINE_CAPTION_MAX
        assert "four-on-floor through rap" in caption and "half-time bar at 87 BPM" in caption
        assert pocket in caption
        assert all(cue in caption for cue in palette.values())
