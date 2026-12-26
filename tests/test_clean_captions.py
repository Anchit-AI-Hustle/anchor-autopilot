"""Anchit, 2026-12-23: "songs sound too distorted" and "ensure mixes with indian classical instruments on
hard techno, acid and similar beats and drops". With [music.producer] off, the model makes the whole
song from words, so the words have to carry both."""
import random
import re

import pytest

from anchor import brief
from anchor.config import load_profile

PROFILE = load_profile()
DIRT = re.compile(r"distort|overdriv|scream|saturat|clipped|screech", re.I)


@pytest.mark.parametrize("lane", PROFILE.lanes, ids=lambda x: x.id)
def test_no_song_is_asked_for_distortion_and_hard_lanes_get_their_players(lane):
    for seed in range(6):
        r = random.Random(seed)
        out = brief.compose_style(PROFILE, lane, r, bpm=lane.bpm[0], duration_s=190, sound=brief.pick_palette(PROFILE, r, [], group=lane.group or "", lane=lane))
        assert not DIRT.search(out["caption"]) and not DIRT.search(out["engine_caption"]), out["engine_caption"]
        assert len(out["engine_caption"]) <= brief.ENGINE_CAPTION_MAX
        indian = bool(re.search(r"sitar|tabla|bansuri", out["engine_caption"]))
        assert indian == (lane.group != "hiphop" and lane.bpm[0] >= 120), out["engine_caption"]
